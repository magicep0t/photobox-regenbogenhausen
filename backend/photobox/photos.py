"""Photo storage on disk: naming, listing and safe lookup."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

NAME_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}\.jpg$")


THUMB_SIZE = (480, 480)
# lives next to the photos directory, so it survives deleting all photos
STATS_FILE = "photo-stats.json"
TRASH_DIR = "Papierkorb"  # inside the photos directory; photos deleted on the touchscreen end up here


@dataclass(frozen=True)
class Photo:
    name: str
    taken_at: datetime

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "url": f"/photos/{self.name}",
            "thumb_url": f"/thumbs/{self.name}",
            "taken_at": self.taken_at.isoformat(),
        }


class PhotoStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.thumbs_dir = directory / ".thumbs"
        self.originals_dir = directory / ".originals"  # photos without their filter, not in the gallery
        self.trash_dir = directory / TRASH_DIR
        self.stats_file = directory.parent / STATS_FILE

    def thumb(self, name: str) -> Path | None:
        """Return the thumbnail for photo ``name``, creating it on first use."""
        photo = self.get(name)
        if photo is None:
            return None
        thumb = self.thumbs_dir / name
        if not thumb.is_file():
            from PIL import Image  # local import: only needed when thumbnails are generated

            self.thumbs_dir.mkdir(exist_ok=True)
            tmp = thumb.with_name(f".{name}.tmp")
            with Image.open(photo) as img:
                img.draft("RGB", THUMB_SIZE)  # fast JPEG downscale while decoding
                img.thumbnail(THUMB_SIZE)
                img.save(tmp, "JPEG", quality=80)
            tmp.replace(thumb)
        return thumb

    def new_path(self) -> Path:
        name = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}.jpg"
        return self.directory / name

    def get(self, name: str) -> Path | None:
        """Return the path for ``name`` if it is a valid, existing photo; never escapes the directory."""
        if not NAME_RE.match(name):
            return None
        path = self.directory / name
        return path if path.is_file() else None

    def trash(self, names: list[str]) -> int:
        """Take photos out of the gallery; the files stay in the trash folder. Returns how many."""
        moved = 0
        for name in names:
            path = self.get(name)
            if path is None:
                continue  # already gone
            self.trash_dir.mkdir(mode=0o750, exist_ok=True)
            path.replace(self.trash_dir / name)
            (self.thumbs_dir / name).unlink(missing_ok=True)
            moved += 1
        return moved

    @staticmethod
    def photo(path: Path) -> Photo:
        return Photo(path.name, datetime.strptime(path.name[:15], "%Y%m%d-%H%M%S"))

    def list(self, limit: int | None = None) -> list[Photo]:
        files = sorted((p for p in self.directory.glob("*.jpg") if NAME_RE.match(p.name)), reverse=True)
        if limit is not None:
            files = files[:limit]
        return [self.photo(p) for p in files]

    def count(self) -> int:
        return sum(1 for p in self.directory.glob("*.jpg") if NAME_RE.match(p.name))

    def count_since(self, seconds: float) -> int:
        """Photos taken in the last ``seconds`` (by file time)."""
        cutoff = time.time() - seconds
        count = 0
        for p in self.directory.glob("*.jpg"):
            try:
                if NAME_RE.match(p.name) and p.stat().st_mtime >= cutoff:
                    count += 1
            except OSError:
                pass  # deleted meanwhile
        return count

    # ---- all photos ever taken (a counter, since photos get deleted after a party)

    def _read_taken(self) -> int | None:
        try:
            return int(json.loads(self.stats_file.read_text())["taken"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def taken_total(self) -> int:
        taken = self._read_taken()
        return self.count() if taken is None else taken

    def record_taken(self) -> None:
        """Count one more photo; call after the photo is saved."""
        taken = self._read_taken()
        # no counter yet: start with the photos on disk (which include the new one)
        taken = self.count() if taken is None else taken + 1
        tmp = self.stats_file.with_name(f".{STATS_FILE}.tmp")
        tmp.write_text(json.dumps({"taken": taken}) + "\n")
        os.replace(tmp, self.stats_file)
