"""Test de integración: ciclo completo contra una API que simula GitHub en local.

Cubre: listar repos -> listar PRs -> detalle -> fecha del head -> comentarios de
Kody -> hallazgos inline -> checks -> decisión -> merge (y DRY-RUN sin merge).
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from bot.automerge import AutoMerger
from bot.config import Config
from bot.github_client import GitHubClient
from bot.main import run_cycle
from tests.test_kody import COMPLETION_BODY, FINDING_BODY

T0 = "2026-12-17T11:30:00Z"  # push del último commit
T1 = "2026-12-17T11:31:58Z"  # Kody termina la revisión

REPO = "acme/api"
SHA = "abc123def456"

COMPLETION = {
    "user": {"login": "kody-bot-admin"},
    "created_at": T1,
    "body": COMPLETION_BODY,
}


def pr_detail(number: int, mergeable: bool = True) -> dict:
    return {
        "number": number,
        "state": "open",
        "draft": False,
        "mergeable": mergeable,
        "mergeable_state": "clean" if mergeable else "dirty",
        "title": f"PR {number}",
        "head": {"sha": SHA, "ref": "feat/x", "repo": {"full_name": REPO}},
        "base": {"ref": "main"},
    }


def ok_checks() -> dict:
    return {
        "check_runs": [{"name": "ci", "conclusion": "success"}],
        "combined_state": "success",
        "statuses": [],
    }


class MockGitHub:
    """Router mínimo: {(METHOD, ruta_sin_query): (status, cuerpo[, cabeceras])}."""

    def __init__(self, routes: dict | None = None) -> None:
        self.routes = routes or {}
        self.calls: list[tuple[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _route(self, method: str) -> None:
                path = self.path.split("?")[0]
                outer.calls.append((method, path))
                key = (method, path)
                if key not in outer.routes:
                    self.send_response(404)
                    self.end_headers()
                    return
                route = outer.routes[key]
                status, body = route[0], route[1]
                extra_headers = route[2] if len(route) > 2 else {}
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                for name, value in extra_headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self) -> None:  # noqa: N802
                self._route("GET")

            def do_PUT(self) -> None:  # noqa: N802
                self._route("PUT")

            def log_message(self, fmt: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def called(self, method: str, path: str) -> bool:
        return (method, path) in self.calls


def standard_routes(finding_body: str | None = FINDING_BODY) -> dict:
    review_comments = (
        [{"user": {"login": "kody-bot-admin"}, "created_at": T1, "body": finding_body,
          "position": 5, "original_position": 5, "commit_id": SHA}]
        if finding_body else []
    )
    # PR 10: hallazgo de un ciclo anterior + revisión final LIMPIA de Kody -> se mergea
    clean_completion = {
        "user": {"login": "kody-bot-admin"},
        "created_at": "2026-12-17T11:35:00Z",
        "body": "# Revisión de Kody completada\n**¡Grandes noticias!** 🎉\n"
                "No se encontraron problemas que coincidan con sus configuraciones actuales.\n\n"
                "<!-- kody-codereview-completed-9999",
    }
    routes = {
        ("GET", "/user"): (200, {"login": "tester"}),
        ("GET", "/repos/acme/api"): (200, {"full_name": REPO}),
        ("GET", f"/repos/{REPO}/pulls"): (200, [
            {"number": 7, "title": "clean"},
            {"number": 8, "title": "con hallazgos"},
            {"number": 9, "title": "sin revisión"},
            {"number": 10, "title": "hallazgos superados por revisión limpia"},
        ]),
        ("GET", f"/repos/{REPO}/pulls/7"): (200, pr_detail(7)),
        ("GET", f"/repos/{REPO}/pulls/8"): (200, pr_detail(8)),
        ("GET", f"/repos/{REPO}/pulls/9"): (200, pr_detail(9)),
        ("GET", f"/repos/{REPO}/pulls/10"): (200, pr_detail(10)),
        ("GET", f"/repos/{REPO}/issues/7/comments"): (200, [COMPLETION]),
        ("GET", f"/repos/{REPO}/issues/8/comments"): (200, [COMPLETION]),
        ("GET", f"/repos/{REPO}/issues/9/comments"): (200, []),  # PR 9: sin revisión de Kody
        ("GET", f"/repos/{REPO}/issues/10/comments"): (200, [
            {"user": {"login": "kody-bot-admin"}, "created_at": "2026-12-17T11:31:00Z",
             "body": COMPLETION_BODY},  # ciclo con hallazgos
            clean_completion,  # ciclo final limpio
        ]),
        ("GET", f"/repos/{REPO}/pulls/7/comments"): (200, []),
        ("GET", f"/repos/{REPO}/pulls/8/comments"): (200, review_comments),
        ("GET", f"/repos/{REPO}/pulls/9/comments"): (200, []),
        ("GET", f"/repos/{REPO}/pulls/10/comments"): (200, [
            {"user": {"login": "kody-bot-admin"}, "created_at": "2026-12-17T11:32:00Z",
             "body": FINDING_BODY, "position": 5, "original_position": 5, "commit_id": SHA},
        ]),
        ("GET", f"/repos/{REPO}/commits/{SHA}"): (200, {"commit": {"committer": {"date": T0}, "author": {"date": T0}}}),
        ("GET", f"/repos/{REPO}/commits/{SHA}/check-runs"): (200, {"check_runs": ok_checks()["check_runs"]}),
        ("GET", f"/repos/{REPO}/commits/{SHA}/status"): (200, {"state": "success", "statuses": []}),
        ("PUT", f"/repos/{REPO}/pulls/7/merge"): (200, {"merged": True}),
        ("PUT", f"/repos/{REPO}/pulls/8/merge"): (200, {"merged": True}),
        ("PUT", f"/repos/{REPO}/pulls/10/merge"): (200, {"merged": True}),
    }
    return routes


@pytest.fixture()
def env(monkeypatch, request):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPOSITORIES", REPO)
    monkeypatch.setenv("REQUIRE_CHECKS_PASS", "true")
    monkeypatch.setenv("DRY_RUN", str(request.param).lower())
    return request.param


@pytest.mark.parametrize("env", [False, True], indirect=True)
def test_cycle_end_to_end(monkeypatch, env):
    mock = MockGitHub(standard_routes())
    try:
        monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{mock.port}")
        cfg = Config.from_env()
        client = GitHubClient(cfg.github_token, cfg.github_api_url)
        merger = AutoMerger(client, cfg)

        merged = run_cycle(client, merger, cfg)

        assert mock.called("GET", f"/repos/{REPO}/pulls")
        assert mock.called("GET", f"/repos/{REPO}/issues/7/comments")

        if env:  # DRY-RUN: no se ejecuta ningún merge
            assert merged == 0
            assert not mock.called("PUT", f"/repos/{REPO}/pulls/7/merge")
        else:  # modo normal: se mergean el 7 (limpio) y el 10 (hallazgos superados por revisión limpia)
            assert merged == 2
            assert mock.called("PUT", f"/repos/{REPO}/pulls/7/merge")
            assert mock.called("PUT", f"/repos/{REPO}/pulls/10/merge")
            assert not mock.called("PUT", f"/repos/{REPO}/pulls/8/merge")
            assert not mock.called("PUT", f"/repos/{REPO}/pulls/9/merge")
    finally:
        mock.stop()


def test_cycle_with_findings_blocks(monkeypatch):
    """PR 8 tiene hallazgo activo (sin revisión limpia que lo sustituya): se bloquea."""
    mock = MockGitHub(standard_routes(finding_body=FINDING_BODY))
    try:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        monkeypatch.setenv("GITHUB_REPOSITORIES", REPO)
        monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{mock.port}")
        monkeypatch.setenv("DRY_RUN", "false")
        cfg = Config.from_env()
        merger = AutoMerger(GitHubClient(cfg.github_token, cfg.github_api_url), cfg)
        assert run_cycle(GitHubClient(cfg.github_token, cfg.github_api_url), merger, cfg) == 2
        assert mock.called("PUT", f"/repos/{REPO}/pulls/7/merge")
        assert mock.called("PUT", f"/repos/{REPO}/pulls/10/merge")
        assert not mock.called("PUT", f"/repos/{REPO}/pulls/8/merge")
    finally:
        mock.stop()


def test_cycle_outdated_review_waits(monkeypatch):
    """Revisión de Kody anterior al último push: ese PR espera; el resto sigue su curso."""
    routes = standard_routes(finding_body=None)
    stale = dict(COMPLETION)
    stale["created_at"] = "2026-12-17T11:00:00Z"  # anterior a T0
    routes[("GET", f"/repos/{REPO}/issues/7/comments")] = (200, [stale])
    mock = MockGitHub(routes)
    try:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        monkeypatch.setenv("GITHUB_REPOSITORIES", REPO)
        monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{mock.port}")
        monkeypatch.setenv("DRY_RUN", "false")
        cfg = Config.from_env()
        merger = AutoMerger(GitHubClient(cfg.github_token, cfg.github_api_url), cfg)
        assert run_cycle(GitHubClient(cfg.github_token, cfg.github_api_url), merger, cfg) == 2
        assert not mock.called("PUT", f"/repos/{REPO}/pulls/7/merge")  # espera re-revisión
        assert mock.called("PUT", f"/repos/{REPO}/pulls/8/merge")
        assert mock.called("PUT", f"/repos/{REPO}/pulls/10/merge")
    finally:
        mock.stop()


def test_cycle_repos_discovery(monkeypatch):
    """Sin GITHUB_REPOSITORIES: descubre repos del token filtrando forks/archivados."""
    routes = {
        ("GET", "/user/repos"): (200, [
            {"full_name": "acme/keep", "archived": False, "fork": False, "permissions": {"push": True}},
            {"full_name": "acme/archived", "archived": True, "fork": False, "permissions": {"push": True}},
            {"full_name": "acme/forked", "archived": False, "fork": True, "permissions": {"push": True}},
            {"full_name": "acme/readonly", "archived": False, "fork": False, "permissions": {"push": False}},
        ]),
    }
    mock = MockGitHub(routes)
    try:
        monkeypatch.setenv("GITHUB_TOKEN", "test-token")
        monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{mock.port}")
        monkeypatch.delenv("GITHUB_REPOSITORIES", raising=False)
        monkeypatch.setenv("DRY_RUN", "true")
        cfg = Config.from_env()
        client = GitHubClient(cfg.github_token, cfg.github_api_url)
        repos = client.list_repositories(cfg.repositories)
        assert repos == ["acme/keep"]
    finally:
        mock.stop()
