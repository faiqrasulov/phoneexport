# PhoneExport: handoff

The current state of PhoneExport. First written on 25 Nov 2026 for the Windows port; updated on 26 Nov 2026
after the port was done on a Windows PC (see "Windows port: done 26 Nov 2026" below).

## What PhoneExport is

PhoneExport is an iPhone manager for the computer (Mac and Windows). It runs as a
local server (FastAPI on 127.0.0.1, a new access token on every launch) shown in a native window (pywebview).
It talks to the iPhone through pymobiledevice3.

Pages: Overview (check-up, storage, shortcuts, the phone's real wallpaper), Backups (to the Mac or an external
drive, data-only backups, delete to Trash), Photos (copy, HEIC→JPEG, a Recently Deleted tab), Apps, Messages,
WhatsApp, Contacts, Your data (calls, notes, voicemail, Voice Memos, calendar, reminders, Safari, places,
health, other chat apps, recovering deleted text, every file), Music & Books, Transfer (iPhone→iPhone), Converter.

## State

- Tests: 71 pass on Windows; on the Mac (26 Nov) 69 pass and 5 Windows-only media tests are skipped. They use sample
  backups, so no phone is needed. Mac check after the port: Apple's converter (HDR video), Trash, Finder wording,
  demo backups with 14 PDFs, and the Pro screens (with `BETA` forced off) all work.
- Demo mode needs no phone: `python -m phoneharbor --demo`.
- Tested on a real iPhone with iOS 18.7, which has encrypted backups:
  - Working: info, battery, storage, apps, photos, thumbnails, copying photos and music, books, app files,
    the converter, the wallpaper and Recently Deleted.
  - Not yet tested on a real phone: a complete backup, and reading Messages or WhatsApp from a real
    (encrypted) backup. That phone needs about 270 GB, so the test needs an external drive.
  - Transfer needs two phones and is untested.
- Packaged Mac app: `python tools/package_mac.py` builds `dist/PhoneExport.app` and `dist/PhoneExport.dmg`
  with PyInstaller. It is Apple silicon only and signed ad hoc, so another Mac blocks the first launch
  once; the fix is System Settings › Privacy & Security › Open Anyway.
- Nothing writes to a phone except Transfer (restore). Restore needs a spare test phone and the user's
  explicit go-ahead.

## Windows port: done 26 Nov 2026

Every Mac-only part now has a Windows version. They all live in **`phoneharbor/system.py`**; the Mac code
paths are unchanged (same commands as before, only moved there).

| Where | Mac | Windows (built) |
|---|---|---|
| iPhone connection | usbmuxd, built into macOS | Apple Devices (Microsoft Store) or iTunes. If neither is running, the Connect screen says "One free app first" with a **Get Apple Devices** button (the UX improvement of this change) |
| Window | pywebview with WebKit | pywebview with WebView2: opens and draws the page (checked) |
| Folders (`paths.py`) | `~/Library/Application Support`, `~/Library/Logs` | `%LOCALAPPDATA%\PhoneExport` (log file inside it) |
| Apple's own backups | Finder's `MobileSync/Backup` | `%USERPROFILE%\Apple\MobileSync\Backup` (Apple Devices) or `%APPDATA%\Apple Computer\MobileSync\Backup` (iTunes), whichever exists |
| Drives (`backups.py`) | `diskutil`, `/Volumes`, `du` | `psutil` + the volume label/file system from Windows; any drive letter other than the Windows drive counts as external |
| Delete backup | macOS Trash | Recycle Bin (`send2trash`). Open Messages/data views of that backup are closed first, because Windows can't move open files |
| Photos: HEIC→JPEG/PNG, thumbnails | `sips` | `pillow-heif`; turned upright, camera details (EXIF) kept |
| Sound: voicemail AMR → AAC | `afconvert` | PyAV (ffmpeg's libraries inside Python) |
| Video: HEVC → H.264 MP4 | `avconvert` (launchd job, `spawn.py`) | PyAV with libx264: turned upright, never enlarged, sound and date kept |
| PDF (`pdf.py`) | WebKit + Quartz slicing | Microsoft Edge headless, its own empty profile, `break-inside: avoid` so a message is never cut in two |
| Copies | APFS clones | plain copies |
| Show in Finder / Add to Mac Contacts | `open -R`, `open -a Contacts` | File Explorer `/select,`; `.vcf` opens in the PC's contacts app (usually Outlook) |
| Words on screen | Mac, Finder, Trash | PC, File Explorer, Recycle Bin, Apple Devices (`ON_MAC`, `PC`, `FILES`, `BIN`, `APPLE_APP` at the top of `app.js`) |
| Packaging | `tools/package_mac.py` | `tools/package_windows.py`: `dist\PhoneExport\PhoneExport.exe` (~180 MB folder) + `dist\PhoneExport-windows.zip` |

Why PyAV and not ffmpeg.exe: some company PCs block every program IT has not approved (AppLocker),
including a bundled ffmpeg.exe. Python's own libraries still load, so PyAV works there and in the
packaged app alike.

Checked on Windows 11 (no iPhone): 57 tests pass (51 old + 5 media tests + 1 delete test); demo mode
clicked through at 1220×800 (Overview, Photos, Backups, place picker, space warning, delete to Recycle Bin, Your data,
voicemail playback, Export everything with 14 PDFs, Contacts, Transfer, Converter); the real window opens.

Not checked yet:
- **A real iPhone on Windows.** This PC has no Apple Devices app. Next: install it, plug in the iPhone, trust,
  then Overview, Photos, Apps, a data-only backup.
- **The packaged .exe.** It builds, but this PC's AppLocker blocks unsigned programs, so it was never started.
  Try it on a home PC (SmartScreen: More info › Run anyway). Code signing would remove that warning.
- An installer (Inno Setup) was not made; the zip is the hand-out for now.
- iPhone HDR videos are converted without tone mapping, so they can look a little flat on Windows.
- The two transfer tests now act as if the disk had room (the sample phones store ~110 GB), so they also pass
  on a computer with less free space.

## Code review of 26 Nov 2026: fixed

A second, read-only review covered the port and then the whole project. Everything it confirmed is fixed:
- Windows wording in messages the app writes itself; raw DNG photos refused on Windows with a reason; PDF: no
  leftover copy when Edge is missing, no 3-minute wait when Edge quits empty; pywin32 required so a backup too big
  for the Recycle Bin is refused, never deleted for good.
- **A restore can't be stopped.** `run_restore` sets `job.cancellable = False`; the job card shows "Can't be stopped
  now" instead of Stop, and `/api/jobs/{id}/cancel` refuses it.
- **Backups in use are locked.** No delete while a transfer runs or while an export from that backup runs; no
  backup while a transfer runs; no transfer while either phone is being backed up.
- **Stop really stops** exports and conversions: jobs started with `threaded=True` get a stop flag, and the next
  `job.update()` raises `JobStopped` (a BaseException, so `except Exception` blocks don't swallow it) in the worker
  thread. The card says "Stopping…" until the work has really stopped.
- **Names:** `safe_name` shortens the title and keeps a trailing ` [id]` and extension, and avoids CON/NUL/…;
  the recovered-text file and the "(2)" copy now use it too.
- **Folders with `#`, `?` or `%`** open: every read-only SQLite open goes through `system.ro_uri()` (`as_uri()`).
- Tests: `tests/test_review_fixes.py` (62 tests pass on Windows). `httpx2` is a dev requirement for the API test.

Still only suggested: check copied photo sizes (a short read counts as copied), quote table names in `expert.py`
as line 67 already does, tests for the token/host check and an encrypted sample backup.

## Second code review of 26 Nov 2026: fixed

All confirmed findings are fixed and covered by `tests/test_review2_fixes.py` (78 tests pass on the Mac):
- **Restore** refuses an encrypted backup with no or a wrong password *before* anything reaches a phone
  (`backups.check_backup_password`); pymobiledevice3 used to log and return, and the app said "Done".
- **Windows:** `system.to_local()` for dates before 1970 (contacts, calls, voicemail no longer fail);
  `.vcf`/`.ics` written as bytes (no doubled `\r`).
- **Server:** the page `/` needs the token (the window opens `/?t=…`; the log no longer shows it); junk tokens → 403;
  a second "Back up now" during the space check can't start a second backup; a backup can't be closed while it is
  being exported; phone IDs compared without regard to case before deleting a backup.
- **Copies:** `device._read_exact` fails a short read (no cut-off file counted as done); Stop or a failure removes the
  partial photo/song/app file; one missing song no longer stops the batch (the job card names it).
- **Stop** now ends a Mac video conversion (`spawn.run_as_job(tick=…)`) and the chat part of Export everything.
- **Exports:** links URL-encoded (`messages._link`, names with `#`/`%`); recordings from the same minute kept apart.
- **Reading backups:** a database's `-wal` journal in the backup is folded into the copy (newest messages).
- **Other:** SQLite names quoted with `expert._q`; WhatsApp transfer copies in a thread; opening another backup closes
  the previous one; the Pro key label is "Mac · XXXX"/"Windows PC · XXXX", never the computer's name; backup sizes
  in GB/MB/KB (never "0 GB").

## PhoneExport Pro (built 26 Nov 2026, switched off during the beta)

- `phoneharbor/licence.py`: `BETA = True` keeps everything free. At launch set `BETA = False` and fill in
  `POLAR_ORG_ID` and `BUY_URL` (Polar shop). Price `$24` once; beta testers `$15` (a Polar discount code).
- Free: check-up, backups, photos, apps, and looking through chats and data on screen. Pro: saving/exporting
  chats and data, contacts hand-off, files from backups and apps, recovered text, other chat apps, transfer,
  converter, music and books. The 11 Pro routes in `server.py` call `licence.require(...)`; the server answers
  402 `needs_pro`, and the window shows a "PhoneExport Pro" screen with Get Pro / I have a key.
- Keys: Polar licence keys. The app calls Polar only when a key is typed (`/v1/customer-portal/license-keys/activate`,
  no token, no server of ours) or removed (`/deactivate`); after that Pro works offline. Set an activation limit
  (e.g. 3 computers) on the Polar product. GPL: anyone can remove the lock from the source; buyers pay for the
  ready-made app, updates and support.
- Why Polar: merchant of record (VAT and sales tax handled), lists Azerbaijan as a payout country (Stripe Connect
  Express), built-in licence keys, 5% + 50¢ per sale. Lemon Squeezy is closing (no new sign-ups, payments stop
  31 March 2027). Paddle also works from Azerbaijan but has no built-in keys.
- Tests: `tests/test_licence.py` (Polar's answers simulated).

## iPhone over Wi-Fi (fixed 26 Nov 2026)

With no cable, pymobiledevice3's reconnect raised `asyncio.CancelledError` on a dropped link. It escaped every
`except Exception`, so the window only said "No response returned". `device.dropped()` now tells such a drop from
a real stop; `info()` and file reads get one fresh try, then a plain "plug in the cable" message; the server's
guard turns any answerless request into that message too. The sidebar shows a **Wi-Fi** tag and the Overview a
note when the phone has no cable. Tests: `tests/test_connection_drop.py`.

## Connect over Wi-Fi switch (26 Nov 2026, version 0.2.2)

The Overview has a **Connect over Wi-Fi** switch: the phone's own `EnableWifiConnections` setting (Finder's "Show
this iPhone when on Wi-Fi"), read and set with pymobiledevice3's `get/set_enable_wifi_connections`
(`DeviceManager.wifi_setting` / `set_wifi_setting`, `GET/POST /api/devices/{udid}/wifi`). Turning it off while the
phone is on Wi-Fi asks first (it disconnects); it can't be changed during a backup or transfer. Only iPhones and
iPads that trusted this computer by cable once can appear over Wi-Fi. Tests: `tests/test_wifi_setting.py`.

## UX pass and two bug checks (26 Nov 2026, version 0.3.0)

One design review, built, then two bug checks
(new UI logic; regressions), all findings verified and fixed. Highlights:
- **One backup for Messages, WhatsApp, Contacts and Your data** (`state.source` in app.js: `pickSource`,
  `openSourceFor`, `sourceFailed`, `useSource`, `openStillWanted`): chosen once (newest of the connected phone), each
  page opens it by itself, password asked once and kept only in the window's memory, a bar with Change backup /
  Make a newer backup, Try again after a failed open; late opens for an earlier backup are discarded.
- Sidebar grouped (On the phone / From a backup / Tools), fits at 800 px, scrolls at 620; Devices list; Help (version,
  log file). Overview: Back up now + last backup, check-up higher. Wi-Fi blip → "Reconnecting…" keeping photos and
  selection (expires after a minute). Backups: Look inside / Show / Delete + restore note. Apps, Music & Books (save
  folder from `/api/about`), Your data (search on text only; tools apart), Transfer (numbered steps), job cards
  (Close; finished ones leave after 15 s except backups, transfers and ones with failures; Stop on a backup asks).
- Keyboard: focus ring, Enter/Space on sidebar and photo tiles (aria-pressed), dialogs trap Tab, never start on a
  destructive button, return focus.
- Backend: `BackupReader.extract(..., journal=False)` for raw saves and recovery; Music/Books copy stops on a dropped
  connection; copies keep the phone's date and follow symlinks; WhatsApp transfer copy finishes before cleanup on Stop.
- Tests: 81 pass on the Mac (5 Windows-only skipped).

## Move another app's data (26 Nov 2026, version 0.4.0)

Transfer › **Another app** moves one app's data (Viber, WeChat, LINE, Kik, Tango, most other apps) from one iPhone to
another, the same way as the WhatsApp move: back up both, put the app's areas from the sending backup into a copy of
the receiving backup, restore that copy. Which areas belong to the app comes from the apps' entitlements
(`DeviceManager.app_groups`: `com.apple.security.application-groups`, `None` when a phone doesn't say) on **both**
phones (`transfer.merge_groups`, `transfer.app_plan`): `AppDomain-<id>`, its own groups, and its extensions
(`AppDomainPlugin-<id>.*`, but not those of a longer installed id such as `co.vpn.free` next to `co.vpn`). A group
that any other app uses on either phone is left alone (Messenger/Instagram's Facebook folders). Refused, before anything
changes: Telegram (not needed), Signal (excluded from backups), WhatsApp (own option), unreadable entitlements, an older
copy of the app on the receiving phone, no real files in the sending backup (folders alone don't count), and a group
named after the app that no app claims (`transfer.check_source`, run right after the first backup). The receiving
phone's own app registration is kept. UI: app picker with chat apps first, data size, notes; a check only counts for
exactly what was checked (`xferKey`), and Start sends the checked devices and app. Bug check: 10 findings,
all fixed. Read-only check on the test phone: 455 apps, all with entitlements, one id-prefix pair. **Not yet run on two
real phones.** Tests: `tests/test_transfer.py` (92 pass on the Mac, 5 Windows-only skipped).

## Design pass (26 Nov 2026, version 0.5.0)

From a design review against other iPhone managers (all findings fixed, then a bug check):
- **Overview**: Back up / Move to another iPhone / Export everything in the phone card; the shortcuts right under it;
  one status card each for battery, storage, backup (ring + verdict + one action), so no number is shown twice.
- **Messages / WhatsApp**: the newest chat opens by itself (`M.autoOpened`, reset whenever another backup opens);
  export is one button in the page head + a dialog (`showChatExport`, `M.exportIds`); chat header with "Export this
  chat…"; photos shown in the conversation via `GET /api/messages/{sid}/image` (`ChatSession.image_preview`: own
  domain only, Messages only under `Library/SMS/`, pictures only; the full-size original is deleted once the small
  copy exists; per-picture locks; its own 2-thread pool so chats keep opening).
- **Folder names**: `friendlyPath` ("Pictures › PhoneExport"), full path on hover; needs `home` from `/api/about`.
- **Your data**: categories down the left (`.data-cats`, a row of buttons under 1000 px), tools apart, "Export
  everything…" dialog, "Save to" line kept for single exports.
- **Photos**: newest first with month headings; dates come from the Photos library (`device.library_facts`, also
  used for Recently Deleted; `GET /api/devices/{udid}/photos/dates`; demo photos carry dates).
- **Apps**: "Move…" per app opens Transfer with that app chosen. **Search** across the app (⌘K / Ctrl+K): pages,
  Your data categories, apps, conversations and contacts that are already loaded.
- One switch style for small choices (`.seg`), selected items in `--brand-deep` (5.4:1), nothing under 12 px,
  sizes never wrap, the sidebar fits 800 px (device picker and "All n" on one row).
- Bug check: no serious bug; 11 smaller findings all fixed. Tests: `tests/test_design_pass.py`.

## Windows check of 0.5.0 (27 Nov 2026)

On the Windows PC: 101 tests pass; demo mode looked at 1220×800 (Overview, WhatsApp with a photo in the chat,
Photos by month, Your data, Transfer tiles, Ctrl+K search) and the real window opens with `/?t=…`. Fixed: the sidebar
was 9 px too tall with Segoe UI (scroll bar, Converter cut off) → `html[data-os="windows"] nav{gap:1px}` (app.js sets
`data-os`), Mac unchanged; the two new Viber transfer tests now use `_roomy_disk`; the node test reads UTF-8.
`dist\PhoneExport-windows.zip` rebuilt as 0.5.0 and uploaded to the v0.5.0 release.

## Renamed to PhoneExport (version 0.6.0, 30 Nov 2026)

The old name's .com was resold for $2,997, so the app is now **PhoneExport** (phoneexport.com was unregistered).
- Every name on screen, in the packages (`PhoneExport.app`, `PhoneExport.dmg`, `PhoneExport-windows.zip`), the window,
  the export folders (`Pictures/PhoneExport`, `Documents/PhoneExport Messages`…) and the logs uses the new name.
- **Old data is taken over, never lost** (`paths.take_over_old_folder`): on first launch `Application Support/PhoneHarbor`
  (Windows: `%LOCALAPPDATA%\PhoneHarbor`) is renamed to `…/PhoneExport`; if that fails, the old folder stays in use.
  On drives, an existing `PhoneHarbor Backups` folder is reused (`backups.drive_folder`) so backups stay incremental.
- Kept on purpose: the Python package `phoneharbor`, the Mac bundle id `local.phoneharbor.app` (keeps permissions such as
  Full Disk Access), the `PHONEHARBOR_*` environment variables, the sample-backup marker `PhoneHarbor Sample.json`
  (old sample backups must stay read-only), and the hidden work folders.
- New icon (drawn in `tools/build_app.py`): the phone with an arrow carrying things out of it.
- `bin/phoneexport` is the command-line tool (`bin/phoneharbor` still works). Tests never touch the real app folders
  (`tests/conftest.py`).
- **Windows PC:** run `git fetch && git reset --hard origin/main` (history was cleaned on 29 Nov), then
  `tools\package_windows.py` and upload `dist\PhoneExport-windows.zip` to the latest release. Until then the website's
  Windows button points at the 0.5.0 build, which still opens as PhoneHarbor.

## Releases

- v0.1.0 (25 Nov) to v0.5.0 (26 Nov) on the GitHub releases page. **v0.5.0** (Latest) has both
  `PhoneExport.dmg` (Mac, Apple silicon) and `PhoneExport-windows.zip`. Keep those two file names: the website's
  buttons link to `releases/latest/download/<name>`.
- Website: the `gh-pages` branch (plain HTML), live at https://faiqrasulov.github.io/phoneexport/ (phoneexport.com once
  the domain is bought and connected). Change its
  version number and file sizes when a new version is released.
- Open source since 29 Nov 2026 under GPL-3.0-or-later (pymobiledevice3 is GPL-3.0).

## Next items on the plan (see ROADMAP.md)

- A real iPhone on Windows (see above).
- Selective transfer: only photos or only music to another iPhone. This needs Apple's media sync protocol and two phones.
- A real end-to-end test of the full backup and of reading Messages/WhatsApp, on an external drive.

## How work is done here

- Plain language in the app and in reports.
- Ship one bold UX improvement with every change.
- **Open and look at every changed screen at the real window size before saying it's done.**
- Never write to a phone without explicit confirmation and a spare device.
- Never handle anyone's passwords; people type them into the app or into OS dialogs.
- pymobiledevice3 is GPL-3.0, so PhoneExport is GPL-3.0-or-later too (see LICENSE).
