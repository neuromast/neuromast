"""Deterministic profiles for simulated property tests."""

from hypothesis import settings

settings.register_profile("gate", derandomize=True, max_examples=60, stateful_step_count=30)
settings.register_profile(
    "long", parent=settings.get_profile("gate"), max_examples=600, stateful_step_count=75
)
settings.load_profile("gate")
