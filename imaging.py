"""Straightens photos and draws the red pen."""
import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pillow_heif import register_heif_opener

from grading import CORRECT, SKIP, WRONG, score

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 120_000_000
RED = (217, 18, 26)
HERE = Path(__file__).parent
MARKER, FALLBACK = str(HERE / "marker.ttf"), str(HERE / "fallback.ttf")
# Characters the marker font can draw; anything else (such as √) uses the fallback.
MARKER_CHARS = set('!"#$%&\'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~\xa0¡¢£¤¥¦§¨©ª«¬\xad®¯°±²³´µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖ×ØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿıŒœ')


# ---------- Preparing a photo ----------

def fitted(w, h, longest=2400):
    """Large enough to read small handwriting, small enough to upload quickly."""
    k = min(1, longest / max(w, h))
    return max(round(w * k), 1), max(round(h * k), 1)


def _find_page(rgb):
    """Corners of the sheet of paper, or None if no clear page is found."""
    h, w = rgb.shape[:2]
    k = 700 / max(h, w)
    small = cv2.resize(rgb, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (7, 7), 0)
    _, bright = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    edges = cv2.dilate(cv2.Canny(gray, 40, 120), np.ones((3, 3), np.uint8))
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    area, best = small.shape[0] * small.shape[1], None
    for mask in (bright, edges):
        for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            hull = cv2.convexHull(c)
            quad = cv2.approxPolyDP(hull, 0.03 * cv2.arcLength(hull, True), True)
            size = cv2.contourArea(quad)
            # Must be most of the photo, but not simply the photo's own border.
            if len(quad) == 4 and 0.3 * area < size < 0.97 * area and size > (best[0] if best else 0):
                best = (size, quad.reshape(4, 2) / k)
        if best:
            break
    if not best:
        return None
    pts = best[1]
    s, d = pts.sum(1), pts[:, 0] - pts[:, 1]
    corners = np.float32([pts[s.argmin()], pts[d.argmax()], pts[s.argmax()], pts[d.argmin()]])
    if len(np.unique(corners, axis=0)) < 4:
        return None
    # If the page runs to the photo's edges, its true corners can't be seen, and
    # flattening from a guess would tilt it. It's already close-up, so leave it.
    near = [x < w * 0.03 or x > w * 0.97 or y < h * 0.03 or y > h * 0.97 for x, y in corners]
    return None if sum(near) >= 2 else corners


def prepare(data, straighten=True):
    """Photo bytes in; upright, flattened, right-sized page out."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if straighten:
        rgb = np.asarray(img)
        q = _find_page(rgb)
        if q is not None:
            w = int(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])))
            h = int(max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1])))
            m = cv2.getPerspectiveTransform(q, np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
            img = Image.fromarray(cv2.warpPerspective(rgb, m, (w, h), flags=cv2.INTER_CUBIC))
    return img.resize(fitted(*img.size), Image.LANCZOS)


def cover_top(img, percent):
    """Black out the top of the page, where the name is, in the copy that gets sent."""
    out = img.copy()
    if percent:
        ImageDraw.Draw(out).rectangle((0, 0, out.width, out.height * percent / 100), fill="black")
    return out


def jpeg(img):
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


# ---------- Red pen ----------

def _font(text, size):
    ok = all(ch.isspace() or ch in MARKER_CHARS for ch in text)
    return ImageFont.truetype(MARKER if ok else FALLBACK, max(int(size if ok else size * 0.85), 8))


def _wrap(draw, text, font, limit):
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if lines[-1] and draw.textlength(trial, font=font) > limit:
            lines.append(word)
        else:
            lines[-1] = trial
    return "\n".join(lines)


def draw_marks(img, problems, final=None, ticks=True, letter=True):
    """final is every problem on the paper; pass it for the first page only."""
    W, H = img.size
    gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
    gw, gh = 400, max(1, 400 * H // W)
    small = cv2.resize(gray, (gw, gh), interpolation=cv2.INTER_AREA)
    # Compare with the local paper brightness so shadows don't count as ink.
    paper = cv2.GaussianBlur(cv2.dilate(small, np.ones((15, 15), np.uint8)), (31, 31), 0)
    ink = cv2.integral((small < paper * 0.8).astype(np.uint8))
    taken = [p["box"] for p in problems]

    def cost(r):
        x0, x1 = max(0, int(r[0] / W * gw)), min(gw, int(np.ceil(r[2] / W * gw)))
        y0, y1 = max(0, int(r[1] / H * gh)), min(gh, int(np.ceil(r[3] / H * gh)))
        if x1 <= x0 or y1 <= y0:
            return 99
        dark = int(ink[y1, x1]) - int(ink[y0, x1]) - int(ink[y1, x0]) + int(ink[y0, x0])
        area = max((r[2] - r[0]) * (r[3] - r[1]), 1)
        over = sum(max(0, min(o[2], r[2]) - max(o[0], r[0])) * max(0, min(o[3], r[3]) - max(o[1], r[1]))
                   for o in taken) / area
        return 10 * dark / ((x1 - x0) * (y1 - y0)) + 8 * over

    out = img.copy()
    if final is not None:
        right, total, percent, grade = score(final)
        grade_text = f"{right}/{total}  {percent}%" + (f"  {grade}" if letter else "")
        grade_font = _font(grade_text, W * 0.042)
        grade_w, m = grade_font.getlength(grade_text) + W * 0.05, W * 0.025
        spot = next(((x, y, x + grade_w, y + W * 0.08) for y in (m, 2 * m)
                     for x in (W - grade_w - m, (W - grade_w) / 2, m)
                     if cost((x, y, x + grade_w, y + W * 0.08)) < 0.04), None)
        if spot:
            taken.append(spot)
    draw = ImageDraw.Draw(out, "RGBA")

    for p in problems:
        b, pad = p["box"], W * 0.007
        if p["verdict"] == SKIP or (p["verdict"] == CORRECT and not ticks):
            continue
        if p["verdict"] == CORRECT:
            s = W * 0.022
            x, y = min(b[2] + s * 0.35, W - s * 1.2), (b[1] + b[3]) / 2
            draw.line([(x, y), (x + s * .35, y + s * .4), (x + s, y - s * .55)], fill=RED,
                      width=max(3, int(W * .0035)), joint="curve")
            continue
        a = (b[0] - pad * 1.6, b[1] - pad, b[2] + pad * 1.6, b[3] + pad)
        if p["verdict"] == WRONG:
            draw.ellipse(a, outline=RED, width=max(3, int(W * .003)))
        if not p["correct"]:
            continue
        size = min(max((b[3] - b[1]) * 0.75, W * 0.032), W * 0.038)
        font = _font(p["correct"], size)
        text = _wrap(draw, p["correct"], font, W * 0.32)
        t = draw.multiline_textbbox((0, 0), text, font=font)
        w, h = t[2] - t[0] + W * 0.012, t[3] - t[1] + W * 0.012
        gap, my = W * 0.012, (a[1] + a[3]) / 2 - h / 2
        below, above, margin = a[3] + gap * .6, a[1] - h - gap * .6, W * 0.008
        options = []
        for rank, (x, y) in enumerate([
            (a[2] + gap, my), (a[2] + gap, a[1] - h * .6), (a[2] + gap, a[3] - h * .4), (a[0], below),
            ((a[0] + a[2] - w) / 2, below), (a[0], above), (a[2] + gap * 4, my), (a[0] - w - gap, my)]):
            x, y = min(max(x, margin), max(W - w - margin, margin)), min(max(y, margin), max(H - h - margin, margin))
            r = (x, y, x + w, y + h)
            options.append((cost(r) + rank * 0.05, r))
        r = min(options)[1]
        taken.append(r)
        draw.rounded_rectangle(r, W * .005, fill=(255, 255, 255, 190))
        draw.multiline_text((r[0] + W * .006 - t[0], r[1] + W * .006 - t[1]), text, font=font, fill=RED)

    if final is not None:
        if not spot:  # No clear space at the top: add a white strip for the grade.
            page = Image.new("RGB", (W, H + int(W * 0.11)), "white")
            page.paste(out, (0, int(W * 0.11)))
            out, draw = page, ImageDraw.Draw(page)
            spot = (W - m - grade_w, W * 0.015, W - m, W * 0.095)
        draw.ellipse(spot, outline=RED, width=max(3, int(W * .0035)))
        draw.text(((spot[0] + spot[2]) / 2, (spot[1] + spot[3]) / 2), grade_text, font=grade_font, fill=RED, anchor="mm")
    return out


def pdf(images):
    out = io.BytesIO()
    pages = [i.convert("RGB") for i in images]
    # Letter width at whatever resolution the page has.
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=pages[0].width / 8.5)
    return out.getvalue()
