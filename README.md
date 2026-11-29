# PhoneHarbor website

Landing page and downloads for PhoneHarbor, an iPhone manager for Mac and Windows: backups in Apple's format,
photos with their real dates, Messages and WhatsApp export, contacts and other data, phone-to-phone transfer.

- Site: https://faiqrasulov.github.io/phoneharbor/
- Downloads: `releases/latest/download/PhoneHarbor.dmg` (Mac, Apple silicon) and `PhoneHarbor-windows.zip`

Plain HTML, CSS and a little JavaScript; no build step, no analytics.

## Updating

- Screenshots: start the demo with stand-in folders (`.claude/launch.json` → `phoneharbor-shots`, port 8892), then
  `/opt/anaconda3/bin/python3 -I tools/capture.py` and `tools/images.py` (WebP shots, icons, `assets/og.png`).
- Checks: serve the folder (`phoneharbor-site`, port 8767), then `tools/check.py` (Mac, Windows and phone views,
  task picker, download → install steps).
- New version: change `0.5.0`, the sizes and the JSON-LD `softwareVersion` in `index.html`.

PhoneHarbor is not made by or affiliated with Apple Inc.
