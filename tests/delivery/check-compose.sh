#!/usr/bin/env bash
# Run the production demo in a disposable checkout on an isolated Docker engine.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
python="${VECTOR_DELIVERY_PYTHON:-python3}"
export COMPOSE_PROJECT_NAME="vector-delivery-$("$python" -c 'import secrets; print(secrets.token_hex(6))')"
export VECTOR_WEB_PORT="${VECTOR_WEB_PORT:-3080}"
export VECTOR_PUBLIC_URL="http://127.0.0.1:${VECTOR_WEB_PORT}"
compose=(docker compose --profile app --profile demo)

"$python" examples/configure.py

cleanup() {
  local result=$?
  trap - EXIT
  if (( result != 0 )); then
    "${compose[@]}" ps --all || true
  fi
  if ! "${compose[@]}" down --volumes; then
    if (( result == 0 )); then
      result=1
    fi
  fi
  exit "$result"
}
trap cleanup EXIT

# Provision the project network and the orders fixture's certificate first.
"${compose[@]}" up -d demo-orders
network_subnet="$(docker network inspect "${COMPOSE_PROJECT_NAME}_default" --format '{{(index .IPAM.Config 0).Subnet}}')"
printf 'VRAG_EXTERNAL_DB_CIDRS=%s\n' "$network_subnet" >> backend/.env

"${compose[@]}" config --quiet
# API, worker, migration, and both server fixtures share the backend image.
# 分开构建各镜像，限制并行构建带来的资源开销。
"${compose[@]}" build api
"${compose[@]}" build phoenix
"${compose[@]}" build web
"${compose[@]}" up --no-build --wait --wait-timeout 180

urls=(
  "${VECTOR_PUBLIC_URL}/readyz"
  "${VECTOR_PUBLIC_URL}/phoenix/healthz"
  'http://127.0.0.1:18990/health'
)
for url in "${urls[@]}"; do
  curl --silent --show-error --fail --max-time 5 --retry 30 --retry-delay 2 --retry-all-errors "$url" >/dev/null
done

# 仅检测上游健康端点无法证明镜像带有 Vector 的助手扩展。
curl --silent --show-error --fail --max-time 5 \
  "${VECTOR_PUBLIC_URL}/phoenix/vector-assistant/status" |
  "$python" -c 'import json, sys; assert json.load(sys.stdin)["routing"] == "vector"'

"${compose[@]}" exec -T api python - --url http://127.0.0.1:8000 < examples/check_orders.py
"${compose[@]}" exec -T demo-sap python - < examples/check_sap_mcp.py
node tests/delivery/check-web.cjs "$VECTOR_PUBLIC_URL" http://demo-model:18990/v1

if [[ "${VECTOR_DELIVERY_CHECK_BACKEND:-0}" == 1 ]]; then
  export VRAG_TEST_DATABASE_URL="postgresql+psycopg://vector:${VRAG_POSTGRES_PASSWORD:-vector-local}@127.0.0.1:${VECTOR_POSTGRES_PORT:-55432}/vector_rag"
  export VRAG_TEST_POSTGRES_DSN="$VRAG_TEST_DATABASE_URL"
  export VRAG_TEST_QDRANT_URL="http://127.0.0.1:${VECTOR_QDRANT_PORT:-56333}"
  export VRAG_TEST_PHOENIX_API_URL="http://127.0.0.1:${VECTOR_PHOENIX_PORT:-6006}"
  # 模型响应使用固定夹具，SQL、向量索引和评测服务连接本次部署。
  uv run --project backend --locked pytest -q \
    backend/tests/test_agent.py::test_agent_rag_and_sql_tool_calling_with_retry_and_citations \
    'backend/tests/test_database.py::test_external_batch_sync_preserves_row_lineage_and_reconciles_deletions[postgres]' \
    backend/tests/test_evaluation_platform.py::test_phoenix_dataset_runs_through_authenticated_agent_worker
fi
