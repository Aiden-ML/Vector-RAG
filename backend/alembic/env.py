"""Run schema migrations in the configured PostgreSQL database."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, pool

from alembic import context
from vector_rag.models import Base


class MigrationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VRAG_", env_file=".env", extra="ignore")
    database_url: SecretStr


url = MigrationSettings().database_url.get_secret_value()
if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
