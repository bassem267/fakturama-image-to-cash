"""Small UIA helpers used while probing Fakturama (setup only, not the bot).

python drive.py shot <window-substring> <out.png>
python drive.py init <data-dir>            # fill first-start dialog, press OK
python drive.py invoke <window-substring> <ControlType> <Name> [index]
python drive.py list <window-substring> <ControlType>   # names of matching controls
"""
import ctypes
import sys
import time

import uiautomation as auto
from PIL import ImageGrab

ctypes.windll.shcore.SetProcessDpiAwareness(2)


def find_window(sub, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        for w in auto.GetRootControl().GetChildren():
            if sub.lower() in (w.Name or "").lower():
                return w
            if "fakturama" in (w.Name or "").lower():  # owned dialogs sit under the main window
                for c in w.GetChildren():
                    if c.ControlTypeName == "WindowControl" and sub.lower() in (c.Name or "").lower():
                        return c
        time.sleep(0.5)
    raise SystemExit(f"window '{sub}' not found")


def walk(ctrl, depth=0):
    yield ctrl
    if depth < 30:
        for c in ctrl.GetChildren():
            yield from walk(c, depth + 1)


def matches(win, ctype, name=None):
    out = []
    for c in walk(win):
        if c.ControlTypeName == ctype and (name is None or (c.Name or "") == name):
            out.append(c)
    return out


def shot(win, path):
    win.SetFocus()
    time.sleep(0.8)
    r = win.BoundingRectangle
    ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True).save(path)
    print("saved", path, r)


def press(c):
    p = c.GetPattern(auto.PatternId.InvokePattern)
    if p:
        p.Invoke()
    else:
        c.Click(simulateMove=False)


def main():
    cmd = sys.argv[1]
    if cmd == "shot":
        shot(find_window(sys.argv[2]), sys.argv[3])
    elif cmd == "init":
        w = find_window("Fakturama Initialization")
        edit = matches(w, "EditControl", "Working Directory")[0]
        edit.GetPattern(auto.PatternId.ValuePattern).SetValue(sys.argv[2])
        cb = matches(w, "CheckBoxControl", "use default database settings")[0]
        print("checkbox state", cb.GetPattern(auto.PatternId.TogglePattern).ToggleState)
        print("value now", edit.GetPattern(auto.PatternId.ValuePattern).Value)
        press(matches(w, "ButtonControl", "OK")[0])
    elif cmd == "invoke":
        w = find_window(sys.argv[2])
        idx = int(sys.argv[5]) if len(sys.argv) > 5 else 0
        cs = matches(w, sys.argv[3], sys.argv[4])
        print(f"{len(cs)} matches")
        press(cs[idx])
    elif cmd == "iconbeside":  # iconbeside <window> <label> <index>: click Nth image next to a label
        w = find_window(sys.argv[2])
        label = matches(w, "TextControl", sys.argv[3])[0]
        imgs = [c for c in label.GetParentControl().GetChildren() if c.ControlTypeName == "ImageControl"]
        target = imgs[int(sys.argv[4])]
        print(f"{len(imgs)} icons; clicking", target.BoundingRectangle)
        target.Click(simulateMove=False)
    elif cmd == "list":
        w = find_window(sys.argv[2])
        for c in matches(w, sys.argv[3]):
            print(repr(c.Name), c.AutomationId, c.BoundingRectangle)


if __name__ == "__main__":
    main()
