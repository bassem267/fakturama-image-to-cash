"""Record one live run for the demo video: the Fakturama window area at full resolution, plus a
cursor track (position and button state, 100 Hz) for tools/make_demo_video.py.

    python tools/record_demo.py OUT_DIR samples/00-sample-order-image.png

Test setup only, not part of the bot: the Fakturama window is moved to (0, 0) and sized 2800x1500
so the capture region is known. The raw cursor isn't captured; the video draws a smoothed one.
Writes OUT_DIR/raw.mkv, OUT_DIR/track.json and the bot's run folder name in OUT_DIR/run.txt.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import imageio_ffmpeg  # noqa: E402

import order_bot.fakturama.locator as L  # noqa: E402

WIN = (0, 0, 2800, 1500)
REGION = (2782, 1484)  # the window without its outer shadow, where the desktop shows through
FPS = 30


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def track_cursor(stop: threading.Event, out: list, t0: float) -> None:
    u = ctypes.windll.user32
    p = _Point()
    while not stop.is_set():
        u.GetCursorPos(ctypes.byref(p))
        down = bool(u.GetAsyncKeyState(0x01) & 0x8000)
        out.append((round(time.time() - t0, 3), p.x, p.y, down))
        time.sleep(0.01)


def main() -> int:
    out_dir, image = Path(sys.argv[1]), sys.argv[2]
    out_dir.mkdir(parents=True, exist_ok=True)
    u = ctypes.windll.user32
    u.SetProcessDPIAware()
    h = L.main_window(timeout=20).NativeWindowHandle
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)
    u.ShowWindow(h, 9)
    time.sleep(0.5)
    u.MoveWindow(h, *WIN, True)
    u.SetForegroundWindow(h)
    time.sleep(1)

    w, hgt = REGION
    grab = f"ddagrab=output_idx=0:framerate={FPS}:offset_x=0:offset_y=0:video_size={w}x{hgt}:draw_mouse=0"
    ff = subprocess.Popen(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-f", "lavfi", "-i", grab,
         "-vf", "hwdownload,format=bgra,format=yuv444p,showinfo", "-c:v", "libx264", "-preset", "ultrafast",
         "-crf", "12", str(out_dir / "raw.mkv")],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    first: list[float] = []

    def drain() -> None:  # showinfo prints a line per frame: the first one dates frame 0 (pts 0)
        for line in iter(ff.stderr.readline, b""):
            if not first and b" n:   0 " in line:
                first.append(time.time())

    threading.Thread(target=drain, daemon=True).start()
    while not first:
        time.sleep(0.01)
    time.sleep(1.0)
    t0 = time.time()
    samples: list = []
    stop = threading.Event()
    th = threading.Thread(target=track_cursor, args=(stop, samples, t0), daemon=True)
    th.start()

    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "order_bot", "run", image], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    print(r.stdout[-800:], r.stderr[-800:])
    time.sleep(3)
    stop.set()
    th.join()
    ff.stdin.write(b"q")
    ff.stdin.close()
    ff.wait()
    run = next((ln.split("runs\\")[-1].split("\\")[0] for ln in r.stdout.splitlines() if "summary:" in ln), "")
    (out_dir / "run.txt").write_text(run, encoding="utf-8")
    (out_dir / "track.json").write_text(json.dumps(
        {"t0": t0, "video_t0": first[0], "fps": FPS, "region": [0, 0, w, hgt], "samples": samples}), encoding="utf-8")
    print("recorded", out_dir / "raw.mkv", (out_dir / "raw.mkv").stat().st_size // 2**20, "MB; run", run)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
