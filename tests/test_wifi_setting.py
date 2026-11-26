"""The "Connect over Wi-Fi" switch: read, turn on and off (demo phone), refused during a backup."""
import asyncio
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-wifi"


def test_wifi_switch():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from fastapi.testclient import TestClient

    from phoneharbor import demo, paths, server

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(server)
    app = server.create_app(demo=True, token="t")
    h = {"X-PH-Token": "t"}
    url = f"/api/devices/{demo.DEMO_UDID}/wifi"
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as c:
        assert c.get(url, headers=h).json() == {"enabled": False}
        assert c.post(url, headers=h, json={"enabled": True}).json() == {"enabled": True}
        assert c.get(url, headers=h).json() == {"enabled": True}
        jobs = app.state.jobs
        gate = asyncio.Event()

        async def slow(job):
            await gate.wait()

        async def start():
            return jobs.start("backup", "Backing up", slow, demo.DEMO_UDID)

        c.portal.call(start)  # a backup running inside the app
        r = c.post(url, headers=h, json={"enabled": False})
        assert r.status_code == 400 and "backup" in r.json()["error"]  # not while the phone is being backed up
        c.portal.call(gate.set)
