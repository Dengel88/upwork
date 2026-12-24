"""
Extracts clean RGBA character cutouts from the Nano Banana character sheet
using flood-fill background matting (preserves white t-shirt & sclera inside ink outlines!)
and composites comic-style 2D backgrounds for Scene 2 (Dark Stores) & Scene 3 (Valuation Chart).
"""

from collections import deque
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SPRITES = ROOT / "pipeline" / "sprites"
SPRITES.mkdir(parents=True, exist_ok=True)


def extract_sprite_floodfill(sheet: Image.Image, box_frac: tuple[float, float, float, float], pad: int = 4) -> Image.Image:
    """Crop region from character sheet and flood-fill remove exterior cream grid background.
    Because comic art has closed dark-ink outlines, flood-fill from edges cleanly removes
    the cream background without touching the white t-shirt or eyes inside the character!
    """
    sw, sh = sheet.size
    x0 = int(sw * box_frac[0])
    y0 = int(sh * box_frac[1])
    x1 = int(sw * box_frac[2])
    y1 = int(sh * box_frac[3])
    crop = sheet.crop((x0, y0, x1, y1)).convert("RGBA")
    arr = np.array(crop)
    h, w, _ = arr.shape
    rgb = arr[:, :, :3].astype(np.int16)

    # Background is warm cream/off-white paper with light grid lines (~225-252 RGB, low saturation)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    sat = max_c - min_c
    is_bg_candidate = (min_c > 192) & (sat < 38)

    visited = np.zeros((h, w), dtype=bool)
    q = deque()

    # Seed from all 4 borders
    for x in range(w):
        for y in (0, h - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                q.append((y, x))

    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and is_bg_candidate[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    # Also remove subtle floor shadow sketch lines near bottom if disconnected? Keep clean alpha
    alpha = np.where(visited, 0, 255).astype(np.uint8)

    # Slight 1px anti-alias feather on boundary
    alpha_img = Image.fromarray(alpha, mode="L").filter(ImageFilter.GaussianBlur(radius=0.6))
    arr[:, :, 3] = np.array(alpha_img)
    out = Image.fromarray(arr, mode="RGBA")

    # Trim transparent margins
    bbox = out.getbbox()
    if bbox:
        out = out.crop(bbox)
    return out


def make_halftone_bg(w: int, h: int, top_rgb, bot_rgb, accent_rgb, draw_map: bool = False) -> Image.Image:
    # Vertical gradient
    y_grad = np.linspace(0, 1, h)[:, None, None]
    top = np.array(top_rgb, dtype=np.float32)
    bot = np.array(bot_rgb, dtype=np.float32)
    bg = (top * (1 - y_grad) + bot * y_grad).astype(np.uint8)
    bg = np.broadcast_to(bg, (h, w, 3)).copy()
    img = Image.fromarray(bg, mode="RGB").convert("RGBA")

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    # Subtle comic halftone / grid
    for gx in range(0, w, 40):
        d.line([(gx, 0), (gx, h)], fill=(*accent_rgb, 20), width=1)
    for gy in range(0, h, 40):
        d.line([(0, gy), (w, gy)], fill=(*accent_rgb, 20), width=1)

    if draw_map:
        # Stylized Mumbai dark-store hyper-local radar map + comic speed lines
        hubs = [
            (460, 250, 105, "BANDRA • 8m"),
            (720, 360, 135, "ANDHERI • 7m"),
            (980, 225, 115, "POWAI • 9m"),
            (1035, 455, 100, "WORLI • 6m"),
        ]
        # Connecting delivery routes
        routes = [(0, 1), (1, 2), (1, 3), (2, 3), (0, 3)]
        for a, b in routes:
            d.line([(hubs[a][0], hubs[a][1]), (hubs[b][0], hubs[b][1])], fill=(250, 204, 21, 110), width=4)
        from PIL import ImageFont
        try:
            lbl_font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 18)
        except Exception:
            lbl_font = ImageFont.load_default()
        for hx, hy, rad, hname in hubs:
            d.ellipse([hx - rad, hy - rad, hx + rad, hy + rad], fill=(168, 85, 247, 36), outline=(192, 132, 252, 165), width=3)
            d.ellipse([hx - rad // 2, hy - rad // 2, hx + rad // 2, hy + rad // 2], outline=(250, 204, 21, 120), width=2)
            d.ellipse([hx - 11, hy - 11, hx + 11, hy + 11], fill=(250, 204, 21, 245), outline=(15, 23, 42, 255), width=3)
            bb = d.textbbox((0, 0), hname, font=lbl_font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            lx, ly = hx - tw // 2, hy + 18
            d.rounded_rectangle([lx - 10, ly - 4, lx + tw + 10, ly + th + 6], radius=6, fill=(15, 23, 42, 215), outline=(250, 204, 21, 180), width=1)
            d.text((lx, ly - 1), hname, font=lbl_font, fill=(248, 250, 252, 255))

        # Comic speed-lines radiating from bottom-left
        for angle_deg in range(-18, 42, 6):
            rad_a = np.deg2rad(angle_deg)
            x1 = int(1280 * np.cos(rad_a))
            y1 = int(680 - 1280 * np.sin(rad_a))
            d.line([(0, 680), (x1, y1)], fill=(255, 255, 255, 18), width=3)
    else:
        # Warm spotlight radial glow behind Aarav on the left third
        yy, xx = np.mgrid[0:h, 0:w]
        dist = np.sqrt(((xx - 250) / 360.0) ** 2 + ((yy - 360) / 420.0) ** 2)
        glow = np.clip(1.0 - dist, 0, 1) ** 2
        glow_arr = np.zeros((h, w, 4), dtype=np.uint8)
        glow_arr[:, :, 0] = 250
        glow_arr[:, :, 1] = 204
        glow_arr[:, :, 2] = 21
        glow_arr[:, :, 3] = (glow * 70).astype(np.uint8)
        img.alpha_composite(Image.fromarray(glow_arr, mode="RGBA"))

    img.alpha_composite(overlay)
    return img


def build_assets():
    sheet_path = ASSETS / "character_sheet.jpg"
    sheet = Image.open(sheet_path).convert("RGBA")

    # Exact fractional bounding boxes for the 6 elements in character_sheet.jpg:
    # 3 full-body poses (left, center-left pointing, center-right celebrating) + 3 right-column heads
    sprites = {
        "aarav_neutral": (0.04, 0.08, 0.23, 0.86),
        "aarav_pointing": (0.25, 0.08, 0.50, 0.86),
        "aarav_celebrating": (0.50, 0.06, 0.74, 0.86),
        "aarav_shocked": (0.76, 0.35, 0.96, 0.65),
        "aarav_grin": (0.76, 0.67, 0.96, 0.97),
    }

    extracted = {}
    for name, box in sprites.items():
        sp = extract_sprite_floodfill(sheet, box)
        out_p = SPRITES / f"{name}.png"
        sp.save(out_p)
        extracted[name] = sp
        print(f"Extracted {name}: {sp.size}")

    # Build Scene 2: Dark Store Hyper-Local Map + Aarav Celebrating on left-center
    s2 = make_halftone_bg(1280, 720, (24, 16, 56), (12, 34, 62), (192, 132, 252), draw_map=True)
    cel = extracted["aarav_celebrating"]
    scale = 640 / cel.height
    cel_r = cel.resize((int(cel.width * scale), int(cel.height * scale)), Image.Resampling.LANCZOS)
    s2.alpha_composite(cel_r, (70, 95))
    s2.convert("RGB").save(ASSETS / "scene2_darkstore.jpg", quality=93)

    # Build Scene 3: Dark Navy Presentation Board + Aarav Pointing Right on left third
    s3 = make_halftone_bg(1280, 720, (15, 23, 42), (7, 11, 24), (56, 189, 248), draw_map=False)
    pnt = extracted["aarav_pointing"]
    scale3 = 650 / pnt.height
    pnt_r = pnt.resize((int(pnt.width * scale3), int(pnt.height * scale3)), Image.Resampling.LANCZOS)
    s3.alpha_composite(pnt_r, (35, 95))
    s3.convert("RGB").save(ASSETS / "scene3_chart_bg.jpg", quality=93)

    print("Saved scene2_darkstore.jpg and scene3_chart_bg.jpg successfully!")


if __name__ == "__main__":
    build_assets()
