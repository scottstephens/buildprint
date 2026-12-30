"""Working out setting values: the preset's, then print.yaml's and local.yaml's, then --set."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import Any

from .errors import BuildError, suggest
from .printfile import LOCAL, Entry

SET = "--set"
_NUMBER = re.compile(r"([-+]?(?:\d+\.?\d*|\.\d+))(%?)")
# Set from the user config, or by Orca itself.
_ELSEWHERE = {"curr_bed_type": "the plate comes from your config's 'plate'"}


@cache
def known() -> dict[str, frozenset[str]]:
    data = json.loads(resources.files(__package__).joinpath("orca_settings.json").read_text(encoding="utf-8"))
    return {k: frozenset(v) for k, v in data.items() if isinstance(v, list)}


@dataclass
class Resolved:
    values: dict[str, Any] = field(default_factory=dict)  # as Orca stores them: text, or a list of it
    report: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def as_text(value: Any, where: str) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return value
    raise BuildError(f"{where} should be a single value, or 'min: value'")


def _parse(value: str, where: str) -> tuple[float, str]:
    if not (m := _NUMBER.fullmatch(value.strip())):
        raise BuildError(f"{where}: a minimum needs a number, not '{value}'")
    return float(m[1]), m[2]


def _below(a: str, b: str, where: str) -> bool:
    (x, unit_x), (y, unit_y) = _parse(a, where), _parse(b, where)
    if unit_x != unit_y:
        raise BuildError(f"{where}: cannot compare {a} with {b}")
    return x < y


def _check_name(key: str, base: Mapping, per_object: bool, where: str) -> None:
    names = known()
    if key in _ELSEWHERE:
        raise BuildError(f"{where}: '{key}' cannot be set here; {_ELSEWHERE[key]}")
    for kind in ("filament", "printer"):
        if key in names[kind] and key not in names["process"]:
            raise BuildError(f"{where}: '{key}' is a {kind} setting. It belongs in your {kind} preset")
    if key not in base:
        raise BuildError(f"{where}: Orca has no process setting '{key}'.{suggest(key, names['process'] & base.keys())}")
    if per_object and not works_per_object(key):
        # Orca would ignore it without a word
        raise BuildError(f"{where}: '{key}' only works for the whole print. Move it to plate_settings")
    if not per_object and works_per_object(key):
        raise BuildError(f"{where}: '{key}' can be set per object, so it belongs in the settings of the objects that need it")


def works_per_object(key: str) -> bool:
    names = known()
    return key in names["per_object"] or key not in names["process"]


def resolve(entries: Iterable[Entry], base: Mapping, overrides: Mapping[str, str], where: str, per_object: bool = False) -> Resolved:
    """The values that `entries` give on top of `base`, later ones winning, with `overrides`
    (--set) on top of that."""
    out = Resolved()
    entries = list(entries)
    for key in dict.fromkeys((*(k for e in entries for k in e.values), *overrides)):
        at = f"{where}: {key}"
        _check_name(key, base, per_object, where)
        old = base[key]
        olds = [str(v) for v in old] if isinstance(old, list) else [str(old)]
        news, least, origin = olds, None, None
        steps = [(e.values[key], e.origin) for e in entries if key in e.values]
        if key in overrides:
            steps.append((overrides[key], SET))
        for wanted, source in steps:
            origin = source
            if wanted is None:  # back to the preset's
                news, least, origin = olds, None, None
            elif isinstance(wanted, dict):
                if set(wanted) != {"min"}:
                    raise BuildError(f"{at} should be a single value, or 'min: value'")
                bound = as_text(wanted["min"], at)
                least = bound if least is None or _below(least, bound, at) else least
                news = [bound if _below(v, bound, at) else v for v in news]
            else:
                news = [as_text(wanted, at)] * len(olds)
                if source not in (LOCAL, SET):
                    least = None
                elif least is not None and _below(news[0], least, at):
                    out.warnings.append(f"{key} {news[0]} from {source} is below the design's minimum of {least}")
        if origin is None:
            continue
        shown = lambda values: ",".join(dict.fromkeys(values))
        out.values[key] = news if isinstance(old, list) else news[0]
        out.report.append(f"{key}: {shown(news)} ({origin}; preset has {shown(olds)})")
    return out
