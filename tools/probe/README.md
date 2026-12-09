# UIA probe

Two small scripts used to map what Windows UI Automation can see in Fakturama 2.2.1. They are setup tools, not part of the bot. The results are in [`docs/probe/`](../../docs/probe/) and summarised in `docs/design.md` §3.

| File | What it does |
|---|---|
| `uia_probe.py` | Dumps the UIA tree of every window whose Name contains "Fakturama" (or `--title TEXT`): one line per element with control type, Name, AutomationId, class, rectangle, supported patterns and Value |
| `drive.py` | Helpers used while probing: fill the first-start dialog (`init`), press a named control (`invoke`), click the Nth icon next to a label (`iconbeside`), list controls (`list`), screenshot a window (`shot`) |

## Re-run the probe
Fakturama must be running (see [`docs/setup-windows.md`](../../docs/setup-windows.md)). From the repo root, with the venv active:

```powershell
# 1. New Order editor
python tools\probe\drive.py invoke "Fakturama - " ButtonControl "Create: New Order"
python tools\probe\uia_probe.py docs\probe\dump_new_order.txt
python tools\probe\drive.py shot "Fakturama - " docs\probe\new_order.png

# 2. Select the address (1st icon next to "Addresses"), then Cancel
python tools\probe\drive.py iconbeside "Fakturama - " Addresses 0
python tools\probe\uia_probe.py docs\probe\dump_select_address.txt --title "Select the address"
python tools\probe\drive.py shot "Select the address" docs\probe\select_address.png
python tools\probe\drive.py invoke "Select the address" ButtonControl Cancel

# 3. Select a product (1st icon next to "Items"), then Cancel
python tools\probe\drive.py iconbeside "Fakturama - " Items 0
python tools\probe\uia_probe.py docs\probe\dump_select_product.txt --title "Select a product"
python tools\probe\drive.py shot "Select a product" docs\probe\select_product.png
python tools\probe\drive.py invoke "Select a product" ButtonControl Cancel
```
Nothing is saved in Fakturama; close the New Order tab without saving afterwards.

Note: the local folder path in the dumps is shortened to `<work>`. AutomationIds in the dumps are window handles and change every run, so diffs between runs show them as changed.
