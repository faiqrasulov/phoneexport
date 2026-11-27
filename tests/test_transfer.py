"""Phone-to-phone transfer (checks + WhatsApp merge) and the photo/video converter."""
import asyncio
import hashlib
import os
import plistlib
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-transfer"


@pytest.fixture()
def env():
    shutil.rmtree(HOME, ignore_errors=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import backups, converter, demo, messages, paths, settings, transfer

    importlib.reload(paths)
    paths.ensure_dirs()
    for m in (settings, backups, messages, transfer, converter, demo):
        importlib.reload(m)
    return paths, transfer, demo, messages, converter


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_whatsapp_merge(env):
    paths, transfer, demo, messages, _ = env
    src = demo.make_sample_backup(paths.BACKUPS / "src", "SRC-UDID", "Old iPhone")
    dst = demo.make_sample_backup(paths.BACKUPS / "dst", "DST-UDID", "New iPhone")
    demo._strip_whatsapp(dst)  # the new phone has no chats yet
    sms_fid = hashlib.sha1(b"HomeDomain-Library/SMS/sms.db").hexdigest()
    sms_before = _sha(dst / sms_fid[:2] / sms_fid)
    with open(src / "Manifest.plist", "rb") as fh:
        m = plistlib.load(fh)
    m["Applications"] = {"net.whatsapp.WhatsApp": {"CFBundleIdentifier": "net.whatsapp.WhatsApp", "Path": "/x"}}
    with open(src / "Manifest.plist", "wb") as fh:
        plistlib.dump(m, fh)

    r = transfer.merge_app_data(src, dst, "net.whatsapp.WhatsApp")
    assert r["files_copied"] >= 2 and r["domains"] == ["AppDomainGroup-group.net.whatsapp.WhatsApp.shared"]
    s = messages.open_chat_session("whatsapp", dst, None)
    try:
        assert [c["title"] for c in s.chats()] == ["Family 🏡", "Aysel Mammadova"]  # the old phone's chats, now in the new backup
    finally:
        s.close()
    assert _sha(dst / sms_fid[:2] / sms_fid) == sms_before  # the new phone's own data is untouched
    with open(dst / "Manifest.plist", "rb") as fh:
        assert "net.whatsapp.WhatsApp" in plistlib.load(fh)["Applications"]
    with open(dst / "Info.plist", "rb") as fh:
        assert "net.whatsapp.WhatsApp" in plistlib.load(fh)["Installed Applications"]


def test_merge_refuses_encrypted_and_missing(env):
    paths, transfer, demo, _, _ = env
    src = demo.make_sample_backup(paths.BACKUPS / "src", "SRC-UDID", "Old iPhone")
    dst = demo.make_sample_backup(paths.BACKUPS / "dst", "DST-UDID", "New iPhone")
    from phoneharbor.errors import UserFacingError

    demo._strip_whatsapp(src)
    with pytest.raises(UserFacingError, match="end-to-end encrypted"):
        transfer.merge_app_data(src, dst, "net.whatsapp.WhatsApp")
    with open(dst / "Manifest.plist", "rb") as fh:
        m = plistlib.load(fh)
    m["IsEncrypted"] = True
    with open(dst / "Manifest.plist", "wb") as fh:
        plistlib.dump(m, fh)
    with pytest.raises(UserFacingError, match="Encrypted backups"):
        transfer.merge_app_data(src, dst, "net.whatsapp.WhatsApp")


def _roomy_disk(transfer, monkeypatch):
    """The sample phones store ~110 GB; act as if this computer had room, whatever its real free space."""
    real = transfer.backups.describe_location
    monkeypatch.setattr(transfer.backups, "describe_location", lambda root: {**real(root), "free_gb": 1000.0})


def test_preflight(env, monkeypatch):
    _, transfer, demo, _, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}
    ok = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, "whatsapp"))
    assert ok["ok"], ok["checks"]
    assert any("Find My" in c["text"] for c in ok["checks"])
    back = asyncio.run(transfer.preflight(d, demo.DEMO_UDID_2, demo.DEMO_UDID, "everything"))
    assert not back["ok"] and any("older than" in c["text"] for c in back["checks"])  # 18.6 backup onto 18.5
    from phoneharbor.errors import UserFacingError

    with pytest.raises(UserFacingError):
        asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID, "whatsapp"))
    demo.DEMO_PHONES[demo.DEMO_UDID_2]["product_type"] = "iPad14,1"
    try:
        ipad = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, "whatsapp"))
        assert not ipad["ok"] and any("linked device" in c["text"] for c in ipad["checks"])
    finally:
        demo.DEMO_PHONES[demo.DEMO_UDID_2]["product_type"] = "iPhone17,3"


def test_demo_transfer_runs_real_merge(env, monkeypatch):
    paths, transfer, demo, messages, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}

    class J:
        progress = None

        def update(self, progress=None, detail=None):
            if progress is not None:
                assert progress >= (self.progress or 0) - 0.001  # progress never goes backwards
                self.progress = progress

    r = asyncio.run(d.demo_transfer(J(), demo.DEMO_UDID, demo.DEMO_UDID_2, "whatsapp"))
    assert r["files"] >= 2 and "verify the same phone number" in r["next"]
    assert not (paths.BACKUPS / transfer.WORK_FOLDER).exists()  # the working copy is cleaned up


def test_converter_photos(env):
    paths, _, _, _, converter = env
    src = HOME / "in"
    src.mkdir(parents=True)
    from phoneharbor.demo import _jpeg

    (src / "a.jpg").write_bytes(_jpeg((200, 80, 40), "x"))
    from phoneharbor import system

    system.make_heic(src / "a.jpg", src / "IMG_1.HEIC")
    info = converter.describe([str(src)])
    assert info["photos"] == 2 and info["videos"] == 0

    class J:
        def update(self, progress=None, detail=None):
            pass

    r = converter.convert(J(), [str(src)], next_to_originals=False, dest=str(HOME / "out"))
    assert r["converted"] == 1 and r["skipped"] == 1 and not r["failed"]  # the JPEG is already a JPEG
    out = HOME / "out" / "IMG_1.jpg"
    assert out.read_bytes()[:3] == b"\xff\xd8\xff"
    assert (src / "IMG_1.HEIC").exists()  # originals untouched


# ---------------------------------------------------------------- moving any app's data (Viber, WeChat, LINE…)
def test_app_plan_leaves_shared_data_alone(env):
    _, transfer, _, _, _ = env
    plan = transfer.app_plan({"com.facebook.Messenger": ["group.com.facebook.Messenger", "group.com.facebook.family"],
                              "com.burbn.instagram": ["group.com.facebook.family"]}, "com.facebook.Messenger")
    assert plan["domains"] == ["AppDomain-com.facebook.Messenger", "AppDomainGroup-group.com.facebook.Messenger"]
    assert plan["shared"] == {"group.com.facebook.family": ["com.burbn.instagram"]}  # Instagram's part stays as it is


def test_viber_merge_moves_only_viber(env):
    paths, transfer, demo, _, _ = env
    src = demo.make_sample_backup(paths.BACKUPS / "src", "SRC-UDID", "Old iPhone")
    dst = demo.make_sample_backup(paths.BACKUPS / "dst", "DST-UDID", "New iPhone")
    import sqlite3
    con = sqlite3.connect(dst / "Manifest.db")
    viber = [r for r in con.execute("SELECT fileID, domain FROM Files WHERE domain LIKE '%viber%'")]
    for fid, _ in viber:  # the new phone has Viber installed but no chats yet
        (dst / fid[:2] / fid).unlink(missing_ok=True)
    con.execute("DELETE FROM Files WHERE domain LIKE '%viber%'")
    con.commit()
    others_before = con.execute("SELECT COUNT(*) FROM Files WHERE domain NOT LIKE '%viber%'").fetchone()[0]
    con.close()
    plan = transfer.app_plan({"com.viber": ["group.viber.share.container"]}, "com.viber")
    r = transfer.merge_app_data(src, dst, "com.viber", plan, "Viber")
    assert sorted(r["domains"]) == ["AppDomain-com.viber", "AppDomainGroup-group.viber.share.container"] and r["files_copied"] >= 2
    con = sqlite3.connect(dst / "Manifest.db")
    assert con.execute("SELECT COUNT(*) FROM Files WHERE domain NOT LIKE '%viber%'").fetchone()[0] == others_before  # nothing else touched
    con.close()


def test_app_checks(env, monkeypatch):
    _, transfer, demo, _, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}
    ok = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, "app", "com.viber"))
    assert ok["ok"], ok["checks"]
    assert ok["app"]["name"] == "Viber" and "AppDomainGroup-group.viber.share.container" in ok["app"]["plan"]["domains"]
    tg = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, "app", "ph.telegra.Telegraph"))
    assert not tg["ok"] and any("keeps your chats online" in c["text"] for c in tg["checks"])
    shared = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, "app", "com.example.messenger"))
    assert any("shares some data with Photo Studio" in c["text"] for c in shared["checks"])


def test_demo_app_transfer_runs(env, monkeypatch):
    paths, transfer, demo, _, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}

    class J:
        def update(self, progress=None, detail=None):
            pass

    r = asyncio.run(d.demo_transfer(J(), demo.DEMO_UDID, demo.DEMO_UDID_2, "app", "", "com.viber"))
    assert r["files"] >= 2 and "open Viber and sign in" in r["next"]
    assert not (paths.BACKUPS / transfer.WORK_FOLDER).exists()


# ---------------------------------------------------------------- fixes from the bug check of the app move (26 Nov)
def _mini_backup(folder: Path, rows, apps=None) -> Path:
    """A tiny unencrypted backup: rows = (domain, relativePath, flags, data or None)."""
    import sqlite3

    folder.mkdir(parents=True)
    con = sqlite3.connect(folder / "Manifest.db")
    con.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    for domain, rel, flags, data in rows:
        fid = hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()
        con.execute("INSERT INTO Files VALUES (?,?,?,?,?)", (fid, domain, rel, flags, b""))
        if flags == 1:
            (folder / fid[:2]).mkdir(exist_ok=True)
            (folder / fid[:2] / fid).write_bytes(data or b"x")
    con.commit()
    con.close()
    for name in ("Manifest.plist", "Info.plist"):
        with open(folder / name, "wb") as fh:
            plistlib.dump({"IsEncrypted": False, "Applications": dict(apps or {})}, fh)
    return folder


def _domains(folder: Path) -> set:
    import sqlite3

    con = sqlite3.connect(folder / "Manifest.db")
    try:
        return {d for (d,) in con.execute("SELECT DISTINCT domain FROM Files")}
    finally:
        con.close()


def test_group_shared_with_an_app_only_on_the_new_phone_is_kept(env):
    """Messenger moves; Instagram is only on the new phone and shares group.fam with it: Instagram's part stays."""
    _, transfer, _, _, _ = env
    src_groups = {"com.fb.Messenger": ["group.fam", "group.com.fb.Messenger"]}
    dst_groups = {"com.fb.Messenger": ["group.fam", "group.com.fb.Messenger"], "com.ig": ["group.fam"]}
    plan = transfer.app_plan(transfer.merge_groups(src_groups, dst_groups), "com.fb.Messenger")
    assert plan["shared"] == {"group.fam": ["com.ig"]}
    src = _mini_backup(HOME / "s1", [("AppDomain-com.fb.Messenger", "Documents/a", 1, b"src"),
                                     ("AppDomainGroup-group.fam", "shared", 1, b"src-fam")])
    dst = _mini_backup(HOME / "d1", [("AppDomain-com.fb.Messenger", "Documents/b", 1, b"dst"),
                                     ("AppDomainGroup-group.fam", "ig-only", 1, b"instagram")])
    transfer.merge_app_data(src, dst, "com.fb.Messenger", plan, "Messenger")
    fid = hashlib.sha1(b"AppDomainGroup-group.fam-ig-only").hexdigest()
    assert (dst / fid[:2] / fid).read_bytes() == b"instagram"


def test_a_longer_app_id_keeps_its_extensions(env):
    """co.vpn and co.vpn.free (both on the user's test phone): moving co.vpn leaves co.vpn.free's extension alone."""
    _, transfer, _, _, _ = env
    plan = transfer.app_plan({"co.vpn": [], "co.vpn.free": []}, "co.vpn")
    assert plan["siblings"] == ["co.vpn.free"]
    src = _mini_backup(HOME / "s2", [("AppDomain-co.vpn", "Documents/a", 1, b"src"),
                                     ("AppDomainPlugin-co.vpn.widget", "Library/w", 1, b"src-widget")])
    dst = _mini_backup(HOME / "d2", [("AppDomain-co.vpn", "Documents/a", 1, b"dst"),
                                     ("AppDomainPlugin-co.vpn.free.widget", "Library/w", 1, b"free-widget")])
    r = transfer.merge_app_data(src, dst, "co.vpn", plan, "VPN")
    assert sorted(r["domains"]) == ["AppDomain-co.vpn", "AppDomainPlugin-co.vpn.widget"]
    assert "AppDomainPlugin-co.vpn.free.widget" in _domains(dst)


def test_folders_only_is_nothing_to_move(env):
    """A real backup lists an installed app's folders even when it keeps no files there: refuse, remove nothing."""
    _, transfer, _, _, _ = env
    from phoneharbor.errors import UserFacingError

    plan = transfer.app_plan({"com.x": []}, "com.x")
    src = _mini_backup(HOME / "s3", [("AppDomain-com.x", "Documents", 2, None), ("AppDomain-com.x", "Library", 2, None)])
    dst = _mini_backup(HOME / "d3", [("AppDomain-com.x", "Documents/chats.db", 1, b"keep me")])
    with pytest.raises(UserFacingError, match="no data for X"):
        transfer.merge_app_data(src, dst, "com.x", plan, "X")
    fid = hashlib.sha1(b"AppDomain-com.x-Documents/chats.db").hexdigest()
    assert (dst / fid[:2] / fid).read_bytes() == b"keep me" and "AppDomain-com.x" in _domains(dst)


def test_unclaimed_group_named_after_the_app_stops_the_move(env):
    """If the phone didn't list a group the app really uses, stop instead of moving half the app."""
    _, transfer, _, _, _ = env
    from phoneharbor.errors import UserFacingError

    plan = transfer.app_plan({"com.y": []}, "com.y")
    src = _mini_backup(HOME / "s4", [("AppDomain-com.y", "Documents/a", 1, b"a"), ("AppDomainGroup-group.com.y.shared", "db", 1, b"db")])
    with pytest.raises(UserFacingError, match="can't tell whose"):
        transfer.check_source(src, "com.y", plan, "Y")
    ok = transfer.app_plan({"com.y": ["group.com.y.shared"]}, "com.y")
    assert "AppDomainGroup-group.com.y.shared" in transfer.check_source(src, "com.y", ok, "Y")
    assert transfer.app_plan({"com.y": None}, "com.y")["unreadable"]


def test_the_new_phones_app_registration_is_kept(env):
    _, transfer, _, _, _ = env
    plan = transfer.app_plan({"com.z": []}, "com.z")
    src = _mini_backup(HOME / "s5", [("AppDomain-com.z", "Documents/a", 1, b"a")], {"com.z": {"CFBundleVersion": "9", "Path": "/old"}})
    dst = _mini_backup(HOME / "d5", [], {"com.z": {"CFBundleVersion": "9", "Path": "/new"}})
    transfer.merge_app_data(src, dst, "com.z", plan, "Z")
    for name in ("Manifest.plist", "Info.plist"):
        with open(dst / name, "rb") as fh:
            assert plistlib.load(fh)["Applications"]["com.z"]["Path"] == "/new"


def test_older_app_on_the_new_phone_is_refused(env, monkeypatch):
    _, transfer, demo, _, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}
    real_apps = d.apps

    async def older_on_new(udid):
        apps = await real_apps(udid)
        if udid == demo.DEMO_UDID_2:
            for a in apps:
                if a["bundle_id"] in ("com.viber", "net.whatsapp.WhatsApp"):
                    a["version"] = "24.1" if a["bundle_id"] == "com.viber" else "25.4"
        return apps

    d.apps = older_on_new
    for mode, app in (("app", "com.viber"), ("whatsapp", None)):
        r = asyncio.run(transfer.preflight(d, demo.DEMO_UDID, demo.DEMO_UDID_2, mode, app))
        assert not r["ok"] and any("Update it on" in c["text"] for c in r["checks"]), mode


def test_demo_messenger_pro_moves_and_leaves_the_shared_part(env, monkeypatch):
    paths, transfer, demo, _, _ = env
    _roomy_disk(transfer, monkeypatch)
    d = demo.DemoDevices()
    d.trusted = {demo.DEMO_UDID, demo.DEMO_UDID_2}

    class J:
        def update(self, progress=None, detail=None):
            pass

    seen = {}
    real_merge = transfer.merge_app_data

    def spy(*a, **k):
        seen.update(real_merge(*a, **k))
        return seen

    monkeypatch.setattr(transfer, "merge_app_data", spy)
    r = asyncio.run(d.demo_transfer(J(), demo.DEMO_UDID, demo.DEMO_UDID_2, "app", "", "com.example.messenger"))
    assert r["files"] >= 2 and "AppDomainGroup-group.com.example.family" not in seen["domains"]


def test_app_list_works_before_the_new_phone_trusts_this_computer(env):
    """The tiles show the sending phone's apps even when the receiving phone hasn't tapped Trust yet."""
    import importlib
    import time

    from fastapi.testclient import TestClient

    from phoneharbor import server

    importlib.reload(server)
    _, _, demo, _, _ = env
    with TestClient(server.create_app(demo=True, token="t"), base_url="http://127.0.0.1", raise_server_exceptions=False) as c:
        h = {"X-PH-Token": "t"}
        c.post(f"/api/devices/{demo.DEMO_UDID}/pair", headers=h, json={})  # only the sending phone trusts this computer
        url = f"/api/transfer/apps?source={demo.DEMO_UDID}&target={demo.DEMO_UDID_2}"
        for _ in range(20):
            r = c.get(url, headers=h)
            if r.status_code == 200:
                break
            time.sleep(0.5)
        assert r.status_code == 200, r.text
        apps = {a["bundle"]: a for a in r.json()["apps"]}
        assert apps["com.viber"]["on_target"] is None and "net.whatsapp.WhatsApp" in apps  # unknown, not "missing"
