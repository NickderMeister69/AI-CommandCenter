from __future__ import annotations

import pytest

from aicc.domain.enums import CheckStatus, RiskLevel, TaskStatus
from aicc.domain.task_state import (
    ALLOWED_TRANSITIONS,
    CheckSnapshot,
    TransitionError,
    ensure_transition,
    evaluate_gate,
)


def test_every_status_has_transition_entry() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(TaskStatus)


@pytest.mark.parametrize("terminal", [TaskStatus.SUCCEEDED, TaskStatus.CANCELLED])
def test_terminal_states_have_no_exit(terminal: TaskStatus) -> None:
    assert ALLOWED_TRANSITIONS[terminal] == frozenset()


def test_succeeded_only_reachable_from_review() -> None:
    sources = {s for s, targets in ALLOWED_TRANSITIONS.items() if TaskStatus.SUCCEEDED in targets}
    assert sources == {TaskStatus.IN_REVIEW}


def test_invalid_transition_raises_with_explanation() -> None:
    with pytest.raises(TransitionError, match="new → succeeded"):
        ensure_transition(TaskStatus.NEW, TaskStatus.SUCCEEDED)


def test_gate_requires_result() -> None:
    r = evaluate_gate(risk=RiskLevel.LOW, result_text="  ", checks=[])
    assert not r.passed
    assert any("Ergebnis" in x for x in r.reasons)


def test_gate_low_risk_without_checks_passes() -> None:
    assert evaluate_gate(risk=RiskLevel.LOW, result_text="ok", checks=[]).passed


@pytest.mark.parametrize(
    ("risk", "needed"), [(RiskLevel.MEDIUM, 1), (RiskLevel.HIGH, 1), (RiskLevel.CRITICAL, 2)]
)
def test_gate_minimum_required_checks_by_risk(risk: RiskLevel, needed: int) -> None:
    passed = [CheckSnapshot(f"c{i}", True, CheckStatus.PASSED) for i in range(needed)]
    assert evaluate_gate(risk=risk, result_text="ok", checks=passed).passed
    assert not evaluate_gate(risk=risk, result_text="ok", checks=passed[:-1]).passed


@pytest.mark.parametrize(
    "status", [CheckStatus.PENDING, CheckStatus.FAILED, CheckStatus.ERROR, CheckStatus.SKIPPED]
)
def test_gate_blocks_on_unpassed_required_check(status: CheckStatus) -> None:
    checks = [CheckSnapshot("tests", True, CheckStatus.PASSED), CheckSnapshot("lint", True, status)]
    r = evaluate_gate(risk=RiskLevel.MEDIUM, result_text="ok", checks=checks)
    assert not r.passed
    assert any("lint" in x for x in r.reasons)


def test_gate_ignores_optional_failed_check() -> None:
    checks = [
        CheckSnapshot("tests", True, CheckStatus.PASSED),
        CheckSnapshot("extra", False, CheckStatus.FAILED),
    ]
    assert evaluate_gate(risk=RiskLevel.MEDIUM, result_text="ok", checks=checks).passed


def test_gate_blocks_on_open_dependencies() -> None:
    r = evaluate_gate(risk=RiskLevel.LOW, result_text="ok", checks=[], open_dependencies=2)
    assert not r.passed


def test_transition_table_only_adds_failed_to_cancelled() -> None:
    """ADR 0027 ergänzt genau FAILED → CANCELLED; alle anderen Übergänge bleiben wie zuvor."""
    s = TaskStatus
    expected = {
        s.NEW: {s.PLANNED, s.WAITING, s.ASSIGNED, s.CANCELLED},
        s.PLANNED: {s.WAITING, s.ASSIGNED, s.CANCELLED},
        s.WAITING: {s.PLANNED, s.ASSIGNED, s.CANCELLED},
        s.ASSIGNED: {s.IN_PROGRESS, s.WAITING, s.PLANNED, s.CANCELLED},
        s.IN_PROGRESS: {s.BLOCKED, s.WAITING, s.IN_REVIEW, s.FAILED, s.CANCELLED},
        s.BLOCKED: {s.IN_PROGRESS, s.FAILED, s.CANCELLED},
        s.IN_REVIEW: {s.SUCCEEDED, s.IN_PROGRESS, s.FAILED, s.CANCELLED},
        s.FAILED: {s.PLANNED, s.CANCELLED},
        s.SUCCEEDED: set(),
        s.CANCELLED: set(),
    }
    assert {k: set(v) for k, v in ALLOWED_TRANSITIONS.items()} == expected
