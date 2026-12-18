"""Tests de evaluación de checks y de configuración."""

from __future__ import annotations

import pytest

from bot.automerge import evaluate_checks
from bot.config import Config


class TestEvaluateChecks:
    def test_no_checks_is_ok(self):
        ok, reason = evaluate_checks({"check_runs": [], "combined_state": None, "statuses": []})
        assert ok

    def test_all_success(self):
        report = {
            "check_runs": [
                {"name": "ci", "conclusion": "success"},
                {"name": "lint", "conclusion": "skipped"},  # skipped no bloquea
            ],
            "combined_state": "success",
            "statuses": [],
        }
        ok, _ = evaluate_checks(report)
        assert ok

    def test_failed_check_blocks(self):
        report = {"check_runs": [{"name": "ci", "conclusion": "failure"}], "combined_state": "success"}
        ok, reason = evaluate_checks(report)
        assert not ok and "ci" in reason

    def test_pending_check_blocks(self):
        report = {"check_runs": [{"name": "deploy", "conclusion": None}], "combined_state": "pending"}
        ok, reason = evaluate_checks(report)
        assert not ok and "en progreso" in reason

    def test_failed_status_blocks(self):
        report = {"check_runs": [], "combined_state": "failure", "statuses": [{"state": "failure"}]}
        ok, reason = evaluate_checks(report)
        assert not ok

    def test_pending_state_without_statuses_is_ok(self):
        """Regresión real (PR #27 unnoficial-kodus-andorid-app): GitHub devuelve
        combined_state=pending con 0 statuses cuando nadie usa la API de status."""
        report = {
            "check_runs": [{"name": "ci", "conclusion": "success"}],
            "combined_state": "pending",
            "statuses": [],
        }
        ok, reason = evaluate_checks(report)
        assert ok

    def test_pending_state_with_statuses_blocks(self):
        report = {
            "check_runs": [],
            "combined_state": "pending",
            "statuses": [{"context": "ci-legacy", "state": "pending"}],
        }
        ok, reason = evaluate_checks(report)
        assert not ok and "pendiente" in reason


class TestConfig:
    def _env(self, monkeypatch, **overrides):
        base = {"GITHUB_TOKEN": "t", "POLL_INTERVAL_SECONDS": "60"}
        base.update(overrides)
        for k, v in base.items():
            monkeypatch.setenv(k, v)
        return Config.from_env()

    def test_defaults(self, monkeypatch):
        cfg = self._env(monkeypatch)
        assert cfg.merge_method == "squash"
        assert cfg.poll_interval_seconds == 60
        assert cfg.require_checks_pass is True
        assert cfg.dry_run is False
        assert cfg.repositories == []
        assert cfg.kodus_authors == []

    def test_lists_parsed(self, monkeypatch):
        cfg = self._env(
            monkeypatch,
            GITHUB_REPOSITORIES="owner/a, owner/b;owner/c",
            KODUS_AUTHORS="kody-bot-admin",
            KODUS_IGNORE_SEVERITIES="low",
        )
        assert cfg.repositories == ["owner/a", "owner/b", "owner/c"]
        assert cfg.kodus_authors == ["kody-bot-admin"]
        assert cfg.ignore_severities == ["low"]

    def test_token_required(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        with pytest.raises(ValueError):
            Config.from_env()

    def test_invalid_merge_method(self, monkeypatch):
        with pytest.raises(ValueError):
            self._env(monkeypatch, MERGE_METHOD="force")

    def test_interval_floor(self, monkeypatch):
        with pytest.raises(ValueError):
            self._env(monkeypatch, POLL_INTERVAL_SECONDS="5")

    def test_empty_clean_pattern_falls_back_to_default(self, monkeypatch):
        """Regresión Kody: patrón vacío no puede casar con todo (marcaría todo como limpio)."""
        cfg = self._env(monkeypatch, KODUS_CLEAN_PATTERN="   ")
        assert cfg.clean_pattern.search("**¡Grandes noticias!** 🎉")
        assert not cfg.clean_pattern.search("se completó con éxito")
