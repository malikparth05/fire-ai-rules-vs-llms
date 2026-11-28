"""Implementation B: the LLM reads the statute and computes, per request."""
from .runner import AY_FOR_FY, IMPL, compute, system_instruction, user_prompt

__all__ = ["AY_FOR_FY", "IMPL", "compute", "system_instruction", "user_prompt"]
