# PhoneExport

**Website and downloads: https://faiqrasulov.github.io/phoneexport/** (Mac with Apple silicon, Windows 10/11).

PhoneExport was called **PhoneHarbor** until version 0.6.0. On its first launch it takes over the old app folder
(backups, settings, Pro key), and backups on external drives stay in their "PhoneHarbor Backups" folder. The Python
package is still called `phoneharbor`.

A private iPhone manager for macOS and Windows: back up, copy photos, see apps, and export Messages and
WhatsApp chats. Everything stays on this computer; nothing is sent anywhere.

Mac: open **/Applications/PhoneExport.app**, plug in the iPhone, unlock it, tap **Trust**.
Windows: install Apple's free **Apple Devices** app (Microsoft Store) or iTunes once, then open
**PhoneExport.exe**, plug in the iPhone, unlock it, tap **Trust**. Without Apple Devices, PhoneExport's first
screen says so and opens the Store page.

## What it does now

- **Overview**: a phone check-up (battery health, free storage, last backup) with the one action that fixes each.
- **Backups**: full backups in Apple's own format (Finder can restore them), saved in
  `~/Library/Application Support/PhoneExport/Backups`. Lists Finder's backups too (needs Full Disk Access).
- **Photos**: copy photos and videos to the Mac with their original dates; optional HEIC→JPEG; Live Photo motion kept.
- **Apps**: every installed app with app and data sizes, biggest first.
- **Messages** and **WhatsApp / WhatsApp Business**: read chats from a backup, export them as web pages (with
  photos) and CSV. Encrypted backups ask for the backup password, which is used once and never saved.
- **Your data**: contacts (.vcf), call history, notes, voicemail and Voice Memos (play them in the app), calendar (.ics),
  Safari history and bookmarks; Expert mode to browse every file in a backup; **Export everything** makes one
  "iPhone archive" folder with a home page.
- **More from backups**: Reminders, PDF copies of chats and data, a file viewer (settings files, databases,
  images), recovery of deleted text, and a finder for 14 other chat apps whose raw data can be saved.
- **App files**: copy files out of iPhone apps that share files with computers.
- **Transfer**: move WhatsApp (or WhatsApp Business), or everything, from one iPhone/iPad to another with both connected.
  Checks both devices first, makes a safety backup of the receiving one, and asks you to type its name.
- **Converter**: HEIC photos → JPEG/PNG, HEVC videos → H.264 MP4. Originals are never changed.
- **Other chat apps** (read automatically), **Places** from photos (KML/GPX), **Health/Apple Watch** (encrypted backups),
  **storage by category**, **Music & Books** from the phone.
- **External drives**: back up to an SSD or hard drive when the Mac is short on space. PhoneExport checks the space
  first, warns about FAT32/NTFS drives, and keeps listing backups on drives that are unplugged.

See [ROADMAP.md](ROADMAP.md) for what is done, what comes next, and what PhoneExport will never do.

## Run from the project

```bash
python3.13 -m venv .venv && .venv/bin/pip install -r requirements.txt   # first time
.venv/bin/python -m phoneharbor            # app window
.venv/bin/python -m phoneharbor --demo     # sample iPhone + sample backup, no phone needed
.venv/bin/python -m pytest -q tests        # tests (sample backups, no phone needed)
.venv/bin/python tools/package_mac.py      # standalone dist/PhoneExport.app + dist/PhoneExport.dmg
.venv/bin/python tools/build_app.py        # (development) a launcher app that runs this folder's code
```

The packaged app is signed ad hoc, not with an Apple Developer ID. On another Mac the first launch is
blocked once: open System Settings › Privacy & Security and click **Open Anyway**.

### Windows

```powershell
py -3.13 -m venv .venv; .venv\Scripts\pip install -r requirements.txt   # first time
.venv\Scripts\python -m phoneharbor            # app window (WebView2)
.venv\Scripts\python -m phoneharbor --demo     # sample iPhone + sample backup, no phone needed
.venv\Scripts\python -m pytest -q tests        # tests
.venv\Scripts\python tools\package_windows.py  # standalone dist\PhoneExport\PhoneExport.exe + dist\PhoneExport-windows.zip
```

The .exe is not code-signed: Windows SmartScreen asks once (**More info › Run anyway**). Company PCs that only
allow approved programs block it; run it from the project with Python there. PDFs are made with Microsoft Edge,
which is part of Windows.

## Command line

```bash
bin/phoneexport devices
bin/phoneexport backup
bin/phoneexport export --chats --pdf
bin/phoneexport recover --source whatsapp
```

Run `bin/phoneexport --help` for every command (`bin/phoneharbor` still works). Encrypted backups read the password from
`PHONEHARBOR_BACKUP_PASSWORD` or ask for it (never saved).

## How it works

- `phoneharbor/system.py`: everything that differs between macOS and Windows (folders, drives, Trash/Recycle Bin,
  Finder/File Explorer, photo, sound and video conversion).
- `phoneharbor/device.py`: talks to the iPhone through Apple's `usbmuxd` (built into macOS; Apple Devices or iTunes on Windows) using
  [pymobiledevice3](https://github.com/doronz88/pymobiledevice3): pairing, device facts, battery
  (`diagnostics_relay`), apps (`installation_proxy`, `springboardservices`), photos (AFC).
- `phoneharbor/backups.py`: `mobilebackup2` backups, backup places (this Mac or external drives), space check, the backup list.
- `phoneharbor/backupdata.py`: contacts, calls, notes, voicemail, memos, calendar, Safari readers; Expert mode; Export everything.
- `phoneharbor/settings.py`: remembered settings (backup place).
- `phoneharbor/expert.py`: file viewer, deleted-text recovery, other chat apps.
- `phoneharbor/pdf.py`: HTML → A4 PDF through macOS WebKit (separate process), or Microsoft Edge on Windows.
- `phoneharbor/cli.py`: the command-line tool.
- `phoneharbor/transfer.py`: phone-to-phone transfer (checks, WhatsApp merge, restore).
- `phoneharbor/converter.py`: photo and video converter.
- `phoneharbor/messages.py`: reads Apple's backup format (`Manifest.db`), decrypts encrypted backups
  (`iphone_backup_decrypt`), and the Messages and WhatsApp readers/exporters.
- `phoneharbor/server.py`: local API on `127.0.0.1` only; every call needs a secret that changes each launch,
  and other host names are refused.
- `phoneharbor/static/`: the interface (plain HTML/CSS/JS) shown in a native window (pywebview: WebKit on a Mac,
  WebView2 on Windows); `icons.js` is PhoneExport's own icon set.
- Logs: `~/Library/Logs/PhoneExport.log` (Mac), `%LOCALAPPDATA%\PhoneExport\PhoneExport.log` (Windows).

## Licence

PhoneExport is free software under the **GNU General Public License, version 3 or later** (see [LICENSE](LICENSE)).
It talks to the iPhone through [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) (GPL-3.0) and uses
the other open-source libraries in `requirements.txt` (versions pinned there). PhoneExport Pro keys pay for the
work on it; the code that checks them is part of this repository.

PhoneExport is not made by or affiliated with Apple Inc. iPhone, iPad, Mac and Finder are trademarks of Apple Inc.
