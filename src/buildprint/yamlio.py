"""YAML loading without the surprises.

PyYAML follows YAML 1.1, where `on`, `off`, `yes` and `no` are booleans and 12:30 is
a number, and it silently keeps the last of two equal keys. Here only `true` and
`false` are booleans, only plain decimals are numbers, and a repeated key is an error.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from .errors import BuildError, suggest


class _Loader(yaml.SafeLoader):
    pass


_REPLACED = {"bool", "int", "float", "timestamp"}
_Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in rules if tag.rsplit(":", 1)[-1] not in _REPLACED]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf"))
_Loader.add_implicit_resolver("tag:yaml.org,2002:int", re.compile(r"^[-+]?(?:0|[1-9][0-9]*)$"), list("-+0123456789"))
_Loader.add_implicit_resolver("tag:yaml.org,2002:float", re.compile(r"^[-+]?[0-9]*\.[0-9]+$"), list("-+.0123456789"))


def _mapping(loader: _Loader, node: yaml.MappingNode) -> dict:
    seen = set()
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            continue
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, (str, int, float)):
            raise yaml.constructor.ConstructorError(None, None, "keys must be plain names", key_node.start_mark)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"'{key}' appears twice", key_node.start_mark)
        seen.add(key)
    loader.flatten_mapping(node)
    return {loader.construct_object(k, deep=True): loader.construct_object(v, deep=True) for k, v in node.value}


_Loader.add_constructor("tag:yaml.org,2002:map", _mapping)


def load(path: Path) -> dict:
    """The mapping in a YAML file."""
    try:
        data = yaml.load(path.read_text(encoding="utf-8-sig"), _Loader)
    except (OSError, UnicodeDecodeError) as e:
        raise BuildError(f"cannot read {path}: {e}") from e
    except yaml.YAMLError as e:
        raise BuildError(f"{path} is not valid: {e}") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise BuildError(f"{path} should hold 'name: value' entries at its top level")
    return data


def table(value: Any, where: str, allowed: set[str] | None = None, required: set[str] = frozenset()) -> dict:
    """`value` as a mapping, checked for unknown and missing keys."""
    if not isinstance(value, dict):
        raise BuildError(f"{where} should hold 'name: value' entries")
    if allowed is not None:
        for key in value:
            if key not in allowed:
                raise BuildError(f"{where}: unknown entry '{key}'.{suggest(key, allowed)}")
    for key in sorted(required):
        if value.get(key) is None:
            raise BuildError(f"{where}: '{key}' is missing")
    return value


def text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise BuildError(f"{where} should be text")
    return value
