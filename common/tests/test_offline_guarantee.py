"""The "a default run makes no network calls" guarantee, checked.

README.md and `run_all.py` both promise that `python run_all.py` reaches no
API and needs no key. That promise was false for some time and nobody noticed,
because it was only ever asserted in prose: the B-pipeline stage was built as

    *(["--live-llm"] if live else ["--live-llm"])

— two identical branches, so the flag went out unconditionally and the default
run made live calls on every invocation. It scans as a normal conditional,
which is why reading it did not catch it; what caught it was counting the
day's free-tier spend and finding calls nobody had asked for.

A guarantee that nothing measures is not a guarantee. These tests measure it.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run_all():
    spec = importlib.util.spec_from_file_location("_run_all", ROOT / "run_all.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_run_all", module)
    spec.loader.exec_module(module)
    return module


def test_no_stage_asks_for_live_llm_calls_in_a_default_run():
    """The whole point: without --live, nothing may reach the network."""
    run_all = _run_all()
    offline = run_all.build_stages(live=False, fast=False)

    offenders = []
    for stage in offline:
        flags = [part for part in stage.command
                 if isinstance(part, str) and part.startswith("--live")]
        if flags:
            offenders.append((stage.id, flags))

    assert not offenders, (
        "a default run must make no network calls, but these stages pass a "
        f"live flag: {offenders}"
    )


def test_the_live_flag_is_actually_reachable():
    """The mirror image: --live must still turn the live stages on.

    Without this, the bug above could be 'fixed' by hard-coding the flag off,
    which would leave the repository unable to refresh its own measurements.
    """
    run_all = _run_all()
    live = run_all.build_stages(live=True, fast=False)

    live_flags = {
        stage.id: [part for part in stage.command
                   if isinstance(part, str) and part.startswith("--live")]
        for stage in live
    }
    assert any(flags for flags in live_flags.values()), (
        "--live turns nothing on; the repository cannot refresh its own "
        f"measurements. Stages: {sorted(live_flags)}"
    )


def test_both_branches_of_every_live_conditional_differ():
    """Catch the identical-branches shape directly, not just its symptom."""
    run_all = _run_all()
    offline = {s.id: tuple(s.command) for s in run_all.build_stages(False, False)}
    online = {s.id: tuple(s.command) for s in run_all.build_stages(True, False)}

    assert set(offline) == set(online)
    for stage_id in offline:
        off_live = [p for p in offline[stage_id] if str(p).startswith("--live")]
        on_live = [p for p in online[stage_id] if str(p).startswith("--live")]
        assert off_live != on_live or not on_live, (
            f"{stage_id}: the live and offline commands pass the same live "
            f"flags ({on_live}), so the conditional does nothing"
        )
