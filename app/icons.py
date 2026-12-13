"""Optional operator-supplied device artwork.

UniMapper ships no vendor trademarks. Operators can drop SVG/PNG/WebP files
into ``ICONS_DIR`` and they are embedded into the exported ``.drawio`` and the
SVG preview. Files are matched by model code first, then by device family, so a
single ``switch.svg`` can stand in for every switch while ``UDMPRO.svg`` wins
for that exact model.

Everything stays local: the files are read from disk and encoded as data URIs,
never uploaded anywhere.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.models import Graph, Node

logger = logging.getLogger("unimapper.icons")

# Mime types, in preference order when two files share a stem.
_SUPPORTED = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_EXTENSION_PRIORITY = {ext: rank for rank, ext in enumerate(_SUPPORTED)}

# Device kinds that can carry artwork. Clients stay as compact cards.
_ICON_KINDS = {"gateway", "switch", "ap", "pdu", "nvr", "other"}

# Extra height gives the artwork a readable band between the label and the
# port strip. Only applied when an icon is actually found.
_MIN_HEIGHTS = {
    "gateway": 100.0,
    "switch": 92.0,
    "pdu": 92.0,
    "nvr": 92.0,
    "other": 76.0,
}

# Layout of the artwork area inside a node, in node-local coordinates.
_ART_BOX = {
    "gateway": (8.0, 30.0, 14.0),
    "switch": (6.0, 28.0, 14.0),
    "pdu": (6.0, 28.0, 14.0),
    "nvr": (6.0, 28.0, 14.0),
    "other": (8.0, 20.0, 10.0),
}


def normalise(value: str) -> str:
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


@dataclass(frozen=True)
class Icon:
    name: str
    mime: str
    data: bytes

    @property
    def href(self) -> str:
        """Data URI for SVG ``<image>`` elements and HTML."""
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"

    @property
    def drawio_uri(self) -> str:
        """Data URI for a draw.io ``image=`` style.

        ``;`` separates style entries, so draw.io stores base64 data URIs
        without the ``;base64`` marker and restores it when rendering.
        """
        return f"data:{self.mime},{base64.b64encode(self.data).decode('ascii')}"

    @property
    def size_kb(self) -> float:
        return len(self.data) / 1024


class IconPack:
    """Resolve model/family names against a local directory of images."""

    def __init__(self, directory: Path, max_bytes: int = 2 * 1024 * 1024) -> None:
        self.directory = Path(directory)
        self.max_bytes = max(1, int(max_bytes))
        self._index: dict[str, Path] | None = None
        self._stamp: tuple[int, int] | None = None
        self._cache: dict[Path, tuple[tuple[int, int], Icon]] = {}

    def _refresh(self) -> dict[str, Path]:
        stamp = self._directory_stamp()
        if self._index is not None and stamp == self._stamp:
            return self._index
        index: dict[str, Path] = {}
        self._stamp = stamp
        if not self.directory.is_dir():
            self._index = index
            return index
        try:
            entries = [
                entry
                for entry in self.directory.iterdir()
                if entry.is_file() and entry.suffix.lower() in _SUPPORTED
            ]
        except OSError as exc:
            logger.warning("Could not read ICONS_DIR %s: %s", self.directory, exc)
            self._index = index
            return index
        entries.sort(key=lambda entry: (_EXTENSION_PRIORITY[entry.suffix.lower()], entry.name.lower()))
        for entry in entries:
            key = normalise(entry.stem)
            if key:
                index.setdefault(key, entry)
        self._index = index
        return index

    def _directory_stamp(self) -> tuple[int, int]:
        try:
            stat = self.directory.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return 0, 0

    def count(self) -> int:
        return len(self._refresh())

    def resolve(self, node: Node) -> Optional[Icon]:
        index = self._refresh()
        if not index:
            return None
        meta = node.meta or {}
        candidates = [
            normalise(meta.get("model", "")),
            normalise(meta.get("model_name", "")),
            normalise(node.label),
            normalise(node.kind),
            normalise(meta.get("family", "")),
        ]
        for key in candidates:
            path = index.get(key) if key else None
            if path:
                return self._load(path)
        return None

    def _load(self, path: Path) -> Optional[Icon]:
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return None
        cached = self._cache.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        if stat.st_size > self.max_bytes:
            logger.warning(
                "Ignoring icon %s: %.1f KB exceeds ICON_MAX_KB (%d KB)",
                path.name,
                stat.st_size / 1024,
                self.max_bytes // 1024,
            )
            return None
        try:
            data = path.read_bytes()
        except OSError as exc:
            logger.warning("Could not read icon %s: %s", path.name, exc)
            return None
        icon = Icon(name=path.name, mime=_SUPPORTED[path.suffix.lower()], data=data)
        self._cache[path] = (stamp, icon)
        return icon


def art_box(node: Node) -> tuple[float, float, float, float]:
    """Artwork rectangle relative to the node's top-left corner."""
    if node.kind == "ap":
        pad = 3.0
        return pad, pad, max(1.0, node.width - 2 * pad), max(1.0, node.height - 2 * pad)
    pad_x, top, bottom = _ART_BOX.get(node.kind, (8.0, 20.0, 10.0))
    return (
        pad_x,
        top,
        max(1.0, node.width - 2 * pad_x),
        max(1.0, node.height - top - bottom),
    )


def has_icon(node: Node) -> bool:
    return node.meta.get("icon") is not None


def decorate(graph: Graph, pack: Optional[IconPack]) -> Graph:
    """Attach resolved icons and grow cards so the artwork is legible.

    Runs before layout, so the taller cards get laid out without collisions.
    """
    if pack is None:
        return graph
    for node in graph.nodes:
        if node.kind not in _ICON_KINDS:
            continue
        icon = pack.resolve(node)
        if icon is None:
            continue
        node.meta["icon"] = icon
        node.meta["icon_name"] = icon.name
        node.height = max(node.height, _MIN_HEIGHTS.get(node.kind, node.height))
    return graph
