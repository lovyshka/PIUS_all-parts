"""Явная проверка собственного контейнера на временных данных."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agents.harness import with_tools
from app.integrations import sandbox
from scripts.init_db import initialize

PROBE = """
import sys, os, sqlite3, socket
assert os.geteuid()==65532
assert not os.path.exists(sys.argv[1]) and not os.path.exists('/var/run/docker.sock')
assert 'LLM_API_KEY' not in os.environ
assert [name for _,name in socket.if_nameindex()]==['lo']
status=dict(line.strip().split(':',1) for line in open('/proc/self/status') if ':' in line)
assert int(status['CapEff'],16)==0 and int(status['NoNewPrivs'])==1
db=sqlite3.connect('/catalog.sqlite3')
assert set(db.execute("SELECT name FROM sqlite_master"))=={('products',),('available',)}
try:
    db.execute("DELETE FROM products")
except sqlite3.OperationalError as e:
    assert 'readonly' in str(e)
else:
    raise AssertionError('Запись разрешена')
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=8).strip()


async def check(path, marker, expire):
    args = sandbox.docker_args
    ready = False

    def track(target, name):
        nonlocal snapshot, container
        snapshot, container = target, name
        return args(target, name)

    snapshot = container = None

    async def probe(tools):
        nonlocal ready
        ready = True
        if expire:
            await asyncio.sleep(30)
            return
        assert (await tools.call("search_products", query="кофе")).products[
            0
        ].code == "P01"
        assert (await tools.call("get_stock", code="P01", warehouse="А")).free == 60
        assert (await tools.call("get_product_details", code="P02")).name == "Чай"
        config = json.loads(
            docker("inspect", "--format", "{{json .HostConfig}}", container)
        )
        assert config["ReadonlyRootfs"] and config["NetworkMode"] == "none"
        assert (config["Memory"], config["NanoCpus"], config["PidsLimit"]) == (
            256 * 1024**2,
            10**9,
            32,
        )
        mounts = json.loads(
            docker("inspect", "--format", "{{json .Mounts}}", container)
        )
        assert (
            len(mounts) == 1
            and mounts[0]["Destination"] == "/catalog.sqlite3"
            and not mounts[0]["RW"]
        )
        docker("exec", container, "python", "-c", PROBE, str(marker))
        print(
            "OK: три инструмента, лимиты, UID, capabilities, no-new-privileges, сеть, файл, ключ и запрет записи"
        )

    with patch.object(sandbox, "docker_args", track):
        try:
            await with_tools(
                path, print, probe, selected="docker", timeout=4 if expire else 18
            )
        except TimeoutError:
            assert expire and ready
        else:
            assert not expire
    assert not snapshot.exists() and not docker(
        "ps", "-aq", "--filter", "name=" + container
    )
    print(
        "OK: контейнер и снимок удалены", "по тайм-ауту" if expire else "после успеха"
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Запустите без -O")
    os.environ["LLM_API_KEY"] = "synthetic-marker"
    with tempfile.TemporaryDirectory(dir=sandbox.ROOT) as folder:
        path = Path(folder) / "sandbox.sqlite3"
        initialize(path)
        marker = Path(folder) / "host-marker"
        marker.write_text("synthetic")
        for expire in (False, True):
            asyncio.run(check(path, marker, expire))
