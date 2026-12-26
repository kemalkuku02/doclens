"""Migrations always share the caller's transaction and advisory lock."""

from alembic import context


def run(connection):
    context.configure(connection=connection, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()


if "connection" in context.config.attributes:
    run(context.config.attributes["connection"])
else:
    from doclens.settings import Settings
    from doclens.storage.db import Database

    db = Database(Settings.from_env())
    with db.migration_connection() as connection:
        run(connection)
