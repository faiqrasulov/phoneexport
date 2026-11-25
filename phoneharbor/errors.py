"""Turn library exceptions into sentences a person can act on."""
from __future__ import annotations


class UserFacingError(Exception):
    """An error whose message is already written for the user."""


class PasswordNeeded(UserFacingError):
    pass


def friendly_error(exc: BaseException) -> str:
    if isinstance(exc, UserFacingError):
        return str(exc)
    name = type(exc).__name__
    mapping = {
        "NoDeviceConnectedError": "No iPhone found. Connect it with a cable and unlock it.",
        "DeviceNotFoundError": "The iPhone was disconnected. Plug it back in and unlock it.",
        "ConnectionFailedToUsbmuxdError": (
            "macOS's iPhone connection service is not responding. Unplug the iPhone, plug it back in, "
            "and try again. If it keeps happening, restart the Mac."
        ),
        "PasswordRequiredError": "Unlock your iPhone with its passcode, then try again.",
        "PairingDialogResponsePendingError": "On your iPhone, tap Trust and enter your passcode.",
        "UserDeniedPairingError": (
            "The iPhone answered Don't Trust. Unplug it, plug it back in, and tap Trust this time."
        ),
        "NotPairedError": "This Mac is not trusted by the iPhone yet. Click Trust this Mac to start.",
        "InvalidHostIDError": "The iPhone no longer trusts this Mac. Click Trust this Mac to pair again.",
        "IncorrectPassphraseError": "That backup password is not correct.",
        "ConnectionTerminatedError": "The connection to the iPhone dropped. Check the cable and try again.",
        "ConnectionAbortedError": "The connection to the iPhone dropped. Check the cable and try again.",
        "BrokenPipeError": "The connection to the iPhone dropped. Check the cable and try again.",
        "TimeoutError": "The iPhone took too long to answer. Unlock it and try again.",
        "PermissionError": "macOS blocked access to that folder. Choose another folder or grant access in System Settings.",
    }
    if name in mapping:
        return mapping[name]
    text = str(exc).strip()
    if "MBErrorDomain/208" in text or "Device locked" in text:
        # Seen on a real iPhone (iOS 18.7): the backup asks for the passcode ON the iPhone and gives up after ~30 s.
        return ("The iPhone asked for its passcode and it wasn't entered in time (about 30 seconds). Unlock the iPhone, "
                "start again, and type the passcode on the iPhone as soon as it asks. Nothing on the iPhone was changed.")
    if "MBErrorDomain/105" in text:
        return "The iPhone says there isn't enough free space here for the backup. Choose an external drive on the Backups page."
    return text or name
