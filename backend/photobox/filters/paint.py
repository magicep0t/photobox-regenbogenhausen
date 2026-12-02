"""Paint a filter into a finished photo (full resolution, with Pillow)."""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path

from PIL import Image, ImageDraw

from .detect import Detector, Point
from .library import TEMPLATES, Filter
from .place import Matrix, face_outline, head_matrix, place

log = logging.getLogger(__name__)

DETECT_SIZE = 1024  # longer side of the copy in which people are searched


def paste(photo: Image.Image, sprite: Image.Image, template_width: int, m: Matrix, keep: list[list[Point]] = []) -> None:  # noqa: B006
    """Draw ``sprite`` with its template matrix, but not inside the polygons ``keep``.

    Only the touched part of the photo is processed.
    """
    unit = template_width / sprite.width  # template units per sprite pixel
    a, b, c, d, e, f = (m[0] * unit, m[1] * unit, m[2] * unit, m[3] * unit, m[4], m[5])
    # shrink a lot in two steps, otherwise thin lines get jagged
    shrink = int(1 / max(math.hypot(a, b), math.hypot(c, d), 1e-6))
    if shrink >= 2:
        sprite = sprite.reduce(shrink)
        a, b, c, d = a * shrink, b * shrink, c * shrink, d * shrink
    w, h = sprite.size
    xs = [a * u + c * v + e for u, v in ((0, 0), (w, 0), (0, h), (w, h))]
    ys = [b * u + d * v + f for u, v in ((0, 0), (w, 0), (0, h), (w, h))]
    x0, y0 = max(0, math.floor(min(xs))), max(0, math.floor(min(ys)))
    x1, y1 = min(photo.width, math.ceil(max(xs))), min(photo.height, math.ceil(max(ys)))
    det = a * d - b * c
    if x1 <= x0 or y1 <= y0 or abs(det) < 1e-9:
        return
    # Pillow wants the way back: photo pixel → sprite pixel
    ox, oy = x0 - e, y0 - f
    inverse = (d / det, -c / det, (d * ox - c * oy) / det, -b / det, a / det, (a * oy - b * ox) / det)
    part = sprite.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE, inverse, Image.Resampling.BILINEAR)
    mask = part.getchannel("A")
    draw = ImageDraw.Draw(mask)
    for outline in keep:
        draw.polygon([(x - x0, y - y0) for x, y in outline], fill=0)
    photo.paste(part, (x0, y0), mask)


def paint(photo: Image.Image, filt: Filter, detector: Detector) -> int:
    """Paint the costume on everybody in the photo; returns the number of people."""
    small = photo.copy() if max(photo.size) <= DETECT_SIZE else photo.resize(
        (round(photo.width * DETECT_SIZE / max(photo.size)), round(photo.height * DETECT_SIZE / max(photo.size))),
        Image.Resampling.BILINEAR,
        reducing_gap=1.5,
    )
    people = detector.detect(small)
    scale = photo.width / small.width
    sprites: dict[str, Image.Image] = {}
    faces = [face_outline(tuple(v * scale for v in head_matrix(p))) for p in people]
    for i, j, m in place(filt, people, *small.size):
        sprite = filt.sprites[j]
        if sprite.file not in sprites:
            with Image.open(filt.directory / sprite.file) as img:
                sprites[sprite.file] = img.convert("RGBA")
        keep = [f for k, f in enumerate(faces) if k != i or sprite.anchor != "head"]
        paste(photo, sprites[sprite.file], TEMPLATES[sprite.anchor][0], tuple(v * scale for v in m), keep)
    return len(people)


def paint_file(source: Path, target: Path, filt: Filter, detector: Detector, quality: int) -> int:
    """Read a JPEG, paint, write it to ``target`` (keeps the camera's EXIF data)."""
    t0 = time.monotonic()
    with Image.open(source) as img:
        exif = img.info.get("exif")
        photo = img.convert("RGB")
    count = paint(photo, filt, detector)
    photo.save(target, "JPEG", quality=quality, **({"exif": exif} if exif else {}))
    log.info("Filter %s: %d people, %.1f s", filt.id, count, time.monotonic() - t0)
    return count
