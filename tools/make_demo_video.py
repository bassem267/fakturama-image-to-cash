"""Turn a capture from tools/record_demo.py into the demo video: a title card, the order image,
then the live run with the whole Fakturama window in view the entire time, a drawn cursor with a
red ring on every click, a caption per stage of the brief (1 to 5), and an end card with the result.

The run is shown faster than it happened: 2x around clicks, and the stretches without a click
(waits, typing, OCR) faster still, marked "fast-forward" with their speed. Frames are dropped to
speed up, never blended, and no stage is cut out.

    python tools/make_demo_video.py TAKE_DIR RUN_DIR samples/00-sample-order-image.png MASTER.mp4
    python tools/make_demo_video.py --fit MASTER.mp4 docs/demo/demo.mp4            (at most 24 MB)
    python tools/make_demo_video.py --gif MASTER.mp4 START SECONDS docs/demo/demo.gif [X:Y:W:H]
    python tools/make_demo_video.py --thumbnail MASTER.mp4 AT docs/demo/thumbnail.png

TAKE_DIR holds raw.mkv and track.json; RUN_DIR is that run's folder (run.jsonl, summary.md).
Times line up through the wall clock: track.json dates the first video frame, and run.jsonl dates
every step. The first command prints where each step starts in the video, which is how START and
AT are picked. --gif takes an optional crop of the 1920x1080 master, so the preview stays readable
at 720 px. Needs ffmpeg (imageio-ffmpeg), numpy, Pillow.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_W, OUT_H, FPS = 1920, 1080, 30
BG = (0x12, 0x35, 0x24)  # solid Phthalo Green
RED = (211, 47, 47)      # the callout red of docs/evidence/annotated/
PAD_TOP, CAPTION_H = 24, 84   # the window sits above an 84 px caption band
ACTION_SPEED = 2             # playback speed around clicks
CLICK_BEFORE, CLICK_AFTER, JOIN_GAP = 0.5, 0.9, 1.0   # seconds of source kept at ACTION_SPEED per click
RUN_SECONDS = 92             # target length of the run part; sets the fast-forward speed
RIPPLE = 0.9                 # seconds of source a click ring lasts
FONT_DIR = Path("C:/Windows/Fonts")

STAGES = [  # (step name prefix, caption); the numbers are the brief's stages
    ("ensure_order_open", "1   Open a new Order: Date, Cust.Ref., Net prices"),
    ("ensure_order_header", "1   Open a new Order: Date, Cust.Ref., Net prices"),
    ("ensure_debtor_selected", "2   Select the Debtor, or create it with its payment method"),
    ("ensure_product", "3   Select or create each Product, then complete its line"),
    ("ensure_line", "3   Select or create each Product, then complete its line"),
    ("check_order_totals", "4   Check the totals against the image, save the Order once"),
    ("ensure_order_saved", "4   Check the totals against the image, save the Order once"),
    ("ensure_invoice_linked", "4   Create the follow-up Invoice from the saved Order"),
    ("ensure_invoice", "5   Complete the Invoice: payment method, paid, date, value"),
    ("final_check", "5   Verify both records in Data › Documents"),
]
IMAGE_CAPTION = "1   Extract the image: two free OCR engines, checked by arithmetic"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        p = FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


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
    return track, samples, clicks, steps


def caption_at(t: float, steps) -> str:
    current = None
    for name, start, _ in steps:
        if start <= t:
            current = name
    for prefix, text in STAGES:
        if current and current.startswith(prefix):
            return text
    return STAGES[0][1]


def source_times(start: float, end: float, clicks) -> tuple[list[tuple[float, bool]], int]:
    """Which source moment each output frame shows, and whether it is fast-forwarded.

    A window around every click plays at ACTION_SPEED; windows less than JOIN_GAP apart are joined
    so the marker doesn't flicker. Everything else plays at one whole-number speed, the smallest
    that brings the run to RUN_SECONDS or less."""
    n = int((end - start) * FPS) + 1
    action = np.zeros(n, dtype=bool)
    last_b = None
    for t, _, _ in clicks:
        a, b = int((t - CLICK_BEFORE - start) * FPS), int((t + CLICK_AFTER - start) * FPS)
        if last_b is not None and a - last_b < JOIN_GAP * FPS:
            a = last_b
        action[max(a, 0):max(b, 0)] = True
        last_b = max(b, 0)
    n_action, n_idle = int(action.sum()), int((~action).sum())
    budget = RUN_SECONDS * FPS - n_action / ACTION_SPEED
    idle_speed = min(20, max(4, math.ceil(n_idle / max(1.0, budget))))
    times, i = [], 0.0
    while i < n:
        fast = not action[int(i)]
        times.append((start + i / FPS, fast))
        i += idle_speed if fast else ACTION_SPEED
    return times, idle_speed


# --- drawing ----------------------------------------------------------------------------------

def rounded_mask(w: int, h: int, r: int) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
    return m


def base_canvas(cw: int, ch: int, x0: int, y0: int) -> Image.Image:
    canvas = Image.new("RGB", (OUT_W, OUT_H), BG)
    shadow = Image.new("L", (OUT_W, OUT_H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((x0, y0 + 8, x0 + cw, y0 + ch + 8), 12, fill=140)
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    canvas.paste(Image.new("RGB", (OUT_W, OUT_H), (0, 0, 0)), (0, 0), shadow)
    return canvas


def pill(text: str, size: int = 34, fill=(255, 255, 255, 240), ink=(18, 53, 36)) -> Image.Image:
    f = font(size, bold=True)
    l, t, r, b = f.getbbox(text)
    w, h = r - l + 56, b - t + 28
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, h - 1), h // 2, fill=fill)
    d.text((28 - l, 14 - t), text, font=f, fill=ink)
    return im


CURSOR = [(0, 0), (0, 31), (8, 24), (13, 36), (19, 33), (14, 22), (24, 22)]


def draw_cursor(img: Image.Image, x: float, y: float, ripple: float | None) -> None:
    """A large arrow, and after a click a red ring that grows from the click point (ripple 0..1)."""
    d = ImageDraw.Draw(img, "RGBA")
    if ripple is not None:
        r = 18 + 40 * ripple
        alpha = int(255 * (1 - ripple) ** 0.6)
        d.ellipse((x - 15, y - 15, x + 15, y + 15), fill=RED + (int(alpha * 0.45),))
        d.ellipse((x - r, y - r, x + r, y + r), outline=RED + (alpha,), width=6)
    s = 1.7
    pts = [(x + px * s, y + py * s) for px, py in CURSOR]
    d.polygon([(px + 3, py + 4) for px, py in pts], fill=(0, 0, 0, 100))
    d.polygon(pts, fill=(255, 255, 255, 255))
    d.line(pts + [pts[0]], fill=(20, 20, 20, 255), width=3)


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


def card(lines: list[tuple[str, int, bool, tuple]]) -> Image.Image:
    im = Image.new("RGB", (OUT_W, OUT_H), BG)
    d = ImageDraw.Draw(im)
    heights = [font(s, b).getbbox(t)[3] + 22 for t, s, b, _ in lines]
    y = (OUT_H - sum(heights)) // 2
    for (t, s, b, color), h in zip(lines, heights):
        f = font(s, b)
        w = f.getbbox(t)[2]
        d.text(((OUT_W - w) // 2, y), t, font=f, fill=color)
        y += h
    return im


# --- the other modes --------------------------------------------------------------------------

def fit_size(master: Path, out: Path, mb: float = 24.0) -> None:
    """Make the repo copy at most `mb` MB: the master as it is when it already fits, otherwise a
    two-pass H.264 encode sized to `mb`."""
    if master.stat().st_size <= mb * 2**20:
        shutil.copyfile(master, out)
        return
    probe = subprocess.run([ffmpeg(), "-i", str(master)], capture_output=True, text=True).stderr
    h, m, sec = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe).groups()
    seconds = int(h) * 3600 + int(m) * 60 + float(sec)
    kbps = int(mb * 8 * 1024 / seconds) - 8
    log = str(out.with_suffix(""))
    common = [ffmpeg(), "-y", "-loglevel", "error", "-i", str(master), "-c:v", "libx264", "-preset", "slow",
              "-tune", "animation", "-b:v", f"{kbps}k", "-pix_fmt", "yuv420p", "-passlogfile", log]
    subprocess.run(common + ["-pass", "1", "-an", "-f", "null", "NUL"], check=True)
    subprocess.run(common + ["-pass", "2", "-movflags", "+faststart", str(out)], check=True)
    for f in out.parent.glob(out.stem + "*.log*"):
        f.unlink()


def make_gif(master: Path, start: str, seconds: str, out: Path, crop: str | None) -> None:
    """A short README preview: 720 px wide, 10 fps, its own 128-colour palette."""
    pre = ""
    if crop:
        x, y, w, h = crop.split(":")
        pre = f"crop={w}:{h}:{x}:{y},"
    vf = (f"{pre}fps=10,scale=720:-2:flags=lanczos,split[a][b];"
          "[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4")
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-ss", start, "-t", seconds, "-i", str(master),
                    "-filter_complex", vf, str(out)], check=True)


def make_thumbnail(master: Path, at: str, out: Path) -> None:
    """One frame of the video at 1280x720."""
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-ss", at, "-i", str(master), "-frames:v", "1",
                    "-vf", "scale=1280:-2:flags=lanczos", str(out)], check=True)


# --- main -------------------------------------------------------------------------------------

def render(take: Path, run: Path, image: Path, out: Path) -> None:
    track, samples, clicks, steps = load(take, run)
    summary = (run / "summary.md").read_text(encoding="utf-8")
    order_no = re.search(r"Order No\.:\*\* (\S+)", summary).group(1)
    invoice_no = re.search(r"Invoice No\.:\*\* (\S+)", summary).group(1)
    totals = re.search(r"net ([\d.]+), VAT ([\d.]+), gross ([\d.]+) (\w+)", summary).groups()

    # the whole capture, scaled to fit between the top margin and the caption band
    sw, sh = track["region"][2], track["region"][3]
    ch = OUT_H - PAD_TOP - CAPTION_H
    cw = round(ch * sw / sh)
    if cw > OUT_W - 40:
        cw = OUT_W - 40
        ch = round(cw * sh / sw)
    x0, y0 = (OUT_W - cw) // 2, PAD_TOP
    k = cw / sw
    canvas = base_canvas(cw, ch, x0, y0)
    mask = rounded_mask(cw, ch, 12)

    start = steps[0][1] - 1.0
    end = steps[-1][2] + 2.5
    times, idle_speed = source_times(start, end, clicks)

    dec = subprocess.Popen([ffmpeg(), "-loglevel", "error", "-i", str(take / "raw.mkv"),
                            "-vf", f"scale={cw}:{ch}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen([ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
                            "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            str(out)], stdin=subprocess.PIPE)
    frame_bytes = cw * ch * 3
    src_fps = track["fps"]
    emitted = 0

    def emit(im: Image.Image, frames: int = 1) -> None:
        nonlocal emitted
        data = im.tobytes()
        for _ in range(frames):
            enc.stdin.write(data)
        emitted += frames

    def caption_band(im: Image.Image, text: str, cache: dict) -> None:
        if text not in cache:
            cache[text] = pill(text)
        cap = cache[text]
        im.paste(cap, ((OUT_W - cap.width) // 2, OUT_H - CAPTION_H + (CAPTION_H - cap.height) // 2), cap)

    captions: dict[str, Image.Image] = {}

    # title, then the order image; hard cuts between the parts
    title = card([("Fakturama image-to-cash bot", 76, True, (255, 255, 255)),
                  ("One order image in, a verified Order and a paid Invoice out", 38, False, (214, 230, 220)),
                  ("Bassem Ismail", 32, False, (170, 200, 182)),
                  (f"A live run on Fakturama 2.2.1, shown at {ACTION_SPEED}x; "
                   f"the stretches between clicks are fast-forwarded", 26, False, (170, 200, 182))])
    emit(title, int(3.5 * FPS))
    order_img = Image.open(image).convert("RGB")
    order_img.thumbnail((1700, OUT_H - CAPTION_H - 2 * PAD_TOP))
    order_card = Image.new("RGB", (OUT_W, OUT_H), BG)
    order_card.paste(order_img, ((OUT_W - order_img.width) // 2, PAD_TOP + 12), rounded_mask(*order_img.size, 12))
    caption_band(order_card, IMAGE_CAPTION, captions)
    emit(order_card, int(4.5 * FPS))

    # the run
    cur_x, cur_y = Spring(samples[0][1], 160), Spring(samples[0][2], 160)
    si, frame_t, frame = 0, -1 / src_fps, None
    fast_pill = pill(f"fast-forward {idle_speed}x", 24, fill=RED + (235,), ink=(255, 255, 255))
    marks, seen = [], set()
    last = None
    for t, fast in times:
        while frame_t + 1 / src_fps <= t or frame is None:
            buf = dec.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = buf
            frame_t += 1 / src_fps
        for name, s0, _ in steps:
            if s0 <= t and name not in seen:
                seen.add(name)
                marks.append((name, emitted / FPS))
        im = canvas.copy()
        im.paste(Image.frombuffer("RGB", (cw, ch), frame), (x0, y0), mask)
        while si + 1 < len(samples) and samples[si + 1][0] <= t:
            si += 1
        _, mx, my, _ = samples[si]
        px = x0 + cur_x.step(mx, 1 / FPS) * k
        py = y0 + cur_y.step(my, 1 / FPS) * k
        ripple = next(((t - ct) / RIPPLE for ct, _, _ in reversed(clicks) if 0 <= t - ct < RIPPLE), None)
        draw_cursor(im, px, py, ripple)
        caption_band(im, caption_at(t, steps), captions)
        if fast:
            im.paste(fast_pill, (x0 + cw - fast_pill.width,  # in the caption band, clear of the window
                                 OUT_H - CAPTION_H + (CAPTION_H - fast_pill.height) // 2), fast_pill)
        emit(im)
        last = im

    # result
    emit(last, int(1.0 * FPS))
    end_card = card([("Saved and verified in Fakturama", 64, True, (255, 255, 255)),
                     (f"Order {order_no}   ·   Invoice {invoice_no}, paid", 44, False, (214, 230, 220)),
                     (f"Net {totals[0]}  ·  VAT {totals[1]}  ·  Gross {totals[2]} {totals[3]}", 40, False, (214, 230, 220)),
                     ("Each step verified by reading the screen back · one log line per step in run.jsonl",
                      30, False, (170, 200, 182))])
    emit(end_card, int(5 * FPS))
    enc.stdin.close()
    enc.wait()
    dec.kill()
    print(f"{out}: {out.stat().st_size / 2**20:.1f} MB, {emitted / FPS:.0f} s, window at {k:.3f} of the capture, "
          f"fast-forward {idle_speed}x")
    for name, at in marks:
        print(f"  {at:6.1f} s  {name}")


def main() -> int:
    a = sys.argv[1:]
    if a[0] == "--fit":          # --fit MASTER.mp4 OUT.mp4
        fit_size(Path(a[1]), Path(a[2]))
    elif a[0] == "--gif":        # --gif MASTER.mp4 START SECONDS OUT.gif [X:Y:W:H]
        make_gif(Path(a[1]), a[2], a[3], Path(a[4]), a[5] if len(a) > 5 else None)
    elif a[0] == "--thumbnail":  # --thumbnail MASTER.mp4 AT OUT.png
        make_thumbnail(Path(a[1]), a[2], Path(a[3]))
    else:                        # TAKE_DIR RUN_DIR IMAGE MASTER.mp4
        render(Path(a[0]), Path(a[1]), Path(a[2]), Path(a[3]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
