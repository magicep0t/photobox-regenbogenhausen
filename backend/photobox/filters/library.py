"""The filters on disk: one folder per filter with filter.json and pictures.

They live in ``frontend/filters/<id>/`` so the touch UI can load the same
pictures that the backend paints into the photo. How to draw or replace them
is described in frontend/filters/README-Filter.md.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\.png$")
# what a picture is attached to, and the size of its drawing template
TEMPLATES = {"head": (1200, 1400), "body": (2000, 2600), "limb": (400, 1000), "hand": (1000, 1000)}
WHEN = ("always", "close", "full")


@dataclass(frozen=True)
class Sprite:
    file: str
    anchor: str  # key of TEMPLATES
    when: str = "always"  # "close": only the face is visible, "full": the body too
    joints: tuple[str, ...] = ()  # limb: from joint, to joint; hand: one joint
    flip: bool = False  # mirror the picture


@dataclass(frozen=True)
class Filter:
    id: str
    name: dict[str, str]  # language → text
    order: int
    sprites: tuple[Sprite, ...]  # painted in this order, the first one is at the back
    directory: Path


def _sprite(directory: Path, data: dict) -> Sprite:
    from .detect import JOINTS

    sprite = Sprite(**{**data, "joints": tuple(data.get("joints", ()))})
    if sprite.anchor not in TEMPLATES or sprite.when not in WHEN:
        raise ValueError(f"{sprite.file}: unknown anchor or when")
    if len(sprite.joints) != {"limb": 2, "hand": 1}.get(sprite.anchor, 0):
        raise ValueError(f"{sprite.file}: a limb needs two joints, a hand one, the others none")
    if not set(sprite.joints) <= set(JOINTS):
        raise ValueError(f"{sprite.file}: unknown joint")
    if not FILE_RE.match(sprite.file) or not (directory / sprite.file).is_file():
        raise ValueError(f"{sprite.file}: no such picture")
    return sprite


def load_filter(directory: Path) -> Filter:
    data = json.loads((directory / "filter.json").read_text(encoding="utf-8"))
    sprites = tuple(_sprite(directory, s) for s in data["sprites"])
    return Filter(directory.name, data["name"], data.get("order", 100), sprites, directory)


def load_filters(directory: Path) -> dict[str, Filter]:
    """All filters, in menu order. A broken one is logged and left out."""
    filters = []
    for path in directory.glob("*/filter.json"):
        if not ID_RE.match(path.parent.name):
            continue
        try:
            filters.append(load_filter(path.parent))
        except (OSError, ValueError, KeyError, TypeError) as err:
            log.error("Filter %s ignored: %s", path.parent.name, err)
    return {f.id: f for f in sorted(filters, key=lambda f: (f.order, f.id))}
