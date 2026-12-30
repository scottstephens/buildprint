"""Exporting models with NeoSCAD or OpenSCAD, and finding what a design has tagged."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .errors import BuildError, suggest
from .mesh import Mesh, read_stl

_HERE = Path(__file__).parent
# in the package once it's installed (see pyproject.toml), otherwise in the repository
LIBRARY = next((p for p in (_HERE / "scad/buildprint.scad", _HERE.parents[1] / "scad/buildprint.scad") if p.is_file()), _HERE / "scad/buildprint.scad")
_EMPTY = "top level object is empty"
# With these, OpenSCAD goes on, and leaves out part of the design
_INCOMPLETE = re.compile(r"Can't (?:find|open)|unknown (?:module|function)", re.I)
_TAGS = {  # the colors in buildprint.scad
    "0.125, 0.25, 0.375, 1": "supported", "0.125, 0.25, 0.5, 1": "support_enforcer", "0.125, 0.25, 0.625, 1": "support_blocker",
}
_NODE = re.compile(r'\s*(?:([%#!*]*)(\$?\w+)\s*\(((?:"(?:\\.|[^"\\])*"|[^()"]|\([^()]*\))*)\)\s*([{;])|(\}))')
_FILE = re.compile(r'(\bfile\s*=\s*)("(?:\\.|[^"\\])*")')
_KEPT = {"multmatrix", "linear_extrude", "rotate_extrude"}  # they place or shape what is in them
_TRANSPARENT = {"group", "union", "color", "render", "intersection", "difference"}


def find(configured: str | None) -> str:
    names = [configured] if configured else ["neoscad", "openscad"]
    for name in names:
        if found := shutil.which(name):
            return found
    raise BuildError(f"cannot find {' or '.join(names)}. Install it, or set scad.executable in your config")


def version(executable: str) -> str:
    done = subprocess.run([executable, "--version"], capture_output=True, text=True, errors="replace", timeout=60)
    m = re.search(r"\d[\w.]*", done.stdout + done.stderr)
    return m[0] if m else "unknown"


def literal(value: Any) -> str:
    """A value as OpenSCAD writes it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(map(literal, value)) + "]"
    raise BuildError(f"cannot pass {value!r} to OpenSCAD")


def _warnings(log: str) -> list[str]:
    return list(dict.fromkeys(line.strip() for line in log.splitlines() if line.startswith("WARNING:")))


def _run(source: Path, defines: dict, out: Path, executable: str, folder: Path, *options: str) -> tuple[bool, str]:
    """Export a file. Returns whether there was anything in it, and what the program printed."""
    command = [executable, "-o", str(out), *options]
    for name, value in defines.items():
        command += ["-D", f"{name}={literal(value)}"]
    # a buildprint.scad next to the design is found first; this is for designs without one
    paths = [p for p in (os.environ.get("OPENSCADPATH"), str(LIBRARY.parent)) if p]
    done = subprocess.run(
        [*command, str(source)], cwd=folder, env={**os.environ, "OPENSCADPATH": os.pathsep.join(paths)},
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    log = done.stdout + done.stderr
    if missing := [line for line in _warnings(log) if _INCOMPLETE.search(line)]:
        raise BuildError(f"{source.name} is incomplete:\n" + "\n".join(f"  {line}" for line in missing))
    if _EMPTY in log:
        return False, log
    if done.returncode or not out.is_file():
        shown = "".join(f" {k}={literal(v)}" for k, v in defines.items())
        raise BuildError(f"exporting {source.name}{shown} failed:\n{(done.stderr or done.stdout).strip()}")
    return True, log


def export(source: Path, defines: dict, out: Path, executable: str, warnings: list[str] | None = None) -> Mesh:
    """The model. What the program warned about is added to `warnings`."""
    if source.suffix.lower() == ".stl":
        return read_stl(source)
    filled, log = _run(source, defines, out, executable, source.parent, "--export-format", "binstl")
    if warnings is not None:
        warnings += _warnings(log)
    if not filled:
        shown = "".join(f" {k}={literal(v)}" for k, v in defines.items())
        raise BuildError(f"exporting {source.name}{shown} failed:\n{log.strip()}")
    return read_stl(out)


def _parse(text: str) -> list[tuple]:
    """A .csg file as (modifiers, name, arguments, children or None) nodes."""
    stack, pos = [[]], 0
    while m := _NODE.match(text, pos):
        pos = m.end()
        if m[5]:
            if len(stack) == 1:
                break
            stack.pop()
            continue
        children = [] if m[4] == "{" else None
        stack[-1].append((m[1], m[2], m[3], children))
        if children is not None:
            stack.append(children)
    if text[pos:].strip() or len(stack) > 1:
        raise BuildError(f"cannot follow this part of the design's .csg export: {text[pos:pos + 80].strip()}")
    return stack[0]


def tagged(csg: str, name: str = "the design") -> dict[str, str]:
    """OpenSCAD code for the shapes tagged as support_enforcer (or supported) and as
    support_blocker, where they are in the design."""
    def text(node) -> str:
        marks, kind, args, children = node
        return f"{marks}{kind}({args})" + (";" if children is None else "{" + "".join(map(text, children)) + "}")

    def collect(node, region: str, cutting: bool) -> str:
        marks, kind, args, children = node
        if "*" in marks or "%" in marks or not children:
            return ""
        if kind == "color" and (tag := _TAGS.get(args.strip().strip("[]"))):
            if tag == region or (tag == "supported" and region == "support_enforcer" and not cutting):
                return "".join(map(text, children))
        # a real part that only cuts something else away isn't there to be supported
        found = "".join(collect(c, region, cutting or (kind == "difference" and i > 0)) for i, c in enumerate(children))
        if found and kind not in _KEPT | _TRANSPARENT:
            raise BuildError(f"{name}: a support tag doesn't work inside {kind}(). Put it around the {kind}() instead")
        return f"{kind}({args}){{{found}}}" if found and kind in _KEPT else found

    nodes = _parse(csg)
    out = {region: "".join(collect(n, region, False) for n in nodes) for region in ("support_enforcer", "support_blocker")}
    return {region: code for region, code in out.items() if code}


def regions(source: Path, defines: dict, work: Path, executable: str) -> dict[str, Mesh]:
    """The shapes that mark where supports should and shouldn't go. `work` is an empty folder."""
    if source.suffix.lower() == ".stl":
        return {}
    csg = work / "tags.csg"
    filled, _ = _run(source, {**defines, "$buildprint_support": True}, csg, executable, source.parent)
    if not filled or not csg.is_file():
        return {}

    def absolute(m: re.Match) -> str:
        return m[1] + json.dumps((source.parent / json.loads(m[2])).resolve().as_posix(), ensure_ascii=False)

    codes = tagged(csg.read_text(encoding="utf-8"), source.name)
    if len(codes) > 1:  # Orca lets enforcers win where the two overlap; a blocker should
        codes["support_enforcer"] = f"difference(){{union(){{{codes['support_enforcer']}}}{codes['support_blocker']}}}"
    out = {}
    for region, code in codes.items():
        file = work / f"{region}.scad"
        file.write_text(_FILE.sub(absolute, code), encoding="utf-8")
        filled, _ = _run(file, {}, work / f"{region}.stl", executable, work, "--export-format", "binstl")
        if filled:
            out[region] = read_stl(work / f"{region}.stl")
    return out


def materials(source: Path, defines: dict, known: list[str], work: Path, executable: str, warnings: list[str]) -> list[str]:
    """The roles that a design's material() tags name; none if it has no tags."""
    if source.suffix.lower() == ".stl":
        return []
    # no role is called "", so this shows what isn't tagged
    untagged, log = _run(source, {**defines, "$buildprint_material": ""}, work / "untagged.stl", executable, source.parent, "--export-format", "binstl")
    if "BUILDPRINT_MATERIAL" in log:  # otherwise the plain export will show them
        warnings += _warnings(log)
    roles = list(dict.fromkeys(re.findall(r'BUILDPRINT_MATERIAL = "([^"\n]*)"', log)))
    for role in roles:
        if role not in known:
            raise BuildError(f"{source.name} has material(\"{role}\"), which isn't one of its print's materials.{suggest(role, known)}")
    if roles and untagged:
        raise BuildError(f"part of {source.name} is not inside any material(). In a design with several materials, everything has to be")
    return roles


def export_material(source: Path, defines: dict, role: str, out: Path, executable: str) -> Mesh | None:
    """What is tagged with one role, or None if that comes to nothing."""
    filled, _ = _run(source, {**defines, "$buildprint_material": role}, out, executable, source.parent, "--export-format", "binstl")
    return read_stl(out) if filled else None
