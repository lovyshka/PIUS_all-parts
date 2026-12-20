"""Два явно выбранных транспорта MCP. В обоих случаях передается только снимок."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from mcp import StdioServerParameters

from app.repositories.db import ROOT, connect

IMAGE = "opttrade-mcp:local"


def mode():
    return os.getenv("MCP_MODE", "stdio").strip().lower()


@contextmanager
def snapshot(path):
    # Каталог проекта доступен локальной VM Colima. Монтируется только файл.
    directory = ROOT / "data"
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mcp-", dir=directory) as work:
        target = Path(work) / "catalog.sqlite3"
        with (
            closing(connect(path, True)) as source,
            closing(sqlite3.connect(target)) as dest,
        ):
            source.execute("BEGIN")
            with dest:
                for table, columns in [
                    ("products", "code,name,unit,category"),
                    ("available", "product,warehouse,free"),
                ]:
                    dest.execute(f"CREATE TABLE {table} ({columns})")
                    params = ",".join("?" for _ in columns.split(","))
                    dest.executemany(
                        f"INSERT INTO {table} VALUES ({params})",
                        source.execute(f"SELECT {columns} FROM {table}"),
                    )
        target.chmod(0o444)
        yield target


def docker_args(target, name):
    return [
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "-i",
        "--network=none",
        "--read-only",
        "--user=65532:65532",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=256m",
        "--memory-swap=256m",
        "--cpus=1",
        "--pids-limit=32",
        "--mount",
        f"type=bind,src={target},dst=/catalog.sqlite3,readonly",
        IMAGE,
    ]


@contextmanager
def transport(path, selected):
    if selected not in ("stdio", "docker"):
        raise ValueError("MCP_MODE")
    with snapshot(path) as target:
        if selected == "stdio":
            yield StdioServerParameters(
                command=sys.executable,
                args=["-m", "app.integrations.mcp_server", str(target)],
                cwd=str(ROOT),
                env={"PYTHONNOUSERSITE": "1"},
            )
            return
        name = "opttrade-" + uuid.uuid4().hex
        try:
            yield StdioServerParameters(
                command="docker", args=docker_args(target, name)
            )
        finally:
            # При прерывании docker run процесс клиента может закрыться раньше контейнера.
            try:
                subprocess.run(
                    ["docker", "rm", "-f", name],
                    timeout=2,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
