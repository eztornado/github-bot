"""Tests del cliente de GitHub: resolución de enlaces next y paginación completa."""

from __future__ import annotations

from test_integration import REPO, SHA, MockGitHub

from bot.automerge import evaluate_checks
from bot.github_client import GitHubClient


class TestRelativePath:
    def test_api_github_absolute_url(self):
        client = GitHubClient("t")
        url = "https://api.github.com/repos/a/b/pulls?page=2&per_page=100"
        assert client._relative_path(url) == "/repos/a/b/pulls?page=2&per_page=100"

    def test_ghe_with_subpath(self):
        client = GitHubClient("t", "https://ghe.example.com/api/v3")
        url = "https://ghe.example.com/api/v3/repos/a/b/issues?page=2"
        assert client._relative_path(url) == "/repos/a/b/issues?page=2"

    def test_already_relative(self):
        client = GitHubClient("t")
        assert client._relative_path("/next?page=2") == "/next?page=2"

    def test_root_base_path_not_stripped_from_others(self):
        client = GitHubClient("t", "https://ghe.example.com")
        url = "https://ghe.example.com/repos/a/b?page=2"
        assert client._relative_path(url) == "/repos/a/b?page=2"


class TestPagination:
    def test_paginate_follows_all_next_links(self):
        mock = MockGitHub()
        try:
            mock.routes = {
                ("GET", "/items"): (
                    200,
                    [{"i": 1}],
                    {"Link": f'<http://127.0.0.1:{mock.port}/items-page2>; rel="next"'},
                ),
                ("GET", "/items-page2"): (
                    200,
                    [{"i": 2}],
                    {"Link": f'<http://127.0.0.1:{mock.port}/items-page3>; rel="next"'},
                ),
                ("GET", "/items-page3"): (200, [{"i": 3}]),
            }
            client = GitHubClient("t", f"http://127.0.0.1:{mock.port}")
            assert list(client.paginate("/items")) == [{"i": 1}, {"i": 2}, {"i": 3}]
        finally:
            mock.stop()

    def test_checks_report_paginates_check_runs_and_finds_failure_on_page2(self):
        """Regresión del hallazgo de Kody: fallo en página 2 de check-runs debe detectarse."""
        mock = MockGitHub()
        try:
            mock.routes = {
                ("GET", f"/repos/{REPO}/commits/{SHA}/check-runs"): (
                    200,
                    {"check_runs": [{"name": "ci", "conclusion": "success"}]},
                    {"Link": f'<http://127.0.0.1:{mock.port}/check-runs-page2>; rel="next"'},
                ),
                ("GET", "/check-runs-page2"): (
                    200,
                    {"check_runs": [{"name": "deploy", "conclusion": "failure"}]},
                ),
                ("GET", f"/repos/{REPO}/commits/{SHA}/status"): (
                    200,
                    {"state": "success", "statuses": []},
                ),
            }
            client = GitHubClient("t", f"http://127.0.0.1:{mock.port}")
            report = client.checks_report(REPO, SHA)
            assert len(report["check_runs"]) == 2
            ok, reason = evaluate_checks(report)
            assert not ok and "deploy" in reason
        finally:
            mock.stop()
