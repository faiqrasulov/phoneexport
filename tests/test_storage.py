"""Storage numbers as a real iPhone 11 Pro Max (iOS 18.7, 512 GB) reported them."""
from phoneharbor.backups import backup_size_gb
from phoneharbor.device import breakdown_from

GB = 1_000_000_000


def test_breakdown_adds_up_and_estimates_backup():
    storage = {"total_gb": 512.0, "free_gb": 22.9, "used_gb": 482.2}
    apps = [{"app_bytes": 84.7 * GB, "data_bytes": 49.1 * GB}]
    disk = {"PhotoUsage": 162.8 * GB, "MediaCacheUsage": 4096}  # a tiny media cache is not shown as music
    r = breakdown_from(storage, apps, disk, music_b=131 * GB)
    cats = {c["name"]: c["gb"] for c in r["categories"]}
    assert cats == {"Apps": 84.7, "App data": 49.1, "Photos": 162.8, "Music": 131.0, "System & other": 54.6}
    assert round(sum(cats.values()), 1) == 482.2  # never more than the phone stores
    # apps come back from the App Store and music from the computer, so a backup is much smaller than 482 GB
    assert r["backup_estimate_gb"] == 266.5


def test_backup_size_prefers_estimate():
    assert backup_size_gb({"used_gb": 482.2, "backup_estimate_gb": 266.5}) == 266.5
    assert backup_size_gb({"used_gb": 482.2, "backup_estimate_gb": None}) == 482.2
    assert backup_size_gb({}) is None
