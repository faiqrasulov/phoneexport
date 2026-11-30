"""PhoneExport was called PhoneHarbor until 0.6.0: old folders are taken over, never lost."""
from pathlib import Path


def test_old_app_folder_is_taken_over(tmp_path):
    from phoneharbor.paths import take_over_old_folder

    old, new = tmp_path / "PhoneHarbor", tmp_path / "PhoneExport"
    (old / "Backups" / "abc").mkdir(parents=True)
    (old / "settings.json").write_text("{}")
    assert take_over_old_folder(new, old) == new
    assert (new / "Backups" / "abc").is_dir() and (new / "settings.json").exists() and not old.exists()


def test_new_folder_wins_and_nothing_is_merged(tmp_path):
    from phoneharbor.paths import take_over_old_folder

    old, new = tmp_path / "PhoneHarbor", tmp_path / "PhoneExport"
    old.mkdir(); new.mkdir()
    assert take_over_old_folder(new, old) == new and old.exists()   # both exist: the old one is left alone
    assert take_over_old_folder(tmp_path / "A", tmp_path / "none") == tmp_path / "A"  # fresh install


def test_old_folder_stays_in_use_if_it_cannot_be_renamed(tmp_path, monkeypatch):
    from phoneharbor.paths import take_over_old_folder

    old, new = tmp_path / "PhoneHarbor", tmp_path / "PhoneExport"
    old.mkdir()

    def refuse(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "rename", refuse)
    assert take_over_old_folder(new, old) == old


def test_backups_on_a_drive_keep_their_old_folder(tmp_path):
    from phoneharbor import backups

    drive = tmp_path / "SSD"
    drive.mkdir()
    assert backups.drive_folder(drive) == drive / "PhoneExport Backups"   # new drive: new name
    (drive / "PhoneHarbor Backups").mkdir()
    assert backups.drive_folder(drive) == drive / "PhoneHarbor Backups"   # made before 0.6.0: reused
