"""Fresh PostgreSQL 16 cluster with random credentials and a separate DB per test."""

import os
import secrets
import subprocess
import time
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql

from doclens.settings import Settings
from doclens.storage.db import Database

POSTGRES = "postgres:16-alpine@sha256:38fc304aa5b136f221507ef048367b45c83eb46f171b72bb944de128966a79d6"


@pytest.fixture(scope="session")
def postgres_cluster():
    password = secrets.token_hex(32)
    name = "doclens-pytest-" + secrets.token_hex(8)
    env = dict(os.environ, POSTGRES_PASSWORD=password)

    def docker(*args):
        return subprocess.check_output(
            ["docker", *args], env=env, text=True, timeout=120
        ).strip()

    cid = docker(
        "run",
        "--rm",
        "-d",
        "--name",
        name,
        "-e",
        "POSTGRES_PASSWORD",
        "-e",
        "POSTGRES_USER=doclens",
        "-p",
        "127.0.0.1::5432",
        "--tmpfs",
        "/var/lib/postgresql/data:rw,size=768m",
        POSTGRES,
    )
    try:
        addr = docker("port", cid, "5432/tcp")
        assert addr.startswith("127.0.0.1:")
        params = {
            "host": "127.0.0.1",
            "port": int(addr.split(":")[1]),
            "user": "doclens",
            "password": password,
        }
        for attempt in range(60):
            try:
                with psycopg.connect(**params, dbname="postgres", connect_timeout=2):
                    break
            except psycopg.OperationalError:
                if attempt == 59:
                    raise
                time.sleep(0.25)
        yield params, cid
    finally:
        if docker("inspect", "--format", "{{.Name}}", cid) == "/" + name:
            docker("stop", "--time", "3", cid)


@pytest.fixture(scope="session")
def postgres(postgres_cluster):
    return postgres_cluster[0]


@pytest.fixture
def empty_database(postgres, tmp_path):
    with fresh_database(postgres, tmp_path) as db:
        yield db


@contextmanager
def fresh_database(postgres, tmp_path):
    dbname = "doclens_test_" + secrets.token_hex(6)
    with psycopg.connect(**postgres, dbname="postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    db = Database(
        Settings(
            profile="test",
            db_host=postgres["host"],
            db_port=postgres["port"],
            db_name=dbname,
            db_password=postgres["password"],
            data_dir=tmp_path,
        )
    )
    try:
        yield db
    finally:
        db.dispose()
        with psycopg.connect(**postgres, dbname="postgres", autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(dbname))
            )


@pytest.fixture
def database(empty_database):
    empty_database.migrate()
    return empty_database


@pytest.fixture
def client(database):
    from tests.support.api import Client

    client = Client(database)
    try:
        yield client
    finally:
        client.app.state.db.dispose()
