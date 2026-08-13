"""Scoring configuration loader. Weights live in YAML, never in Python."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "scoring.yml"


@lru_cache(maxsize=1)
def get_scoring_config(path: str | None = None) -> dict:
    target = Path(path) if path else CONFIG_PATH
    return yaml.safe_load(target.read_text())
