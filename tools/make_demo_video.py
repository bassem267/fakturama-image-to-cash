"""Turn a capture from tools/record_demo.py into the demo video: a title card, the order image,
then the live run with eased zooms toward each click, a smoothed cursor, a caption per stage,
idle waits sped up, and an end card with the result.

    python tools/make_demo_video.py TAKE_DIR runs/<run_id> samples/00-sample-order-image.png OUT.mp4
    python tools/make_demo_video.py --fit OUT.mp4 docs/demo/demo.mp4   (two-pass, about 45 MB)

TAKE_DIR holds raw.mkv and track.json. Times line up through the wall clock: track.json dates the
first video frame, and run.jsonl dates every step. Needs ffmpeg (imageio-ffmpeg), numpy, Pillow.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_W, OUT_H, FPS = 1920, 1080, 30
BG = (0x12, 0x35, 0x24)  # solid Phthalo Green
PAD_X, PAD_TOP, CAPTION_H = 90, 46, 106
ZOOM = 1.75
FONT_DIR = Path("C:/Windows/Fonts")

STAGES = [  # (step name prefix, caption)
    ("ensure_order_open", "2   Open a new Order: date, Cust.Ref., net prices"),
    ("ensure_order_header", "2   Open a new Order: date, Cust.Ref., net prices"),
    ("ensure_debtor_selected", "3   Find the Debtor, or create it with its payment method"),
    ("ensure_product", "4   Products and lines, one at a time, each read back"),
    ("ensure_line", "4   Products and lines, one at a time, each read back"),
    ("check_order_totals", "5   Totals checked against the image, then the Order saved once"),
    ("ensure_order_saved", "5   Totals checked against the image, then the Order saved once"),
    ("ensure_invoice", "6   Follow-up Invoice from the Order, marked paid"),
    ("final_check", "7   Final check in Data › Documents"),
]


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        p = FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


# --- timeline ---------------------------------------------------------------------------------

def load(take: Path, run: Path):
    track = json.loads((take / "track.json").read_text(encoding="utf-8"))
    v0 = track["video_t0"]
    shift = track["t0"] - v0
    samples = [(t + shift, x, y, d) for t, x, y, d in track["samples"]]
    clicks = [(samples[i][0], samples[i][1], samples[i][2]) for i in range(1, len(samples))
              if samples[i][3] and not samples[i - 1][3]]
    steps = []
    for line in (run / "run.jsonl").read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        if e.get("event") != "step":
            continue
        end = datetime.fromisoformat(e["ts"]).timestamp() - v0
        steps.append((e["step"], end - (e.get("duration_ms") or 0) / 1000, end))
    return samples, clicks, steps


def caption_at(t: float, steps) -> str:
    current = None
    for name, start, _ in steps:
        if start <= t:
            current = name
    for prefix, text in STAGES:
        if current and current.startswith(prefix):
            return text
    return STAGES[0][1]


def source_times(start: float, end: float, clicks, samples) -> tuple[list[float], list[int]]:
    """Which source moment each output frame shows: real time around clicks and cursor moves,
    sped up in between. The idle speed is picked so the run lasts about 140 s."""
    busy = np.zeros(int((end - start) * FPS) + 1, dtype=bool)
    for t, _, _ in clicks:
        a, b = int((t - 1.0 - start) * FPS), int((t + 1.6 - start) * FPS)
        busy[max(a, 0):max(b, 0)] = True
    for (t1, x1, y1, _), (t2, x2, y2, _) in zip(samples, samples[1:]):
        if abs(x2 - x1) + abs(y2 - y1) > 4 and start <= t1 <= end:
            i = int((t1 - start) * FPS)
            busy[max(i - 10, 0):i + 15] = True
    n_busy, n_idle = int(busy.sum()), int((~busy).sum())
    speed = min(12.0, max(3.0, n_idle / max(1.0, 140 * FPS - n_busy / 1.5)))
    times, rates, i = [], [], 0.0
    while i < len(busy):
        b = busy[int(i)]
        times.append(start + i / FPS)
        rates.append(1 if b else int(round(speed)))
        i += 1.5 if b else speed
    return times, rates


# --- drawing ----------------------------------------------------------------------------------

def rounded_mask(w: int, h: int, r: int) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
    return m


def base_canvas(cw: int, ch: int, x0: int, y0: int) -> Image.Image:
    canvas = Image.new("RGB", (OUT_W, OUT_H), BG)
    shadow = Image.new("L", (OUT_W, OUT_H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((x0, y0 + 14, x0 + cw, y0 + ch + 14), 22, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    canvas.paste(Image.new("RGB", (OUT_W, OUT_H), (0, 0, 0)), (0, 0), shadow)
    return canvas


def pill(text: str, size: int = 34) -> Image.Image:
    f = font(size, bold=True)
    l, t, r, b = f.getbbox(text)
    w, h = r - l + 56, b - t + 30
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, h - 1), h // 2, fill=(255, 255, 255, 236))
    d.text((28 - l, 15 - t), text, font=f, fill=(18, 53, 36))
    return im


CURSOR = [(0, 0), (0, 31), (8, 24), (13, 36), (19, 33), (14, 22), (24, 22)]


def draw_cursor(img: Image.Image, x: float, y: float, ripple: float | None) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    if ripple is not None:  # 0..1 after a click
        r = 14 + 34 * ripple
        d.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255, int(230 * (1 - ripple))), width=4)
    s = 1.15
    pts = [(x + px * s, y + py * s) for px, py in CURSOR]
    d.polygon([(px + 2, py + 3) for px, py in pts], fill=(0, 0, 0, 90))
    d.polygon(pts, fill=(255, 255, 255, 255), outline=(20, 20, 20, 255))
    d.line(pts + [pts[0]], fill=(20, 20, 20, 255), width=2)


class Spring:
    """Critically damped: eases toward a moving target without overshoot."""

    def __init__(self, value: float, stiffness: float):
        self.x, self.v, self.k = value, 0.0, stiffness

    def step(self, target: float, dt: float) -> float:
        c = 2 * math.sqrt(self.k)
        for _ in range(4):
            h = dt / 4
            self.v += (self.k * (target - self.x) - c * self.v) * h
            self.x += self.v * h
        return self.x


def card(lines: list[tuple[str, int, bool, tuple]], extra: Image.Image | None = None) -> Image.Image:
    im = Image.new("RGB", (OUT_W, OUT_H), BG)
    d = ImageDraw.Draw(im)
    heights = [font(s, b).getbbox(t)[3] + 22 for t, s, b, _ in lines]
    y = (OUT_H - sum(heights) - (extra.height + 40 if extra else 0)) // 2
    if extra:
        im.paste(extra, ((OUT_W - extra.width) // 2, y), extra if extra.mode == "RGBA" else None)
        y += extra.height + 40
    for (t, s, b, color), h in zip(lines, heights):
        f = font(s, b)
        w = f.getbbox(t)[2]
        d.text(((OUT_W - w) // 2, y), t, font=f, fill=color)
        y += h
    return im


def blend(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    return Image.blend(a, b, max(0.0, min(1.0, k)))


def fit_size(master: Path, out: Path, mb: float = 45.0) -> None:
    """Two-pass H.264 sized to about `mb` MB, so the video can live in the repo (under 50 MB)."""
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    probe = subprocess.run([ff, "-i", str(master)], capture_output=True, text=True).stderr
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe).groups()
    seconds = int(h) * 3600 + int(m) * 60 + float(sec)
    kbps = int(mb * 8 * 1024 / seconds) - 8
    log = str(out.with_suffix(""))
    common = [ff, "-y", "-loglevel", "error", "-i", str(master), "-c:v", "libx264", "-preset", "slow",
              "-tune", "animation", "-b:v", f"{kbps}k", "-pix_fmt", "yuv420p", "-passlogfile", log]
    subprocess.run(common + ["-pass", "1", "-an", "-f", "null", "NUL"], check=True)
    subprocess.run(common + ["-pass", "2", "-movflags", "+faststart", str(out)], check=True)
    for f in out.parent.glob(out.stem + "*.log*"):
        f.unlink()


# --- main -------------------------------------------------------------------------------------

def main() -> int:
    if sys.argv[1] == "--fit":  # make_demo_video.py --fit MASTER.mp4 OUT.mp4
        fit_size(Path(sys.argv[2]), Path(sys.argv[3]))
        return 0
    take, run, image, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    samples, clicks, steps = load(take, run)
    summary = (run / "summary.md").read_text(encoding="utf-8")
    order_no = re.search(r"Order No\.:\*\* (\S+)", summary).group(1)
    invoice_no = re.search(r"Invoice No\.:\*\* (\S+)", summary).group(1)
    totals = re.search(r"net ([\d.]+), VAT ([\d.]+), gross ([\d.]+) (\w+)", summary).groups()

    track = json.loads((take / "track.json").read_text(encoding="utf-8"))
    sw, sh = track["region"][2], track["region"][3]
    cw = OUT_W - 2 * PAD_X
    ch = round(cw * sh / sw)
    if PAD_TOP + ch + CAPTION_H > OUT_H:
        ch = OUT_H - PAD_TOP - CAPTION_H
        cw = round(ch * sw / sh)
    x0, y0 = (OUT_W - cw) // 2, PAD_TOP
    canvas = base_canvas(cw, ch, x0, y0)
    mask = rounded_mask(cw, ch, 22)

    start = steps[0][1] - 1.0
    end = steps[-1][2] + 2.5
    times, rates = source_times(start, end, clicks, samples)

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    dec = subprocess.Popen([ff, "-loglevel", "error", "-i", str(take / "raw.mkv"), "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
                            "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            str(out)], stdin=subprocess.PIPE)
    frame_bytes = sw * sh * 3
    src_fps = track["fps"]

    def emit(im: Image.Image) -> None:
        enc.stdin.write(im.tobytes())

    # title and order image
    title = card([("Fakturama image-to-cash bot", 76, True, (255, 255, 255)),
                  ("One order image in, a verified Order and a paid Invoice out", 38, False, (214, 230, 220)),
                  ("Bassem Ismail", 32, False, (170, 200, 182))])
    order_img = Image.open(image).convert("RGB")
    order_img.thumbnail((1500, 800))
    om = rounded_mask(*order_img.size, 16)
    order_card = Image.new("RGB", (OUT_W, OUT_H), BG)
    order_card.paste(order_img, ((OUT_W - order_img.width) // 2, 60), om)
    cap1 = pill("1   Read the image: two free OCR engines, checked by arithmetic")
    order_card.paste(cap1, ((OUT_W - cap1.width) // 2, OUT_H - CAPTION_H + 10), cap1)
    black = Image.new("RGB", (OUT_W, OUT_H), BG)
    for i in range(int(3.2 * FPS)):
        emit(blend(black, title, i / 12))
    for i in range(int(4.5 * FPS)):
        emit(blend(title, order_card, i / 12))

    # the run
    cam_x, cam_y, cam_z = Spring(sw / 2, 9), Spring(sh / 2, 9), Spring(1.0, 6)
    cur_x, cur_y = Spring(samples[0][1], 160), Spring(samples[0][2], 160)
    si, frame_t, frame = 0, -1 / src_fps, None
    captions: dict[str, Image.Image] = {}
    fast = pill("fast-forward", 24)
    last = None
    for n, (t, rate) in enumerate(zip(times, rates)):
        while frame_t + 1 / src_fps <= t or frame is None:
            buf = dec.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = buf
            frame_t += 1 / src_fps
        src = Image.frombuffer("RGB", (sw, sh), frame)
        while si + 1 < len(samples) and samples[si + 1][0] <= t:
            si += 1
        _, mx, my, _ = samples[si]
        near = [(cx, cy) for ct, cx, cy in clicks if t - 1.6 <= ct <= t + 0.7]
        if near:
            tx, ty, tz = sum(c[0] for c in near) / len(near), sum(c[1] for c in near) / len(near), ZOOM
        else:
            tx, ty, tz = sw / 2, sh / 2, 1.0
        dt = 1 / FPS
        z = cam_z.step(tz, dt)
        vw, vh = sw / z, sh / z
        cx = min(max(cam_x.step(tx, dt), vw / 2), sw - vw / 2)
        cy = min(max(cam_y.step(ty, dt), vh / 2), sh - vh / 2)
        box = (cx - vw / 2, cy - vh / 2, cx + vw / 2, cy + vh / 2)
        view = src.resize((cw, ch), Image.LANCZOS, box=box)
        px = (cur_x.step(mx, dt) - box[0]) * cw / vw
        py = (cur_y.step(my, dt) - box[1]) * ch / vh
        ripple = next(((t - ct) / 0.45 for ct, _, _ in reversed(clicks) if 0 <= t - ct < 0.45), None)
        draw_cursor(view, px, py, ripple)
        im = canvas.copy()
        im.paste(view, (x0, y0), mask)
        text = caption_at(t, steps)
        if text not in captions:
            captions[text] = pill(text)
        cap = captions[text]
        im.paste(cap, ((OUT_W - cap.width) // 2, y0 + ch + (OUT_H - y0 - ch - cap.height) // 2), cap)
        if rate > 1:
            im.paste(fast, (x0 + cw - fast.width - 18, y0 + 18), fast)
        if n < 12:
            im = blend(order_card, im, n / 12)
        emit(im)
        last = im

    # result
    end_card = card([("Saved and verified in Fakturama", 64, True, (255, 255, 255)),
                     (f"Order {order_no}   ·   Invoice {invoice_no}, paid", 44, False, (214, 230, 220)),
                     (f"Net {totals[0]}  ·  VAT {totals[1]}  ·  Gross {totals[2]} {totals[3]}", 40, False, (214, 230, 220)),
                     ("Every value read back from the UI · audit log in run.jsonl", 30, False, (170, 200, 182))])
    for i in range(int(5 * FPS)):
        emit(blend(last, end_card, i / 15))
    enc.stdin.close()
    enc.wait()
    dec.kill()
    print(f"{out}: {out.stat().st_size / 2**20:.1f} MB, {len(times) / FPS + 12.7:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
