"""Load and validate a financial-year config.

Every year-specific number in Project A comes from here. The engine must not
contain a single slab, rate, cap or threshold, so this module is also where
structural mistakes in a new year's config are caught - before they can become
a silently wrong tax figure.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


class ConfigError(ValueError):
    """The config is unusable. Better a loud failure than a quiet wrong answer."""


def available_years() -> list[str]:
    """Financial years that have a config file, e.g. ['2024-25']."""
    years = []
    for path in sorted(CONFIG_DIR.glob("fy_*.yaml")):
        years.append(path.stem.removeprefix("fy_").replace("_", "-"))
    return years


def _resolve_refs(node: Any, root: dict) -> Any:
    """Expand {'ref': 'deductions.standard_deduction_old'} in place.

    Keeps the config DRY: the regime blocks point at the deduction block rather
    than restating the figure, so there is exactly one place to edit.
    """
    if isinstance(node, dict):
        if set(node) == {"ref"}:
            target: Any = root
            for part in node["ref"].split("."):
                if not isinstance(target, dict) or part not in target:
                    raise ConfigError(f"unresolvable ref: {node['ref']}")
                target = target[part]
            return _resolve_refs(target, root)
        return {k: _resolve_refs(v, root) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_refs(v, root) for v in node]
    return node


@dataclass(frozen=True)
class FYConfig:
    """One financial year's parameters, already validated."""

    fy: str
    raw: dict
    path: Path

    # -- convenience accessors ---------------------------------------------
    def regime(self, name: str) -> dict:
        try:
            return self.raw["regimes"][name]
        except KeyError as exc:
            raise ConfigError(f"no '{name}' regime in {self.path.name}") from exc

    def slabs(self, regime: str, age_band: str) -> list[dict]:
        table = self.regime(regime)["slabs"]
        if "all_ages" in table:          # the new regime has one table
            return table["all_ages"]
        try:
            return table[age_band]
        except KeyError as exc:
            raise ConfigError(
                f"{regime} regime has no slab table for age band {age_band}"
            ) from exc

    def age_band_for(self, age: int) -> str:
        """Which slab table applies. Boundaries come from the config, not code."""
        bands = self.raw["age_bands"]
        for name, spec in sorted(bands.items(),
                                 key=lambda kv: -kv[1]["min_age"]):
            if age >= spec["min_age"]:
                return name
        raise ConfigError(f"no age band covers age {age}")

    @property
    def senior_citizen_age(self) -> int:
        """s.80D's own age test, which is not the slab age bands."""
        return int(self.raw["deductions"]["section_80d"]["senior_citizen_age"])

    @property
    def deductions(self) -> dict:
        return self.raw["deductions"]

    @property
    def hra(self) -> dict:
        return self.raw["hra"]

    @property
    def cess(self) -> dict:
        return self.raw["cess"]

    @property
    def clause_registry(self) -> dict:
        return self.raw["clause_registry"]

    def clause_exists(self, clause_id: str) -> bool:
        return clause_id in self.raw["clause_registry"]

    def round_income(self, amount: float) -> int:
        return _round_to(amount, self.raw["rounding"]["total_income"])

    def round_tax(self, amount: float) -> int:
        return _round_to(amount, self.raw["rounding"]["tax_payable"])


def _round_to(amount: float, spec: dict) -> int:
    """ss.288A / 288B: ignore paise, then round half-up to `multiple`."""
    from decimal import Decimal, ROUND_HALF_UP

    if spec.get("mode") != "half_up":
        raise ConfigError(f"unsupported rounding mode {spec.get('mode')!r}")
    multiple = int(spec["multiple"])
    rupees = Decimal(int(amount))
    return int((rupees / multiple).quantize(Decimal("1"),
                                            rounding=ROUND_HALF_UP) * multiple)


REQUIRED_TOP_LEVEL = ("meta", "rounding", "age_bands", "cess", "hra",
                      "deductions", "regimes", "clause_registry")
REQUIRED_REGIME_KEYS = ("slabs", "standard_deduction", "allows", "rebate_87a",
                        "surcharge")


def _validate(raw: dict, path: Path) -> None:
    missing = [k for k in REQUIRED_TOP_LEVEL if k not in raw]
    if missing:
        raise ConfigError(f"{path.name}: missing top-level keys {missing}")

    for name in ("old", "new"):
        if name not in raw["regimes"]:
            raise ConfigError(f"{path.name}: missing '{name}' regime")
        block = raw["regimes"][name]
        absent = [k for k in REQUIRED_REGIME_KEYS if k not in block]
        if absent:
            raise ConfigError(f"{path.name}: regime '{name}' missing {absent}")

        for band, slabs in block["slabs"].items():
            if not slabs:
                raise ConfigError(f"{path.name}: empty slab table {name}/{band}")
            if slabs[-1].get("upto") is not None:
                raise ConfigError(
                    f"{path.name}: {name}/{band} last slab must have upto: null "
                    f"(an open top band), got {slabs[-1]['upto']}")
            bounds = [s["upto"] for s in slabs[:-1]]
            if bounds != sorted(bounds):
                raise ConfigError(
                    f"{path.name}: {name}/{band} slab bounds not ascending: {bounds}")
            for s in slabs:
                if not 0.0 <= s["rate"] <= 1.0:
                    raise ConfigError(
                        f"{path.name}: {name}/{band} rate {s['rate']} is not a "
                        f"fraction - write 0.30, not 30")

        sc = block["surcharge"]
        above = [b["above"] for b in sc["bands"]]
        if above != sorted(above):
            raise ConfigError(f"{path.name}: {name} surcharge bands not ascending")
        if set(sc["marginal_relief_thresholds"]) - set(above):
            raise ConfigError(
                f"{path.name}: {name} marginal-relief thresholds must each be a "
                f"surcharge band boundary")
        cap = sc.get("max_rate")
        if cap is not None and any(b["rate"] > cap for b in sc["bands"]):
            raise ConfigError(
                f"{path.name}: {name} has a surcharge band above its max_rate {cap}")

    # Clause ids used anywhere in the config must be registered, or the
    # auditability metric would be measuring nothing.
    registry = set(raw["clause_registry"])
    unknown = sorted(_clause_ids(raw) - registry)
    if unknown:
        raise ConfigError(f"{path.name}: clause ids not in clause_registry: {unknown}")

    extracts = Path(__file__).resolve().parents[1] / "sources" / "extracts"
    missing_files = [m["extract"] for m in raw["clause_registry"].values()
                     if not (extracts / m["extract"]).exists()]
    if missing_files:
        raise ConfigError(f"{path.name}: clause_registry points at missing "
                          f"extracts: {missing_files}")


def _clause_ids(node: Any) -> set[str]:
    """Collect every value of a key called `clause` or ending in `_clause`."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "clause_registry":
                continue
            if isinstance(value, str) and (key == "clause" or key.endswith("_clause")):
                found.add(value)
            else:
                found |= _clause_ids(value)
    elif isinstance(node, list):
        for item in node:
            found |= _clause_ids(item)
    return found


def load_config_from_path(path: Path, fy: str) -> FYConfig:
    """Load any config file, validated identically to a shipped one.

    Implementation C uses this for the LLM-compiled config, so a compiled config
    faces exactly the same structural checks as the hand-written one. A compiled
    config that fails here is a finding for REVIEW.md, not something to patch up.
    """
    if not path.exists():
        raise ConfigError(f"no config file at {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw = _resolve_refs(raw, raw)
    _validate(raw, path)
    return FYConfig(fy=fy, raw=raw, path=path)


@lru_cache(maxsize=8)
def load_config(fy: str = "2024-25") -> FYConfig:
    path = CONFIG_DIR / f"fy_{fy.replace('-', '_')}.yaml"
    if not path.exists():
        raise ConfigError(
            f"no config for FY {fy}. Available: {available_years() or 'none'}")
    cfg = load_config_from_path(path, fy)
    log.debug("loaded %s (%d clauses)", path.name, len(cfg.clause_registry))
    return cfg
