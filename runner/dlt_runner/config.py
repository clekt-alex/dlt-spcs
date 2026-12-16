"""Parse the pipeline config from the environment and substitute secrets."""
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

PLACEHOLDER = "REPLACE_ME"

_REF = re.compile(r"\$\{([a-z0-9_]+)\}")
_NAME = re.compile(r"[a-z0-9_]+")
_KEYS = ("name", "type", "dataset", "source", "secrets")


@dataclass
class PipelineConfig:
    name: str
    type: str
    dataset: str
    source: dict = field(repr=False)
    secrets: dict[str, str] = field(repr=False)


def _substitute(value, secrets: Mapping[str, str]):
    if isinstance(value, str):
        # A function replacement inserts the secret verbatim (no escape handling).
        return _REF.sub(lambda m: _lookup(m.group(1), secrets), value)
    if isinstance(value, list):
        return [_substitute(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, secrets) for k, v in value.items()}
    return value


def _lookup(name: str, secrets: Mapping[str, str]) -> str:
    if name not in secrets:
        raise ValueError(f"secret '{name}' is referenced but not declared in 'secrets'")
    return secrets[name]


def load_config(env: Mapping[str, str]) -> PipelineConfig:
    raw = env.get("PIPELINE_CONFIG")
    if not raw:
        raise ValueError("PIPELINE_CONFIG is not set")
    try:
        cfg = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"PIPELINE_CONFIG is not valid JSON: {exc.msg}") from None
    if not isinstance(cfg, dict):
        raise ValueError("PIPELINE_CONFIG must be a JSON object")
    missing = [k for k in _KEYS if k not in cfg]
    if missing:
        raise ValueError(f"PIPELINE_CONFIG is missing keys: {', '.join(missing)}")
    for key in ("name", "type", "dataset"):
        if not isinstance(cfg[key], str) or not cfg[key]:
            raise ValueError(f"PIPELINE_CONFIG '{key}' must be a non-empty string")
    if not isinstance(cfg["source"], dict):
        raise ValueError("PIPELINE_CONFIG 'source' must be an object")
    if not isinstance(cfg["secrets"], list):
        raise ValueError("PIPELINE_CONFIG 'secrets' must be a list of names")

    for name in cfg["secrets"]:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError(f"PIPELINE_CONFIG 'secrets' entry {name!r} must match [a-z0-9_]+")

    secrets: dict[str, str] = {}
    for name in cfg["secrets"]:
        value = env.get(f"SECRET_{name.upper()}", "")
        if not value or value == PLACEHOLDER:
            raise ValueError(f"secret '{name}' is unset or still the placeholder")
        secrets[name] = value

    return PipelineConfig(
        name=cfg["name"],
        type=cfg["type"],
        dataset=cfg["dataset"],
        source=_substitute(cfg["source"], secrets),
        secrets=secrets,
    )
