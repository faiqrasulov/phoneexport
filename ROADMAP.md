# PhoneHarbor roadmap

What PhoneHarbor does today, what comes next, and what it will never do.

PhoneHarbor talks to the iPhone through Apple's own connection service (`usbmuxd`, the one Finder and Apple
Devices use), by way of the open-source **pymobiledevice3** library (GPL-3.0).

Risk levels: **Read** = only reads the phone or a backup. **Write** = changes the phone; needs a clear
confirmation screen and testing on a spare iPhone first.

## Done

| Feature | Notes |
|---|---|
| Device overview and phone check-up (battery health and cycles, storage, last backup) | |
| Backups in Apple's format, incremental; lists Finder's / Apple Devices' backups too | |
| Back up to an external SSD or hard drive, with a space check and FAT32/NTFS warnings | |
| Photos and videos to the computer (original dates, HEIC→JPEG option, Live Photos, Recently Deleted) | |
| Apps with app and data sizes | |
| Messages (SMS/iMessage), WhatsApp and WhatsApp Business: read, export as web pages, PDF, CSV | |
| Encrypted backups (password asked, never stored) | |
| Your data: contacts (.vcf/CSV), calls, notes, voicemail, Voice Memos, calendar (.ics), reminders, Safari | |
| Places from photos (CSV, KML, GPX), Health and Apple Watch data (encrypted backups) | |
| Recover deleted text from Messages, WhatsApp, Notes and call history databases | results are partial by nature |
| Other chat apps: detect 14 apps in a backup and read the ones whose format is known | |
| Expert mode: browse and save every file in a backup; viewer for plists, databases, text, images | read-only |
| Export everything: one browsable "iPhone archive" folder with a home page | |
| Music and Books from the phone; files from apps that share files with computers | |
| Converter: HEIC → JPEG/PNG, HEVC → H.264 MP4 | |
| Transfer: WhatsApp, another app's data, or everything, from one iPhone/iPad to another | Write; safety backup first; not yet run on two real phones |
| Connect over Wi-Fi, several devices, search (⌘K / Ctrl+K) | |
| Windows version | |
| Command-line tool `bin/phoneharbor` (from the source folder) | |

## Next: device tools (mostly Read)

| Feature | Notes |
|---|---|
| Check a backup against public spyware indicators | e.g. Amnesty's MVT indicators |
| Live console log, crash reports | `syslog_relay`, `crashreportcopymobile` |
| Restart / shut down | `diagnostics_relay` |
| Backup encryption on/off, change password | Write (backup setting) |
| Scheduled automatic backups, backup snapshots | |
| Screenshots | needs Developer Mode on iOS 17+ |

## Later: writing to the phone (Write; spare test iPhone required)

| Feature | Notes |
|---|---|
| Restore a backup from inside PhoneHarbor | Finder / Apple Devices can already restore PhoneHarbor's backups |
| Photos, music and books to the iPhone | Apple's media sync protocol; hardest item |
| Install your own .ipa | `installation_proxy` |
| Configuration profiles: list, install, remove | `mobile_config` |

## Not planned

| Feature | Why |
|---|---|
| iCloud backup download, App Store downloads | would mean handling Apple ID passwords inside PhoneHarbor |
| Android, WhatsApp iPhone → Android | a separate product; high risk of losing chats |

## Never

PhoneHarbor works with phones you own and can unlock. It will not remove Activation Lock or an Apple ID,
remove a screen passcode, bypass Screen Time, or carrier-unlock a phone.
