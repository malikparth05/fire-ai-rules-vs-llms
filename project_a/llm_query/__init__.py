"""Implementation B: the LLM reads the statute and computes, per request."""
from .runner import IMPL, compute, system_instruction, user_prompt

__all__ = ["IMPL", "compute", "system_instruction", "user_prompt"]
