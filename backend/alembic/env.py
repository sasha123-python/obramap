"""Async Alembic env. URL comes from app settings (or -x db_url=...)."""

import asyncio
from logging.config import fileConfig

from alembic import context
from geoalchemy2 import alembic_helpers
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  (registers all tables)
from app.core.config import settings
from app.core.db import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
DB_URL = context.get_x_argument(as_dictionary=True).get("db_url", settings.DATABASE_URL)


def include_object(obj, name, type_, reflected, compare_to):
    # Ignore tables that exist in the DB but not in our models (PostGIS: spatial_ref_sys etc.)
    if type_ == "table" and reflected and compare_to is None:
        return False
    return alembic_helpers.include_object(obj, name, type_, reflected, compare_to)


def _configure(connection=None):
    context.configure(
        connection=connection,
        url=None if connection else DB_URL,
        target_metadata=target_metadata,
        include_object=include_object,
        process_revision_directives=alembic_helpers.writer,
        render_item=alembic_helpers.render_item,
        compare_type=True,
    )


def run_offline():
    _configure()
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection):
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_online():
    engine = create_async_engine(DB_URL)
    async with engine.connect() as conn:
        await conn.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
