"""Fixes from the 26 Nov 2026 code review: names, Stop, restore protection, odd folder names."""
import asyncio
import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-review"


@pytest.fixture()
def home():
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    return HOME


def test_long_names_keep_their_id_and_extension():
    from phoneharbor.messages import safe_name

    title = "A very long group chat name that goes on and on about the weekend plans"
    a, b = safe_name(f"{title} [12]"), safe_name(f"{title} [13]")
    assert a != b and a.endswith(" [12]") and len(a) <= 60
    note = safe_name("Shopping list " * 20 + " [7].txt", 120)
    assert note.endswith(" [7].txt") and len(note) <= 120
    assert safe_name("CON") == "_CON" and safe_name("nul.txt") == "_nul.txt"
    assert safe_name("a/b:c") == "a_b_c" and safe_name("...") == "chat"


def test_backup_folder_with_odd_characters_opens(home):
    from phoneharbor import system

    folder = home / "Backups #1 ?50% off"
    if os.name == "nt":  # ? can't be in a Windows file name
        folder = home / "Backups #1 50% off"
    folder.mkdir()
    db = folder / "Manifest.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    ro = sqlite3.connect(system.ro_uri(db), uri=True)
    try:
        assert ro.execute("SELECT x FROM t").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (2)")  # still read-only
    finally:
        ro.close()


def test_stop_really_stops_threaded_work():
    from phoneharbor.jobs import Jobs

    steps: list[int] = []

    def work(job):  # a slow export in a worker thread
        for i in range(200):
            job.update(progress=i / 2, detail=f"step {i}")
            steps.append(i)
            time.sleep(0.01)
        return {"done": True}

    async def run():
        jobs = Jobs()
        job = jobs.start("export-data", "Export", lambda j: asyncio.to_thread(work, j), threaded=True)
        await asyncio.sleep(0.1)
        assert jobs.cancel(job.id)
        assert job.status == "running" and job.detail == "Stopping…"  # not claimed stopped before it is
        await job.task
        return job

    job = asyncio.run(run())
    done_at_stop = len(steps)
    time.sleep(0.1)
    assert job.status == "cancelled" and len(steps) == done_at_stop < 200  # the thread did not keep going


def test_restore_cannot_be_stopped():
    from phoneharbor.jobs import Jobs

    async def run():
        jobs = Jobs()

        async def work(job):
            job.cancellable = False  # as run_restore does
            for _ in range(20):
                await asyncio.sleep(0.01)
                job.update(progress=50)
            return {}

        job = jobs.start("transfer", "Move", work)
        await asyncio.sleep(0.05)
        assert not jobs.cancel(job.id) and job.to_dict()["cancellable"] is False
        await job.task
        return job

    assert asyncio.run(run()).status == "done"


def test_server_refuses_stop_and_delete_during_a_transfer(home):
    import importlib

    from fastapi.testclient import TestClient

    from phoneharbor import backups, paths, settings

    importlib.reload(paths)
    paths.ensure_dirs()
    importlib.reload(settings)
    importlib.reload(backups)
    from phoneharbor import demo, server

    importlib.reload(server)
    app = server.create_app(demo=True, token="t")
    folder = demo.make_sample_backup(paths.BACKUPS)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as c:
        h = {"X-PH-Token": "t"}
        jobs = app.state.jobs
        gate = asyncio.Event()

        async def slow(job):
            job.cancellable = False
            await gate.wait()

        job = c.portal.call(lambda: _start(jobs, slow))
        r = c.post(f"/api/jobs/{job.id}/cancel", headers=h)
        assert r.status_code == 400 and "can't be stopped" in r.json()["error"]
        r = c.post("/api/backups/delete", json={"path": str(folder)}, headers=h)
        assert r.status_code == 400 and "transfer is running" in r.json()["error"]
        assert folder.exists()
        c.portal.call(gate.set)


async def _start(jobs, work):
    return jobs.start("transfer", "Move", work)
