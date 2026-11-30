"""PhoneExport Pro: the beta switch, the lock on Pro actions, and key activation (Polar's answers simulated)."""
import io
import os
import shutil
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home-licence"


@pytest.fixture()
def lic(monkeypatch):
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir(parents=True)
    os.environ["PHONEHARBOR_HOME"] = str(HOME)
    import importlib

    from phoneharbor import licence, paths, settings

    importlib.reload(paths)
    importlib.reload(settings)
    importlib.reload(licence)
    monkeypatch.setattr(licence, "BETA", False)
    monkeypatch.setattr(licence, "POLAR_ORG_ID", "org_test")
    monkeypatch.setattr(licence, "BUY_URL", "https://example.invalid/checkout")
    return licence


def test_beta_unlocks_everything(lic, monkeypatch):
    monkeypatch.setattr(lic, "BETA", True)
    lic.require("convert")  # no error
    assert lic.status()["pro"] and lic.status()["beta"]


def test_free_version_asks_for_pro(lic):
    with pytest.raises(lic.ProNeeded) as e:
        lic.require("transfer")
    assert "Phone-to-phone transfer is part of PhoneExport Pro" in str(e.value) and lic.PRICE in str(e.value)


def test_activate_and_remove_a_key(lic, monkeypatch):
    calls = []
    monkeypatch.setattr(lic, "_polar", lambda action, body: calls.append((action, body)) or {"id": "act_1"})
    st = lic.activate("  PH-ABCDEF-123456  ")
    assert st["pro"] and st["licensed"] and st["key_hint"] == "…123456"
    assert calls[0][0] == "activate" and calls[0][1]["key"] == "PH-ABCDEF-123456" and calls[0][1]["organization_id"] == "org_test"
    lic.require("convert")  # unlocked
    st = lic.deactivate()
    assert not st["pro"] and calls[1] == ("deactivate", {"key": "PH-ABCDEF-123456", "organization_id": "org_test", "activation_id": "act_1"})
    with pytest.raises(lic.ProNeeded):
        lic.require("convert")


def test_bad_keys_and_closed_shop(lic, monkeypatch):
    with pytest.raises(lic.UserFacingError, match="doesn't look like"):
        lic.activate("x y")
    monkeypatch.setattr(lic, "POLAR_ORG_ID", "")
    with pytest.raises(lic.UserFacingError, match="shop opens"):
        lic.activate("PH-ABCDEF-123456")


@pytest.mark.parametrize("code,detail,expect", [
    (404, "Not found", "isn't valid"),
    (403, "License key activation limit reached", "maximum number of computers"),
    (500, "", "couldn't check the key"),
])
def test_polar_errors_become_plain_sentences(lic, monkeypatch, code, detail, expect):
    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, code, "err", {}, io.BytesIO(f'{{"detail": "{detail}"}}'.encode()))

    monkeypatch.setattr(lic.urllib.request, "urlopen", fail)
    with pytest.raises(lic.UserFacingError, match=expect):
        lic.activate("PH-ABCDEF-123456")
    assert not lic.status()["licensed"]


def test_no_internet(lic, monkeypatch):
    def offline(req, timeout):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(lic.urllib.request, "urlopen", offline)
    with pytest.raises(lic.UserFacingError, match="Connect to the internet"):
        lic.activate("PH-ABCDEF-123456")


def test_server_answers_402_for_pro_actions(lic):
    import importlib

    from fastapi.testclient import TestClient

    from phoneharbor import server

    importlib.reload(server)
    app = server.create_app(demo=True, token="t")
    h = {"X-PH-Token": "t"}
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as c:
        r = c.post("/api/convert", json={"paths": []}, headers=h)
        assert r.status_code == 402 and r.json()["needs_pro"] and r.json()["feature"] == "convert"
        assert c.get("/api/licence", headers=h).json()["shop_open"] is True
        r = c.post("/api/devices/x/backup", headers=h)  # backups stay free: no 402
        assert r.status_code != 402


def test_activation_never_sends_the_computer_name(lic, monkeypatch):
    import platform
    import re

    sent = []
    monkeypatch.setattr(lic, "_polar", lambda action, body: sent.append(body) or {"id": "act_1"})
    monkeypatch.setattr(platform, "node", lambda: "Saidas-MacBook-Air")  # what a real Mac would say
    lic.activate("PH-ABCDEF-123456")
    label = sent[0]["label"]
    assert "Saida" not in label and re.fullmatch(r"(Mac|Windows PC) · [0-9A-F]{4}", label), label
    lic.deactivate()
    lic.activate("PH-ABCDEF-123456")
    assert sent[-1]["label"] == label  # the same computer keeps the same label, so the buyer can tell seats apart
