# Setting up a Windows machine

How Fakturama 2.2.1 and the bot were set up on the development PC (2026-12-08), so another machine can be set up the same way. Paths below use `<work>` for the folder that holds this repo.

Folder layout used (only this repo is in git; `setup/` is git-ignored):
```
<work>\fakturama-image-to-cash\   this repo
<work>\setup\                      installer zip (not in git)
<work>\setup\fakturama\app\        Fakturama install
<work>\setup\fakturama-data\       Fakturama data folder (its database, templates, logs)
```

## 1. Download Fakturama 2.2.1
- From the official download page, https://www.fakturama.info/download/, get the Windows x64 package with a bundled Java runtime: `Fakturama-2.2.1-windows-x64_with_jre.zip` (about 198 MB).
- Check it before unzipping:
  ```powershell
  (Get-FileHash <work>\setup\Fakturama-2.2.1-windows-x64_with_jre.zip -Algorithm SHA256).Hash
  ```
  Expected: `4E995E459A56BCEE8EDEC947452755134BD18FC105144176AFEEBE7FD9F0F418`

## 2. Install silently
The zip holds one installer, `Fakturama-2.2.1-windows-x64_with_jre.exe`, built with install4j. Its unattended mode installs without dialogs:
```powershell
Expand-Archive <work>\setup\Fakturama-2.2.1-windows-x64_with_jre.zip <work>\setup\fakturama
& "<work>\setup\fakturama\Fakturama-2.2.1-windows-x64_with_jre.exe" -q -dir "<work>\setup\fakturama\app"
```
Result: `<work>\setup\fakturama\app\Fakturama.exe` (Java 21 runtime in `app\jre`).

Side effect: the installer adds a Start Menu shortcut on C: at `C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Fakturama.exe (win64).lnk`. It is safe to delete. To remove Fakturama completely, run `app\uninstall.exe`.

## 3. First start: data folder
On first start Fakturama shows a **Fakturama Initialization** dialog asking for a working directory.
- Set **Working Directory** to `<work>\setup\fakturama-data`.
- Leave **use default database settings** ticked (embedded database).
- Press **OK**.

This can be done by hand, or by script (UIA, see `tools/probe/`):
```powershell
Start-Process "<work>\setup\fakturama\app\Fakturama.exe"
python tools\probe\drive.py init "<work>\setup\fakturama-data"
```
The main window title then reads `Fakturama - <work>\setup\fakturama-data`. The database starts empty (no contacts, products or payment methods, and one VAT, "Tax-free"), which is what the bot's creation branches expect.

### Currency: EUR
A fresh data folder takes its currency from the Windows locale: on an English (UK) Windows it shows **£** (the preference `PREFERENCE_CURRENCY_LOCALE` is `en/GB`). Orders are in EUR, so before a real run:
1. Back up the data folder (`docs/testing.md`).
2. In Fakturama: **File › Preferences › General › Currency locale = Ireland**. The example next to it shows `€-1,234.57`; the preference is stored as `ga/IE`. Ireland keeps `.` as the decimal point, which the bot types (`250.00`). The combo is long: click it, then type `Ire` to jump there.
3. OK, then restart Fakturama and open a New Order: Total shows `€0.00`.

`python -m order_bot doctor` checks this (`currency` line) when a document editor is open, and every `run` compares the currency at the totals check, before the Order is saved.

## 4. The bot
```powershell
cd <work>\fakturama-image-to-cash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest
```
- Python 3.13. Dependencies (pydantic, anthropic, pillow, uiautomation, the Windows OCR `winrt-*` packages, rapidocr-onnxruntime, pytest) come from `pyproject.toml`.
- Image reading uses the OCR built into Windows: an OCR language must be installed (English normally is). Check with `Get-WindowsCapability -Online -Name Language.OCR*`.
- An Anthropic API key is optional (`copy .env.example .env`, then set `ANTHROPIC_API_KEY`); without one the bot uses OCR.

## Never commit
`.env`, `.venv/`, the installer zip/exe, `setup/` and the `fakturama-data` folder. `.gitignore` already excludes them.
