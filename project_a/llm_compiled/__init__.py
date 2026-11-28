"""Implementation C: rules compiled from the statute by an LLM, once, then
reviewed by a human and run with no LLM involvement at all."""
from .runner import IMPL, approval_status, compute

__all__ = ["IMPL", "approval_status", "compute"]
