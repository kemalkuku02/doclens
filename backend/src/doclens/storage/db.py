"""Database lifecycle and one transaction per command."""

import re
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from typing import Any
from uuid import UUID

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Connection, CursorResult, Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from doclens.application.errors import Problem
from doclens.settings import Settings

ROOT = Path(__file__).resolve().parents[3]
Row = Mapping[str, Any]


class UnitOfWork:
    def __init__(self, connection: Connection, workspace_id: UUID) -> None:
        self.connection = connection
        self.workspace_id = workspace_id

    def writable(self, *, preview: bool = False) -> bool:
        # Worker previews can finish while new claims and commands are paused.
        return bool(
            self.scalar(
                "SELECT pg_try_advisory_xact_lock_shared(:gate)",
                gate=42490217 if preview else 42490215,
            )
        )

    def require_writable(self, *, preview: bool = False) -> None:
        if not self.writable(preview=preview):
            raise Problem(
                503,
                "BACKUP_IN_PROGRESS",
                "Создаётся резервная копия. Повторите запись позже",
            )

    def execute(self, sql: str, **params: Any) -> CursorResult[Any]:
        return self.connection.execute(text(sql), {**params, "ws": self.workspace_id})

    def scalar(self, sql: str, **params: Any) -> Any:
        return self.execute(sql, **params).scalar_one_or_none()

    def one(self, sql: str, **params: Any) -> Row:
        return dict(self.execute(sql, **params).mappings().one())

    def find(self, sql: str, **params: Any) -> Row | None:
        row = self.execute(sql, **params).mappings().one_or_none()
        return dict(row) if row is not None else None

    def rows(self, sql: str, **params: Any) -> list[Row]:
        return [dict(row) for row in self.execute(sql, **params).mappings()]


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        expected = "doclens_" + settings.profile
        if settings.profile == "test":
            expected += "_([a-f0-9]{12})"
        if settings.db_name and not re.fullmatch(expected, settings.db_name):
            raise ValueError("Database does not match profile")

    @cached_property
    def engine(self) -> Engine:
        s = self.settings
        if not (s.db_name and s.db_password):
            raise RuntimeError("Database not configured")
        url = URL.create(
            "postgresql+psycopg",
            username=s.db_user,
            password=s.db_password.get_secret_value(),
            database=s.db_name,
            host=s.db_host,
            port=s.db_port,
        )
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_timeout=5,
            hide_parameters=True,
            connect_args={"connect_timeout": 3},
        )

    @staticmethod
    def config() -> Config:
        return Config(str(ROOT / "alembic.ini"))

    @cached_property
    def head(self) -> str:
        head = ScriptDirectory.from_config(self.config()).get_current_head()
        if head is None:
            raise RuntimeError("Missing migrations")
        return head

    @contextmanager
    def migration_connection(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(42490214)"))
            if conn.scalar(text("SELECT to_regclass('workspaces')")) is not None:
                marker = conn.scalar(text("SELECT profile FROM workspaces"))
                if marker is not None and marker != self.settings.profile:
                    raise RuntimeError("Workspace profile mismatch")
            if not conn.scalar(
                text("SELECT pg_try_advisory_xact_lock_shared(42490215)")
            ):
                raise RuntimeError("Backup in progress")
            yield conn

    def migrate(self) -> None:
        with self.migration_connection() as conn:
            cfg = self.config()
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            conn.execute(
                text(
                    "INSERT INTO workspaces(profile) SELECT :profile WHERE NOT EXISTS (SELECT FROM workspaces)"
                ),
                {"profile": self.settings.profile},
            )
            conn.execute(
                text("""
                INSERT INTO users(workspace_id,login)
                SELECT id,'operator' FROM workspaces ON CONFLICT DO NOTHING
            """)
            )
            conn.execute(
                text("""
                INSERT INTO memberships(workspace_id,user_id,role)
                SELECT workspace_id,id,'operator' FROM users WHERE login='operator'
                ON CONFLICT DO NOTHING
            """)
            )

    @cached_property
    def workspace_id(self) -> UUID:
        with self.engine.connect() as conn:
            workspace = conn.scalar(
                text("SELECT id FROM workspaces WHERE profile=:profile"),
                {"profile": self.settings.profile},
            )
            if workspace is None:
                raise LookupError("Workspace profile mismatch")
            return UUID(str(workspace))

    @contextmanager
    def open_uow(self, workspace_id: UUID) -> Iterator[UnitOfWork]:
        if workspace_id != self.workspace_id:
            raise LookupError("Unknown workspace")
        with self.engine.begin() as conn:
            yield UnitOfWork(conn, workspace_id)

    def heartbeat(self, owner: str, *, ocr: bool) -> None:
        with self.open_uow(self.workspace_id) as u:
            u.execute(
                """INSERT INTO worker_heartbeats(workspace_id,owner,seen_at,ocr)
                VALUES(:ws,:owner,clock_timestamp(),:ocr)
                ON CONFLICT(workspace_id,owner) DO UPDATE SET seen_at=excluded.seen_at, ocr=excluded.ocr""",
                owner=owner,
                ocr=ocr,
            )

    def readiness(self) -> dict[str, bool]:
        status = {
            "database": False,
            "migrations": False,
            "worker": False,
            "volume": False,
            "ocr": False,
        }
        try:
            with tempfile.TemporaryFile(dir=self.settings.data_dir) as test:
                test.write(b"ok")
                test.flush()
                status["volume"] = True
        except OSError:
            pass
        try:
            with self.engine.connect() as conn:
                status["database"] = conn.scalar(text("SELECT 1")) == 1
                status["migrations"] = (
                    conn.scalar(text("SELECT version_num FROM alembic_version"))
                    == self.head
                )
                if status["migrations"]:
                    alive = conn.execute(
                        text("""SELECT count(*),bool_or(ocr) FROM worker_heartbeats h
                      JOIN workspaces w ON w.id=h.workspace_id
                      WHERE w.profile=:profile AND seen_at>now()-interval '2 minutes'"""),
                        {"profile": self.settings.profile},
                    ).one()
                    status["worker"] = bool(alive[0])
                    status["ocr"] = bool(alive[1])
        except (SQLAlchemyError, RuntimeError, OSError):
            pass
        return status

    def dispose(self) -> None:
        if "engine" in self.__dict__:
            self.engine.dispose()


if __name__ == "__main__":
    Database(Settings.from_env()).migrate()
