"""Tests del servidor de salud: last_cycle_at solo cambia al completar un ciclo."""

from __future__ import annotations

from bot.health import HealthServer


def test_update_without_cycle_does_not_touch_last_cycle_at():
    health = HealthServer(0)
    health.update(status="error", last_error="auth fail")
    snapshot = health.snapshot
    assert snapshot["last_cycle_at"] is None
    assert snapshot["status"] == "error"


def test_update_with_cycle_sets_last_cycle_at():
    health = HealthServer(0)
    health.update(cycle=True, cycles_completed=1, merged_total=2, status="running")
    snapshot = health.snapshot
    assert snapshot["last_cycle_at"] is not None
    assert snapshot["cycles_completed"] == 1
    assert snapshot["merged_total"] == 2
