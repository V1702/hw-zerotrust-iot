"""Alembic environment (Task 10.6).

Runs migrations against the gateway PostgreSQL database. Requires a working
SQLAlchemy/Alembic install (production / CI Linux). On the Python 3.13
Windows-Store dev box SQLAlchemy fails to import — use gateway/db/migrate.py
there instead.
"""
from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

# Allow ${DB_PASSWORD} interpolation from the environment.
if config.get_main_option("sqlalchemy.url"):
    url = config.get_main_option("sqlalchemy.url")
    url = url.replace("${DB_PASSWORD}", os.environ.get("DB_PASSWORD", ""))
    config.set_main_option("sqlalchemy.url", url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None  # raw-SQL migrations (no declarative models)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        literal_binds=True, dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.", poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
