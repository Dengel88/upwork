"""
Claude Code / Python + Pillow + FFmpeg 2D YouTube Animation Pipeline
Produces a 15-second 1280x720 30fps Hinglish business explainer demo:
- Consistent Nano Banana 2D comic scenes with Ken Burns motion & diagonal whip-wipes
- Programmatic animated business valuation chart (Zepto $200M -> $5.0B)
- Word-level dynamic Hinglish captions synced to voiceover timestamps
- Synthesized chill explainer BGM + transition whooshes mixed to -14 LUFS
"""

import json
import math
import os
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
PIPELINE_DIR = ROOT / "pipeline"
ASSETS_DIR = ROOT / "assets"
MANIFEST_PATH = PIPELINE_DIR / "script_manifest.json"
OUT_VIDEO = ASSETS_DIR / "zepto_demo_15s.mp4"
OUT_POSTER = ASSETS_DIR / "zepto_demo_poster.jpg"

W, H = 1280, 720
FPS = 30


def load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/calibrib.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def load_impact_font(size: int) -> ImageFont.FreeTypeFont:
    for path in [
        "C:/Windows/Fonts/ariblk.ttf",
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
    ]:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return load_font(size, bold=True)


def ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def ken_burns_crop(img: Image.Image, progress: float, mode: str) -> Image.Image:
    iw, ih = img.size
    target_ar = W / H
    # Base crop matching 16:9
    if iw / ih > target_ar:
        base_h = ih
        base_w = int(ih * target_ar)
    else:
        base_w = iw
        base_h = int(iw / target_ar)

    p = ease_in_out(progress)
    if mode == "ken_burns_zoom_in":
        zoom = 1.0 + 0.11 * p
        cx = iw * (0.50 + 0.02 * p)
        cy = ih * (0.48 - 0.02 * p)
    elif mode == "ken_burns_pan_zoom":
        zoom = 1.12 - 0.07 * p
        cx = iw * (0.47 + 0.06 * p)
        cy = ih * 0.50
    else:  # subtle_push_left
        zoom = 1.0 + 0.05 * p
        cx = iw * (0.50 - 0.015 * p)
        cy = ih * 0.50

    cw = int(base_w / zoom)
    ch = int(base_h / zoom)
    x0 = max(0, min(iw - cw, int(cx - cw / 2)))
    y0 = max(0, min(ih - ch, int(cy - ch / 2)))
    cropped = img.crop((x0, y0, x0 + cw, y0 + ch))
    return cropped.resize((W, H), Image.Resampling.LANCZOS)


def draw_rounded_box(
    draw: ImageDraw.ImageDraw,
    xy,
    radius: int,
    fill,
    outline=None,
    width: int = 2,
):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def draw_top_badge(frame: Image.Image, text: str, local_t: float):
    alpha_p = ease_out_cubic(local_t / 0.35)
    if alpha_p <= 0.02:
        return
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    font = load_font(20, bold=True)
    bbox = d.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    slide_x = int((1.0 - alpha_p) * -40)
    x0, y0 = 36 + slide_x, 28
    pad_x, pad_y = 18, 10
    draw_rounded_box(
        d,
        [x0, y0, x0 + tw + pad_x * 2, y0 + th + pad_y * 2],
        radius=10,
        fill=(15, 23, 42, int(225 * alpha_p)),
        outline=(250, 204, 21, int(240 * alpha_p)),
        width=2,
    )
    d.text((x0 + pad_x, y0 + pad_y - 2), text, font=font, fill=(250, 204, 21, int(255 * alpha_p)))
    frame.alpha_composite(overlay)


def draw_stopwatch_widget(frame: Image.Image, local_t: float):
    p = ease_out_cubic((local_t - 0.5) / 0.45)
    if p <= 0.01:
        return
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    x0, y0 = W - 260, 28
    box = [x0, y0, W - 36, y0 + 58]
    draw_rounded_box(
        d,
        box,
        radius=14,
        fill=(185, 28, 28, int(235 * p)),
        outline=(254, 240, 138, int(255 * p)),
        width=3,
    )
    # Pulsing dot
    pulse = 0.5 + 0.5 * math.sin(local_t * 10.0)
    dot_r = int(6 + 2 * pulse)
    d.ellipse(
        [x0 + 24 - dot_r, y0 + 29 - dot_r, x0 + 24 + dot_r, y0 + 29 + dot_r],
        fill=(254, 240, 138, int(255 * p)),
    )
    # Countdown 10:00 -> 09:55
    rem_sec = max(0, int(600 - local_t * 1.1))
    mm, ss = divmod(rem_sec, 60)
    f = load_impact_font(26)
    d.text((x0 + 46, y0 + 13), f"{mm:02d}:{ss:02d} MIN", font=f, fill=(255, 255, 255, int(255 * p)))
    frame.alpha_composite(overlay)


def draw_darkstore_metrics(frame: Image.Image, local_t: float):
    chips = [
        ("2 KM RADIUS", (56, 189, 248), 0.35),
        ("900+ HUBS", (192, 132, 252), 0.95),
        ("< 10 MIN", (250, 204, 21), 1.55),
    ]
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    f = load_font(21, bold=True)
    y = 28
    x_right = W - 36
    for idx, (label, color, delay) in enumerate(chips):
        p = ease_out_cubic((local_t - delay) / 0.35)
        if p <= 0.01:
            continue
        bbox = d.textbbox((0, 0), label, font=f)
        tw = bbox[2] - bbox[0]
        bw = tw + 36
        bh = 44
        bx0 = x_right - bw
        by0 = y + idx * 56 + int((1.0 - p) * 18)
        draw_rounded_box(
            d,
            [bx0, by0, bx0 + bw, by0 + bh],
            radius=10,
            fill=(15, 23, 42, int(230 * p)),
            outline=(*color, int(245 * p)),
            width=2,
        )
        d.text((bx0 + 18, by0 + 8), label, font=f, fill=(*color, int(255 * p)))
    frame.alpha_composite(overlay)


def draw_valuation_chart(frame: Image.Image, chart_data: dict, local_t: float):
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    # Panel geometry (right two-thirds of frame, leaving Aarav visible on left)
    px0, py0, px1, py1 = 500, 62, 1236, 530
    panel_p = ease_out_cubic(local_t / 0.45)

    draw_rounded_box(
        d,
        [px0, py0, px1, py1],
        radius=20,
        fill=(10, 15, 30, int(225 * panel_p)),
        outline=(250, 204, 21, int(210 * panel_p)),
        width=3,
    )

    title_f = load_impact_font(26)
    sub_f = load_font(17, bold=False)
    axis_f = load_font(18, bold=True)
    val_f = load_impact_font(22)

    d.text((px0 + 28, py0 + 20), chart_data["title"], font=title_f, fill=(255, 255, 255, int(255 * panel_p)))
    d.text((px0 + 28, py0 + 54), chart_data["subtitle"], font=sub_f, fill=(148, 163, 184, int(255 * panel_p)))

    # Plot area
    gx0, gy0, gx1, gy1 = px0 + 62, py0 + 115, px1 - 48, py1 - 66
    gw = gx1 - gx0
    gh = gy1 - gy0

    # Horizontal grid lines
    for i in range(5):
        gy = gy1 - int(gh * i / 4.0)
        d.line([(gx0, gy), (gx1, gy)], fill=(51, 65, 85, int(140 * panel_p)), width=1)

    points = chart_data["points"]
    max_val = 5.4
    coords = []
    for i, pt in enumerate(points):
        cx = gx0 + int(gw * (i + 0.5) / len(points))
        cy = gy1 - int(gh * (pt["value"] / max_val))
        coords.append((cx, cy, pt))

    # Draw bars & progressive line
    chart_prog = ease_out_cubic((local_t - 0.35) / 2.6)
    n_seg = len(coords) - 1
    seg_pos = chart_prog * n_seg

    # Animated bars first
    bar_w = 72
    for i, (cx, cy, pt) in enumerate(coords):
        bar_p = ease_out_cubic((local_t - (0.35 + i * 0.55)) / 0.55)
        if bar_p <= 0.01:
            continue
        cur_y = int(gy1 - (gy1 - cy) * bar_p)
        bar_color = (250, 204, 21, 185) if i == len(coords) - 1 else (56, 189, 248, 140)
        outline_c = (254, 240, 138, 255) if i == len(coords) - 1 else (125, 211, 252, 230)
        draw_rounded_box(
            d,
            [cx - bar_w // 2, cur_y, cx + bar_w // 2, gy1],
            radius=8,
            fill=bar_color,
            outline=outline_c,
            width=2,
        )
        # Year label
        yb = d.textbbox((0, 0), pt["year"], font=axis_f)
        d.text((cx - (yb[2] - yb[0]) // 2, gy1 + 14), pt["year"], font=axis_f, fill=(203, 213, 225, 255))

        # Value label above bar
        if bar_p > 0.65:
            la = int(255 * min(1.0, (bar_p - 0.65) / 0.35))
            lb = d.textbbox((0, 0), pt["label"], font=val_f)
            l_col = (250, 204, 21, la) if i == len(coords) - 1 else (255, 255, 255, la)
            d.text((cx - (lb[2] - lb[0]) // 2, cur_y - 46), pt["label"], font=val_f, fill=l_col)

    # Animated connecting line
    if chart_prog > 0.01:
        line_pts = [(coords[0][0], coords[0][1])]
        for s in range(n_seg):
            if seg_pos >= s + 1:
                line_pts.append((coords[s + 1][0], coords[s + 1][1]))
            elif seg_pos > s:
                frac = seg_pos - s
                nx = int(coords[s][0] + (coords[s + 1][0] - coords[s][0]) * frac)
                ny = int(coords[s][1] + (coords[s + 1][1] - coords[s][1]) * frac)
                line_pts.append((nx, ny))
                break
        if len(line_pts) >= 2:
            d.line(line_pts, fill=(249, 115, 22, 255), width=6, joint="curve")
            for lx, ly in line_pts:
                d.ellipse([lx - 8, ly - 8, lx + 8, ly + 8], fill=(250, 204, 21, 255), outline=(15, 23, 42, 255), width=3)

    # Live counter top-right of chart panel
    cur_val = 0.2 + 4.8 * chart_prog
    counter_txt = f"${cur_val:.1f}B" if cur_val >= 1.0 else f"${int(cur_val * 1000)}M"
    cnt_f = load_impact_font(34)
    cb = d.textbbox((0, 0), counter_txt, font=cnt_f)
    d.text((px1 - 28 - (cb[2] - cb[0]), py0 + 20), counter_txt, font=cnt_f, fill=(250, 204, 21, int(255 * panel_p)))

    # Comic stamp pop-in when reaching $5.0B
    stamp_p = ease_out_cubic((local_t - 2.75) / 0.35)
    if stamp_p > 0.02:
        st_f = load_impact_font(22)
        st_txt = "25x GROWTH IN 3 YEARS!"
        sb = d.textbbox((0, 0), st_txt, font=st_f)
        sw = sb[2] - sb[0] + 34
        sh = 44
        sx0 = px0 + 36
        sy0 = py0 + 110 - int((1.0 - stamp_p) * 18)
        draw_rounded_box(
            d,
            [sx0, sy0, sx0 + sw, sy0 + sh],
            radius=10,
            fill=(250, 204, 21, int(250 * stamp_p)),
            outline=(15, 23, 42, int(255 * stamp_p)),
            width=3,
        )
        d.text((sx0 + 17, sy0 + 8), st_txt, font=st_f, fill=(15, 23, 42, int(255 * stamp_p)))

    frame.alpha_composite(overlay)


def draw_dynamic_captions(frame: Image.Image, captions: list, t: float):
    active = None
    for cap in captions:
        if cap["start"] <= t <= cap["end"]:
            active = cap
            break
    if not active:
        return

    words = active["text"].split()
    if not words:
        return

    dur = max(0.2, active["end"] - active["start"])
    rel = max(0.0, min(0.999, (t - active["start"]) / dur))
    active_idx = int(rel * len(words))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    font = load_impact_font(34)

    # Split into at most 2 balanced lines if wide
    space_w = d.textbbox((0, 0), " ", font=font)[2]
    word_widths = [d.textbbox((0, 0), w, font=font)[2] for w in words]
    total_w = sum(word_widths) + space_w * (len(words) - 1)

    lines = []
    if total_w > 1020 and len(words) > 4:
        mid = len(words) // 2
        lines.append((list(range(0, mid)), words[:mid]))
        lines.append((list(range(mid, len(words))), words[mid:]))
    else:
        lines.append((list(range(len(words))), words))

    line_h = 46
    box_h = len(lines) * line_h + 26
    max_lw = 0
    for _, lw in lines:
        lw_px = sum(d.textbbox((0, 0), w, font=font)[2] for w in lw) + space_w * (len(lw) - 1)
        max_lw = max(max_lw, lw_px)

    box_w = min(W - 80, max_lw + 56)
    bx0 = (W - box_w) // 2
    by0 = H - box_h - 32

    draw_rounded_box(
        d,
        [bx0, by0, bx0 + box_w, by0 + box_h],
        radius=16,
        fill=(9, 13, 24, 222),
        outline=(250, 204, 21, 175),
        width=2,
    )

    hi_set = set(active.get("highlight_words", []))
    for li, (idxs, lw) in enumerate(lines):
        lw_px = sum(d.textbbox((0, 0), w, font=font)[2] for w in lw) + space_w * (len(lw) - 1)
        cur_x = (W - lw_px) // 2
        cur_y = by0 + 12 + li * line_h
        for wi, w in zip(idxs, lw):
            is_active = wi == active_idx
            is_hi = w in hi_set
            if is_active:
                fill_c = (250, 204, 21, 255)
            elif is_hi:
                fill_c = (253, 224, 71, 255)
            else:
                fill_c = (248, 250, 252, 255)

            # Crisp black comic stroke
            d.text(
                (cur_x, cur_y),
                w,
                font=font,
                fill=fill_c,
                stroke_width=3,
                stroke_fill=(0, 0, 0, 255),
            )
            cur_x += d.textbbox((0, 0), w, font=font)[2] + space_w

    frame.alpha_composite(overlay)


def apply_comic_wipe(prev_img: Image.Image, next_img: Image.Image, prog: float) -> Image.Image:
    p = ease_in_out(prog)
    # Diagonal wipe from left to right
    yy, xx = np.mgrid[0:H, 0:W]
    cutoff = p * (W + 240) - 120
    mask_arr = (xx + yy * 0.25) < cutoff
    stripe = np.abs((xx + yy * 0.25) - cutoff) < 14

    a = np.array(prev_img)
    b = np.array(next_img)
    out = np.where(mask_arr[:, :, None], b, a)
    out[stripe] = [250, 204, 21, 255]
    return Image.fromarray(out, mode="RGBA")


def synthesize_bgm_and_sfx(duration_sec: float, transition_times: list[float], out_wav: Path):
    sr = 44100
    n = int(duration_sec * sr)
    t = np.linspace(0, duration_sec, n, endpoint=False)

    # Warm chill corporate explainer progression (Am9 -> Fmaj7 -> Cmaj7 -> G6)
    chords = [
        [220.0, 261.63, 329.63, 392.0],   # Am7
        [174.61, 220.0, 261.63, 329.63],  # Fmaj7
        [261.63, 329.63, 392.0, 493.88],  # Cmaj7
        [196.0, 246.94, 293.66, 392.0],   # G6
    ]
    bpm = 108.0
    beat_sec = 60.0 / bpm
    bar_sec = beat_sec * 4.0

    sig = np.zeros(n, dtype=np.float64)

    # Soft Rhodes-like pad
    for i, freqs in enumerate(chords):
        for rep in range(3):
            st = (rep * 4 + i) * bar_sec
            en = st + bar_sec
            if st >= duration_sec:
                break
            idx0 = int(st * sr)
            idx1 = min(n, int(en * sr))
            seg_t = t[idx0:idx1] - st
            env = np.minimum(1.0, seg_t / 0.08) * np.exp(-seg_t * 0.55)
            chord_wave = sum(np.sin(2 * np.pi * f * seg_t) * 0.14 for f in freqs)
            # Subtle bass root
            bass = np.sin(2 * np.pi * (freqs[0] / 2.0) * seg_t) * 0.22 * np.exp(-seg_t * 1.2)
            sig[idx0:idx1] += (chord_wave + bass) * env

    # Soft kick & muted shaker pulse
    total_beats = int(duration_sec / beat_sec) + 1
    for b in range(total_beats):
        bt = b * beat_sec
        idx0 = int(bt * sr)
        if idx0 >= n:
            break
        if b % 2 == 0:
            # Warm punchy low kick
            klen = min(int(0.14 * sr), n - idx0)
            kt = np.linspace(0, klen / sr, klen, endpoint=False)
            f_sweep = 110.0 * np.exp(-kt * 26.0) + 46.0
            kick = np.sin(2 * np.pi * np.cumsum(f_sweep) / sr) * np.exp(-kt * 18.0) * 0.34
            sig[idx0 : idx0 + klen] += kick
        else:
            # Gentle snap (band-limited, soft above 3kHz)
            slen = min(int(0.06 * sr), n - idx0)
            st_arr = np.linspace(0, slen / sr, slen, endpoint=False)
            rng = np.random.default_rng(b + 42)
            noise = rng.normal(0, 1, slen)
            # Simple low-pass moving average to avoid harsh highs (>3kHz)
            kernel = np.ones(12) / 12.0
            smooth = np.convolve(noise, kernel, mode="same")
            sig[idx0 : idx0 + slen] += smooth * np.exp(-st_arr * 45.0) * 0.14

    # Soft transition whooshes
    for ti, tt in enumerate(transition_times):
        w_start = max(0.0, tt - 0.18)
        idx0 = int(w_start * sr)
        wlen = min(int(0.36 * sr), n - idx0)
        if wlen <= 0:
            continue
        wt = np.linspace(0, 1.0, wlen)
        rng = np.random.default_rng(900 + ti)
        noise = rng.normal(0, 1, wlen)
        kernel = np.ones(20) / 20.0
        whoosh = np.convolve(noise, kernel, mode="same") * np.sin(np.pi * wt) ** 2 * 0.28
        sig[idx0 : idx0 + wlen] += whoosh

    # Fade in/out
    fade_in = int(0.3 * sr)
    fade_out = int(0.6 * sr)
    sig[:fade_in] *= np.linspace(0, 1, fade_in)
    sig[-fade_out:] *= np.linspace(1, 0, fade_out)

    # Normalize safely
    peak = np.max(np.abs(sig)) + 1e-6
    sig = (sig / peak * 0.55 * 32767).astype(np.int16)

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(sig.tobytes())


def render():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    duration = float(manifest["duration_sec"])
    total_frames = int(duration * FPS)
    scenes = manifest["scenes"]
    captions = manifest["captions"]
    chart_data = manifest["chart_data"]

    # Load source comic images
    scene_imgs = {}
    for sc in scenes:
        img_path = ROOT / sc["image"]
        if not img_path.exists():
            raise FileNotFoundError(f"Missing scene asset: {img_path}")
        scene_imgs[sc["id"]] = Image.open(img_path).convert("RGBA")

    # 1. Build BGM + SFX and mix with Hinglish VO (-14 LUFS)
    bgm_wav = PIPELINE_DIR / "bgm_sfx.wav"
    mixed_audio = PIPELINE_DIR / "mixed_audio.m4a"
    vo_mp3 = PIPELINE_DIR / "voiceover.mp3"
    tempo = float(manifest["audio"]["tempo_multiplier"])
    trans_times = [sc["start_sec"] for sc in scenes[1:]]

    print("[1/3] Synthesizing BGM + transition whooshes...")
    synthesize_bgm_and_sfx(duration, trans_times, bgm_wav)

    print("[2/3] Mixing Hinglish VO + BGM (ducked, -14 LUFS)...")
    ffmpeg_audio_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(vo_mp3),
        "-i",
        str(bgm_wav),
        "-filter_complex",
        (
            f"[0:a]atempo={tempo},apad=whole_dur={duration},volume=1.15[vo];"
            f"[1:a]volume=0.22,highshelf=f=3000:g=-3[bgm];"
            f"[vo][bgm]amix=inputs=2:duration=shortest:dropout_transition=0,"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[outa]"
        ),
        "-map",
        "[outa]",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-t",
        str(duration),
        str(mixed_audio),
    ]
    subprocess.run(ffmpeg_audio_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 2. Stream raw RGBA frames directly into FFmpeg H.264 encoder
    print(f"[3/3] Rendering {total_frames} frames ({W}x{H} @ {FPS}fps) to {OUT_VIDEO.name}...")
    ffmpeg_vid_cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(mixed_audio),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-shortest",
        str(OUT_VIDEO),
    ]
    proc = subprocess.Popen(ffmpeg_vid_cmd, stdin=subprocess.PIPE)

    trans_dur = 0.28
    poster_saved = False

    def render_scene_frame(sc: dict, t_now: float) -> Image.Image:
        sc_dur = max(0.1, sc["end_sec"] - sc["start_sec"])
        local_t = max(0.0, t_now - sc["start_sec"])
        prog = min(1.0, local_t / sc_dur)
        frame = ken_burns_crop(scene_imgs[sc["id"]], prog, sc["motion"])
        draw_top_badge(frame, sc["badge"], local_t)
        if sc["widget"] == "stopwatch_10min":
            draw_stopwatch_widget(frame, local_t)
        elif sc["widget"] == "darkstore_metrics":
            draw_darkstore_metrics(frame, local_t)
        elif sc["widget"] == "animated_valuation_chart":
            draw_valuation_chart(frame, chart_data, local_t)
        return frame

    for fi in range(total_frames):
        t_now = fi / FPS
        # Determine active scene index
        sc_idx = 0
        for idx, sc in enumerate(scenes):
            if sc["start_sec"] <= t_now < sc["end_sec"]:
                sc_idx = idx
                break
        else:
            sc_idx = len(scenes) - 1

        sc = scenes[sc_idx]
        frame = render_scene_frame(sc, t_now)

        # Diagonal comic wipe transition at start of scenes 2 & 3
        if sc_idx > 0 and (t_now - sc["start_sec"]) < trans_dur:
            w_prog = (t_now - sc["start_sec"]) / trans_dur
            prev_frame = render_scene_frame(scenes[sc_idx - 1], t_now)
            frame = apply_comic_wipe(prev_frame, frame, w_prog)

        draw_dynamic_captions(frame, captions, t_now)

        # Save poster thumbnail at ~13.4s (when $5B chart + stamp are visible)
        if not poster_saved and t_now >= 13.4:
            frame.convert("RGB").save(OUT_POSTER, quality=90)
            poster_saved = True

        proc.stdin.write(frame.tobytes())

    proc.stdin.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg exited with code {ret}")
    size_mb = OUT_VIDEO.stat().st_size / (1024 * 1024)
    print(f"DONE! Saved {OUT_VIDEO} ({size_mb:.2f} MB) + poster {OUT_POSTER.name}")


if __name__ == "__main__":
    render()
