from __future__ import annotations

import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from . import config, printfile, scad
from .build import build
from .errors import BuildError


def _write_library(force: bool) -> None:
    target, text = Path(scad.LIBRARY.name).resolve(), scad.LIBRARY.read_bytes()
    if target.exists() and target.read_bytes() != text and not force:
        raise BuildError(f"{target} already exists, and differs. Use --force to replace it")
    target.write_bytes(text)
    print(f"wrote {target}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="buildprint", description=f"Build OrcaSlicer projects (.3mf) from folders with a {printfile.PRINT}.")
    p.add_argument("folder", type=Path, nargs="*", help="what to build (default: the print in this folder, or all those below it)")
    p.add_argument("-p", "--printer", help="a printer from your config, instead of the default one")
    p.add_argument("-f", "--filament", action="append", default=[], metavar="NAME", dest="filaments",
                   help="a filament from your config; MATERIAL=NAME in a print with several materials")
    p.add_argument("-s", "--set", action="append", default=[], metavar="NAME=VALUE", dest="overrides",
                   help="change a setting for this build only; OBJECT.NAME=VALUE changes it for one object")
    p.add_argument("-o", "--output", type=Path, help="where to write the project (default: in the print's folder)")
    p.add_argument("--no-check", action="store_true", help="skip slicing the project to check it")
    p.add_argument("--force", action="store_true", help="replace the output even if buildprint did not make it")
    p.add_argument("--write-scad", action="store_true", help=f"only put {scad.LIBRARY.name}, with the tags for designs, in this folder")
    p.add_argument("--config", type=Path, help=f"your config (default: {config.default_path()})".replace("%", "%%"))
    p.add_argument("--version", action="version", version=f"buildprint {version('buildprint')}")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", line_buffering=True)
    failed = 0
    try:
        if args.write_scad:
            _write_library(args.force)
            return 0
        folders = args.folder or printfile.find(Path.cwd())
        if not folders:
            raise BuildError(f"there is no {printfile.PRINT} in {Path.cwd()} or below it")
        if args.output and len(folders) > 1:
            raise BuildError(f"-o works with one print, and this would build {len(folders)}")
        settings = config.load(args.config)
    except BuildError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for folder in folders:
        if len(folders) > 1:
            print(f"== {folder}")
        try:
            out = build(
                printfile.load(folder), settings, args.printer, args.filaments, args.overrides, args.output,
                check=not args.no_check, force=args.force, warn=lambda m: print(f"warning: {m}", file=sys.stderr),
            )
            print(f"wrote {out}")
        except BuildError as e:
            print(f"error: {e}", file=sys.stderr)
            failed += 1
    if failed and len(folders) > 1:
        print(f"error: {failed} of {len(folders)} prints failed", file=sys.stderr)
    return 1 if failed else 0
