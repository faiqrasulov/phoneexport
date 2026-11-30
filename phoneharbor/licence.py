"""PhoneExport Pro: which features need it and the key that unlocks them.

Keys are sold and issued by Polar (polar.sh), the shop that handles payment, VAT and sales tax. The app talks to
Polar only when someone types a key (to activate it on this computer) or removes it; nothing else is ever sent.
After that the key works offline.

Free: check-up, backups, photos, apps, and looking through chats and data on screen.
Pro: saving and exporting (chats, contacts, data, PDFs), phone-to-phone transfer, the converter, music and books,
files from apps.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from . import settings, system
from .errors import UserFacingError

log = logging.getLogger(__name__)

BETA = True  # while True, everything is free (the beta). Set to False at launch.
PRICE = "$24"
BETA_PRICE = "$15"  # what beta testers pay (a Polar discount code)
POLAR_ORG_ID = ""  # Polar organization id, filled in when the shop is set up
BUY_URL = ""  # Polar checkout link for PhoneExport Pro
POLAR_API = "https://api.polar.sh/v1/customer-portal/license-keys"

FEATURES = {
    "export-chats": "Saving chats",
    "export-data": "Saving your data",
    "contacts": "Adding contacts to another app",
    "file-save": "Saving files from a backup",
    "recover-save": "Saving recovered text",
    "chatapps": "Saving other chat apps",
    "transfer": "Phone-to-phone transfer",
    "convert": "The converter",
    "media": "Copying music and books",
    "app-files": "Copying files from apps",
}


class ProNeeded(UserFacingError):
    """The window answers this with the "Get Pro" screen instead of an error box."""

    def __init__(self, feature: str) -> None:
        self.feature = feature
        super().__init__(f"{FEATURES.get(feature, 'This')} is part of PhoneExport Pro ({PRICE} once).")


def _saved() -> dict[str, Any]:
    return settings.load().get("licence") or {}


def is_pro() -> bool:
    return BETA or bool(_saved().get("key"))


def require(feature: str) -> None:
    if not is_pro():
        raise ProNeeded(feature)


def status() -> dict[str, Any]:
    lic = _saved()
    key = lic.get("key") or ""
    return {
        "pro": is_pro(), "beta": BETA, "licensed": bool(key), "price": PRICE, "beta_price": BETA_PRICE,
        "buy_url": BUY_URL, "shop_open": bool(POLAR_ORG_ID and BUY_URL),
        "key_hint": f"…{key[-6:]}" if key else "", "since": lic.get("since"),
    }


def _polar(action: str, body: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(f"{POLAR_API}/{action}", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "PhoneExport"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read() or b"{}").get("detail") or "")
        except (ValueError, AttributeError):
            pass
        log.info("Polar %s answered %s: %s", action, exc.code, detail[:200])
        if exc.code == 404:
            raise UserFacingError("That key isn't valid. Check it against the email from the shop and try again.") from exc
        if exc.code in (403, 422) and "limit" in detail.lower():
            raise UserFacingError("This key is already in use on its maximum number of computers. Remove it from one "
                                  "of them first (Pro › Remove key on this computer), then try again.") from exc
        if exc.code in (403, 422):
            raise UserFacingError("The shop didn't accept this key. If you just bought it, wait a minute and try again.") from exc
        raise UserFacingError(f"The shop couldn't check the key right now (error {exc.code}). Try again later.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UserFacingError("Couldn't reach the shop to check the key. Connect to the internet and try again; "
                              "after that, Pro works offline.") from exc


def activation_label() -> str:
    """How this computer is named in the buyer's shop account: "Mac · 7F3A" or "Windows PC · 7F3A".
    Never the computer's own name (it often contains the owner's name); the 4 characters are a random id made
    once per installation, so the buyer can still tell two Macs apart when freeing a seat."""
    import secrets

    data = settings.load()
    install_id = data.get("install_id")
    if not (isinstance(install_id, str) and re.fullmatch(r"[0-9A-F]{4}", install_id)):
        install_id = secrets.token_hex(2).upper()
        data["install_id"] = install_id
        settings.save(data)
    return f"{'Windows PC' if system.IS_WINDOWS else 'Mac'} · {install_id}"


def activate(key: str) -> dict[str, Any]:
    """Check the key with Polar once and remember it on this computer."""
    key = (key or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,100}", key):
        raise UserFacingError("That doesn't look like a PhoneExport key. Copy it from the email the shop sent you.")
    if not POLAR_ORG_ID:
        raise UserFacingError("Pro keys can't be activated yet: the shop opens when the beta ends.")
    answer = _polar("activate", {"key": key, "organization_id": POLAR_ORG_ID, "label": activation_label()})
    data = settings.load()
    data["licence"] = {"key": key, "activation_id": answer.get("id"), "since": datetime.now(timezone.utc).isoformat()}
    settings.save(data)
    return status()


def deactivate() -> dict[str, Any]:
    """Free this computer's seat on the key (so it can move to another computer), then forget the key here."""
    lic = _saved()
    if lic.get("key") and lic.get("activation_id") and POLAR_ORG_ID:
        try:
            _polar("deactivate", {"key": lic["key"], "organization_id": POLAR_ORG_ID, "activation_id": lic["activation_id"]})
        except UserFacingError as exc:
            log.info("deactivate: %s", exc)  # forget it locally anyway; the seat can be freed in the shop's portal
    data = settings.load()
    data.pop("licence", None)
    settings.save(data)
    return status()
