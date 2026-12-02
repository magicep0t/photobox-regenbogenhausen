"""Where does each picture of a filter go? Same answer for live view and photo.

Every sprite is drawn on a template (see TEMPLATES and frontend/filters/README-Filter.md)
in which the eyes, shoulders or joints have fixed places. This module computes
the affine matrix that moves those places onto the real person:

    x = a * u + c * v + e        (u, v) = point on the template
    y = b * u + d * v + f        (x, y) = pixel in the picture
"""

from __future__ import annotations

import math

from .detect import Person, Point
from .library import TEMPLATES, Filter, Sprite

Matrix = tuple[float, float, float, float, float, float]

# reference places on the templates
HEAD_EYES = (600, 600)  # middle between the eyes
HEAD_FACE = 400  # height of the face, chin to forehead
HEAD_MOUTH = 150  # mouth below the eyes
# Everybody's face stays visible: only the own head costume may paint inside this
# ellipse (center x, y, radius x, y on the head template), same numbers in app.js.
FACE_WINDOW = (600, 640, 165, 205)
BODY_SHOULDERS = (1000, 500)  # middle between the shoulder joints
BODY_WIDTH = 480  # distance of the shoulder joints
BODY_TORSO = 620  # shoulders to hips
LIMB_FROM = (200, 200)
LIMB_LENGTH = 600  # straight down to (200, 800)
HAND = (500, 500)  # the joint; always upright

MAX_LEAN = math.radians(25)  # hips that are only guessed may be far off


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _matrix(origin: Point, at: Point, x_axis: Point, y_axis: Point) -> Matrix:
    """Template point ``origin`` goes to ``at``; the axes are one template unit in pixels."""
    (a, b), (c, d) = x_axis, y_axis
    return (a, b, c, d, at[0] - a * origin[0] - c * origin[1], at[1] - b * origin[0] - d * origin[1])


def head_matrix(p: Person) -> Matrix:
    angle = math.radians(p.angle)
    cos, sin = math.cos(angle), math.sin(angle)
    eyes = ((p.eye_l[0] + p.eye_r[0]) / 2, (p.eye_l[1] + p.eye_r[1]) / 2)
    sx = p.size / HEAD_FACE
    # looking up or down changes the distance from eyes to mouth
    mouth = (p.mouth[1] - eyes[1]) * cos - (p.mouth[0] - eyes[0]) * sin
    sy = _clamp(mouth / HEAD_MOUTH, 0.85 * sx, 1.15 * sx)
    return _matrix(HEAD_EYES, eyes, (cos * sx, sin * sx), (-sin * sy, cos * sy))


def face_outline(m: Matrix, points: int = 48) -> list[Point]:
    """The face window of a person with this head matrix, as a polygon in the picture."""
    a, b, c, d, e, f = m
    cx, cy, rx, ry = FACE_WINDOW
    result = []
    for i in range(points):
        t = 2 * math.pi * i / points
        u, v = cx + rx * math.cos(t), cy + ry * math.sin(t)
        result.append((a * u + c * v + e, b * u + d * v + f))
    return result


def body_scale(p: Person) -> float:
    """Size of one body template unit in pixels; turned sideways, the shoulders say little."""
    l, r = p.joints["shoulder_l"], p.joints["shoulder_r"]
    return _clamp(math.hypot(r[0] - l[0], r[1] - l[1]), 1.6 * p.size, 2.6 * p.size) / BODY_WIDTH


def body_matrix(p: Person) -> Matrix:
    l, r = sorted((p.joints["shoulder_l"], p.joints["shoulder_r"]))
    middle = ((l[0] + r[0]) / 2, (l[1] + r[1]) / 2)
    s = body_scale(p)
    width = math.hypot(r[0] - l[0], r[1] - l[1])
    # tilt of the shoulders, as far as they are wide enough to tell
    angle = _clamp(math.atan2(r[1] - l[1], r[0] - l[0]), -0.6, 0.6) if width > p.size else 0.0
    x_axis = (math.cos(angle) * s, math.sin(angle) * s)
    y_axis = (-math.sin(angle) * s, math.cos(angle) * s)
    if "hip_l" in p.joints and "hip_r" in p.joints:
        hl, hr = p.joints["hip_l"], p.joints["hip_r"]
        down = ((hl[0] + hr[0]) / 2 - middle[0], (hl[1] + hr[1]) / 2 - middle[1])
        length = math.hypot(*down)
        if down[1] > 0.5 * length > 0:  # more or less upright
            sy = _clamp(length / BODY_TORSO, 0.75 * s, 1.35 * s)
            lean = _clamp(math.atan2(down[0], down[1]), -MAX_LEAN, MAX_LEAN)
            y_axis = (math.sin(lean) * sy, math.cos(lean) * sy)
    return _matrix(BODY_SHOULDERS, middle, x_axis, y_axis)


def limb_matrix(p: Person, sprite: Sprite) -> Matrix | None:
    start, end = (p.joints.get(j) for j in sprite.joints)
    if start is None or end is None:
        return None
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1:
        return None
    s = body_scale(p)  # thickness
    sy = max(length / LIMB_LENGTH, 0.4 * s)  # pointing at the camera: keep a little length
    ux, uy = dx / length, dy / length
    return _matrix(LIMB_FROM, start, (uy * s, -ux * s), (ux * sy, uy * sy))


def hand_matrix(p: Person, sprite: Sprite) -> Matrix | None:
    at = p.joints.get(sprite.joints[0])
    s = body_scale(p)
    return _matrix(HAND, at, (s, 0.0), (0.0, s)) if at else None


def is_full(p: Person, width: int, height: int) -> bool:
    """Whole-body costume? Not if the face fills the picture or the shoulders are outside."""
    if not p.full or p.size > 0.42 * height:
        return False
    l, r = p.joints["shoulder_l"], p.joints["shoulder_r"]
    return (l[1] + r[1]) / 2 < height and max(l[0], r[0]) > 0 and min(l[0], r[0]) < width


def place(filt: Filter, people: list[Person], width: int, height: int) -> list[tuple[int, int, Matrix]]:
    """(index of the person, index of the sprite, matrix) in painting order."""
    result = []
    for i, p in enumerate(people):
        full = is_full(p, width, height)
        for j, sprite in enumerate(filt.sprites):
            if sprite.when == ("close" if full else "full") or (sprite.anchor != "head" and not full):
                continue
            if sprite.anchor == "head":
                m = head_matrix(p)
            elif sprite.anchor == "body":
                m = body_matrix(p)
            else:
                m = (limb_matrix if sprite.anchor == "limb" else hand_matrix)(p, sprite)
                if m is None:
                    continue
            if sprite.flip:  # mirror on the template first
                a, b, c, d, e, f = m
                w = TEMPLATES[sprite.anchor][0]
                m = (-a, -b, c, d, e + a * w, f + b * w)
            result.append((i, j, m))
    return result
