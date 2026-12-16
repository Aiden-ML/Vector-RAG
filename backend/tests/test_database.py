"""Verify SQL scoping, source-side read-only controls, dlt staging and audit."""

import asyncio
import os
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from test_ingestion import PREFIX, _drain

from vector_rag.core.errors import VectorError
from vector_rag.external_db import TableAccess, read_engine
from vector_rag.models import DBConnection, SQLAudit, StagedRow
from vector_rag.queue import LeaseLost, claim, fenced
from vector_rag.sql_gateway import check_select


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE events",
        "DELETE FROM events",
        "UPDATE events SET title = 'changed'",
        "SELECT * FROM events; SELECT * FROM events",
        "SELECT * FROM private_events",
        "SELECT * FROM hidden.events",
        "SELECT * FROM events JOIN private_events ON 1=1",
        "WITH allowed AS (SELECT * FROM private_events) SELECT * FROM allowed",
        "SELECT * FROM events FOR UPDATE",
        "SELECT * INTO exported FROM events",
        "SELECT 1",
        "SELECT RANDOM() FROM events",
        "SELECT id FROM events WHERE id > 0 AND RANDOM() > 0",
        "SELECT id FROM events WHERE id = 1 OR id IN (SELECT id FROM private_events)",
        "SELECT * FROM events UNION SELECT * FROM events",
    ],
)
def test_sql_rejects_unsafe_statements(sql, dialect):
    with pytest.raises(VectorError) as error:
        check_select(sql, dialect, [TableAccess(schema_name="fixture", table_name="events")])
    assert error.value.code == "sql_blocked"


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
def test_sql_preserves_safe_selects_and_caps_rows(dialect):
    allowlist = [TableAccess(schema_name="fixture", table_name="events")]
    checked = check_select(
        "WITH recent AS (SELECT id, title FROM events WHERE title = 'private text') "
        "SELECT COUNT(id) FROM recent LIMIT 999",
        dialect,
        allowlist,
    )
    assert "LIMIT 200" in checked.statement
    assert "private text" not in checked.audit_sql
    assert checked.tables == {("fixture", "events")}
    assert "LIMIT 2" in check_select("SELECT id FROM events LIMIT 2", dialect, allowlist).statement
    for query in (
        "SELECT DATE_TRUNC('day', created_at), COALESCE(title, 'N/A') FROM events",
        "SELECT id FROM events WHERE created_at >= NOW() - INTERVAL '7 days'",
        "SELECT id FROM events WHERE created_at <= CURRENT_DATE",
        "SELECT id FROM events WHERE (id = 1 OR id = 2) AND created_at < '2025-02-01'",
        "SELECT id, meta->>'channel' FROM events",
    ):
        assert check_select(query, dialect, allowlist).tables == {("fixture", "events")}


@pytest.fixture(params=["postgres", "mysql"])
def external(request):
    dialect = request.param
    env = f"VRAG_TEST_{dialect.upper()}_DSN"
    dsn = os.getenv(env)
    if not dsn:
        pytest.skip(f"Configure {env} to run external database integration tests")
    engine = create_engine(dsn, hide_parameters=True)
    schema = engine.url.database if dialect == "mysql" else "public"
    table = "events_" + uuid4().hex[:12]
    qualified = f"{schema}.{table}"
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"CREATE TABLE {qualified} (id INTEGER PRIMARY KEY, "
                "changed INTEGER NOT NULL, title VARCHAR(200) NOT NULL)"
            )
            connection.exec_driver_sql(
                f"INSERT INTO {qualified} VALUES "
                "(1, 10, 'A row with useful descriptive text'), (2, 10, 'A second row with context')"
            )
        yield engine, dsn, dialect, schema, table
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP TABLE IF EXISTS {qualified}")
        engine.dispose()


async def test_external_end_to_end(external, api, runtime, monkeypatch):
    platform, _ = runtime
    engine, dsn, dialect, schema, table = external
    # Exercise a page boundary within equal watermarks.
    monkeypatch.setattr("vector_rag.db_sync.BATCH_ROWS", 1)
    user = "db" + uuid4().hex
    owner = {"X-User-ID": user}
    foreign = {"X-User-ID": "db" + uuid4().hex}
    source = await api.post(
        f"{PREFIX}/sources", headers=owner, json={"name": "External DB", "kind": "database"}
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    response = await api.post(
        f"{PREFIX}/db-connections",
        headers=owner,
        json={
            "name": "Fixture",
            "dsn": dsn,
            "tables": [
                {
                    "schema_name": schema,
                    "table_name": table,
                    "watermark": "changed",
                    "index_mode": "rows",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    connection_id = response.json()["id"]
    api_path = f"{PREFIX}/db-connections/{connection_id}"
    assert "dsn" not in response.json()
    assert dsn not in response.text
    foreign_schema = await api.get(f"{api_path}/schema", headers=foreign)
    assert foreign_schema.status_code == 404
    schema_response = await api.get(f"{api_path}/schema", headers=owner)
    assert schema_response.status_code == 200, schema_response.text
    assert schema_response.json()["tables"][0]["primary_key"] == ["id"]

    good = await api.post(
        f"{api_path}/query", headers=owner, json={"sql": f"SELECT id FROM {table} ORDER BY id"}
    )
    assert good.status_code == 200, good.text
    assert good.json()["rows"] == [[1], [2]]
    rejected = await api.post(
        f"{api_path}/query", headers=owner, json={"sql": f"DELETE FROM {table}"}
    )
    assert rejected.status_code == 422, rejected.text
    traces = await api.get("/v1/eval/telemetry/traces", headers=owner, params={"kind": "sql_query"})
    assert traces.status_code == 200, traces.text
    assert {trace["status"] for trace in traces.json()} == {"succeeded", "blocked"}
    assert all(trace["query"] == "Read-only database query" for trace in traces.json())

    async with platform.sessions() as session:
        connection = await session.get(DBConnection, (UUID(connection_id), user))
        assert connection.encrypted_dsn != dsn.encode()
        assert platform.cipher.decrypt(connection.encrypted_dsn).get_secret_value() == dsn
        audits = (await session.scalars(select(SQLAudit).where(SQLAudit.user_id == user))).all()
        assert {entry.status for entry in audits} == {"succeeded", "blocked"}
    from pydantic import SecretStr

    def verify_readonly():
        external_engine, _ = read_engine(platform.settings, SecretStr(dsn))
        try:
            with external_engine.begin() as connection:
                if dialect == "postgres":
                    assert connection.exec_driver_sql("SHOW transaction_read_only").scalar() == "on"
                    assert connection.exec_driver_sql("SHOW statement_timeout").scalar() == "5s"
                else:
                    assert (
                        connection.exec_driver_sql("SELECT @@SESSION.MAX_EXECUTION_TIME").scalar()
                        == 5000
                    )
                with pytest.raises(Exception):
                    connection.exec_driver_sql(
                        f"UPDATE {schema}.{table} SET changed = 100 WHERE id = 1"
                    )
        finally:
            external_engine.dispose()

    await asyncio.to_thread(verify_readonly)

    sync_body = {"source_id": source_id, "schema_name": schema, "table_name": table}
    scheduled = await api.post(f"{api_path}/sync", headers=owner, json=sync_body)
    assert scheduled.status_code == 202, scheduled.text
    await _drain(platform)
    dashboard = (await api.get(f"{PREFIX}/dashboard/overview", headers=owner)).json()
    jobs = (await api.get(f"{PREFIX}/dashboard/jobs", headers=owner)).json()
    assert dashboard["assets"]["indexed_chunks"] == 2, jobs
    assert (
        sum(job["kind"] == "project" and job["status"] == "succeeded" for job in jobs["items"]) == 2
    )
    assert dashboard["database"]["blocked_queries_24h"] == 1
    async with platform.sessions() as session:
        staged = (await session.scalars(select(StagedRow).where(StagedRow.user_id == user))).all()
        assert sorted(row.data["id"] for row in staged) == [1, 2]

    with engine.begin() as conn:
        conn.exec_driver_sql(
            f"UPDATE {schema}.{table} SET changed = 11, title = 'Changed row' WHERE id = 2"
        )
    await api.post(f"{api_path}/sync", headers=owner, json=sync_body)
    await _drain(platform)
    docs = (await api.get(f"{PREFIX}/documents?source_type=database", headers=owner)).json()
    assert sorted(document["latest_version"] for document in docs) == [1, 2]
    changed = next(document for document in docs if document["latest_version"] == 2)
    lineage = await api.get(f"{PREFIX}/documents/{changed['id']}/versions/2/lineage", headers=owner)
    assert lineage.status_code == 200, lineage.text
    assert lineage.json()["provenance"]["table_name"] == table
    assert len(lineage.json()["provenance"]["row_key"]) == 64


async def test_external_batch_sync_preserves_row_lineage_and_reconciles_deletions(
    external, api, runtime, monkeypatch
):
    platform, _ = runtime
    engine, dsn, dialect, schema, table = external
    monkeypatch.setattr("vector_rag.db_sync.BATCH_ROWS", 4)
    with engine.begin() as connection:
        for key in range(3, 13):
            connection.exec_driver_sql(
                f"INSERT INTO {schema}.{table} VALUES ({key}, 10, 'A synthetic batch row {key}')"
            )
    user = "db" + uuid4().hex
    owner = {"X-User-ID": user}
    source_response = await api.post(
        f"{PREFIX}/sources", headers=owner, json={"name": "Batch", "kind": "database"}
    )
    source_id = source_response.raise_for_status().json()["id"]
    connection_response = await api.post(
        f"{PREFIX}/db-connections",
        headers=owner,
        json={
            "name": dialect,
            "dsn": dsn,
            "tables": [{"schema_name": schema, "table_name": table, "watermark": "changed"}],
        },
    )
    connection_id = connection_response.raise_for_status().json()["id"]
    sync_url = f"{PREFIX}/db-connections/{connection_id}/sync"
    sync_body = {"source_id": source_id, "schema_name": schema, "table_name": table}
    (await api.post(sync_url, headers=owner, json=sync_body)).raise_for_status()
    await _drain(platform)
    docs = (await api.get(f"{PREFIX}/documents?source_type=database", headers=owner)).json()
    assert len(docs) == 1 and docs[0]["status"] == "published"
    doc_url = f"{PREFIX}/documents/{docs[0]['id']}"
    first_lineage = (
        (
            await api.get(
                f"{doc_url}/versions/{docs[0]['active_version']}/lineage",
                headers=owner,
            )
        )
        .raise_for_status()
        .json()
    )
    assert first_lineage["provenance"]["row_count"] == 12
    rows = {chunk["locator"]["row_key"] for chunk in first_lineage["chunks"]}
    assert len(rows) == 12

    with engine.begin() as connection:
        connection.exec_driver_sql(f"DELETE FROM {schema}.{table} WHERE id = 3")
    (
        await api.post(sync_url, headers=owner, json={**sync_body, "reconcile_deleted": True})
    ).raise_for_status()
    await _drain(platform)
    updated = (await api.get(doc_url, headers=owner)).json()
    updated_lineage = (
        (await api.get(f"{doc_url}/versions/{updated['active_version']}/lineage", headers=owner))
        .raise_for_status()
        .json()
    )
    assert updated_lineage["provenance"]["row_count"] == 11
    assert {chunk["locator"]["row_key"] for chunk in updated_lineage["chunks"]} < rows
    async with platform.sessions() as session:
        staged = (await session.scalars(select(StagedRow).where(StagedRow.user_id == user))).all()
        assert [row.data["id"] for row in staged if row.is_deleted] == [3]


@pytest.mark.parametrize("target", ["source", "connection", "replace"])
async def test_deletion_cancels_pending_and_running_sync_tasks(api, runtime, target):
    platform, _ = runtime
    owner = {"X-User-ID": "db" + uuid4().hex}
    source = await api.post(
        f"{PREFIX}/sources", headers=owner, json={"name": "Cancellation", "kind": "database"}
    )
    source_id = source.raise_for_status().json()["id"]
    connection = await api.post(
        f"{PREFIX}/db-connections",
        headers=owner,
        json={
            "name": "Fixture",
            "dsn": "postgresql://fixture@localhost/fixture",
            "tables": [
                {"schema_name": "public", "table_name": name, "watermark": "changed"}
                for name in ("first", "second")
            ],
        },
    )
    connection_id = connection.raise_for_status().json()["id"]
    jobs = []
    for name in ("first", "second"):
        response = await api.post(
            f"{PREFIX}/db-connections/{connection_id}/sync",
            headers=owner,
            json={"source_id": source_id, "schema_name": "public", "table_name": name},
        )
        jobs.append(response.raise_for_status().json()["job_id"])
    async with platform.sessions.begin() as session:
        lease = await claim(session, 90, 4)
    assert str(lease.job_id) in jobs

    if target == "replace":
        (
            await api.put(
                f"{PREFIX}/db-connections/{connection_id}",
                headers=owner,
                json={
                    "name": "Replaced",
                    "dsn": "postgresql://fixture@localhost/fixture",
                    "tables": [
                        {"schema_name": "public", "table_name": "first", "watermark": "changed"}
                    ],
                },
            )
        ).raise_for_status()
    else:
        resource = (
            f"sources/{source_id}" if target == "source" else f"db-connections/{connection_id}"
        )
        (await api.delete(f"{PREFIX}/{resource}", headers=owner)).raise_for_status()
    for job_id in jobs:
        job = await api.get(f"{PREFIX}/jobs/{job_id}", headers=owner)
        assert job.json()["status"] == "cancelled"
    async with platform.sessions.begin() as session:
        with pytest.raises(LeaseLost):
            await fenced(session, lease)
        assert await claim(session, 90, 4) is None


@pytest.mark.parametrize("path", ["schema", "query"])
async def test_slow_external_io_releases_pool_and_discounts_revoked_results(
    api, runtime, monkeypatch, path
):
    platform, _ = runtime
    owner = {"X-User-ID": "db" + uuid4().hex}
    setup = {
        "name": "Fixture",
        "dsn": "postgresql://fixture@localhost/fixture",
        "tables": [{"schema_name": "public", "table_name": "events", "watermark": "changed"}],
    }
    response = await api.post(f"{PREFIX}/db-connections", headers=owner, json=setup)
    url = f"{PREFIX}/db-connections/{response.raise_for_status().json()['id']}"
    entered, release = Event(), Event()

    def wait_for_revocation(*_):
        entered.set()
        assert release.wait(8)
        return [] if path == "schema" else {"rows": [[1]], "columns": ["id"]}

    driver = "inspect_schema" if path == "schema" else "run_read_query"
    monkeypatch.setattr(f"vector_rag.api_database.{driver}", wait_for_revocation)
    pending = asyncio.create_task(
        api.get(url + "/schema", headers=owner)
        if path == "schema"
        else api.post(url + "/query", headers=owner, json={"sql": "SELECT id FROM events"})
    )
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        assert platform.engine.pool.checkedout() == 0
        changed = await asyncio.wait_for(
            api.put(url, headers=owner, json={**setup, "name": "New revision"}),
            timeout=3,
        )
        assert changed.raise_for_status().json()["revision"] == 2
    finally:
        release.set()
        stale = await pending
    assert stale.status_code == 409
    assert stale.json()["code"] == "connection_changed"
