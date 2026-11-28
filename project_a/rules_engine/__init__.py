"""Implementation A: hand-coded deterministic rules. No LLM anywhere."""
from .config import FYConfig, load_config, available_years
from .engine import compute

__all__ = ["FYConfig", "load_config", "available_years", "compute"]
