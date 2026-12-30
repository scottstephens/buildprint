"""Reading STL files."""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

from .errors import BuildError

Point = tuple[float, float, float]
_VERTEX = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")


@dataclass(frozen=True)
class Mesh:
    vertices: list[Point]
    triangles: list[tuple[int, int, int]]

    @property
    def bounds(self) -> tuple[Point, Point]:
        axes = list(zip(*self.vertices))
        return tuple(map(min, axes)), tuple(map(max, axes))


def read_stl(path: Path) -> Mesh:
    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    try:
        if len(data) == 84 + 50 * count:
            corners = [f[i:i + 3] for f in struct.iter_unpack("<12fH", data[84:]) for i in (3, 6, 9)]
        else:
            corners = [tuple(map(float, m)) for m in _VERTEX.findall(data)]
    except ValueError as e:
        raise BuildError(f"{path} is not a valid STL file: {e}") from e
    if not corners or len(corners) % 3:
        raise BuildError(f"{path} holds no usable triangles")
    index: dict[Point, int] = {}
    ids = [index.setdefault(c, len(index)) for c in corners]
    triangles = [t for t in zip(ids[::3], ids[1::3], ids[2::3]) if len(set(t)) == 3]
    if not triangles:
        raise BuildError(f"{path} holds no usable triangles")
    return Mesh(list(index), triangles)
