"""Cliente mínimo de la API REST de GitHub, con paginación y control de rate limit."""

from __future__ import annotations

import logging
import time
from typing import Any, Iterator
from urllib.parse import urlparse

import requests

LOG = logging.getLogger(__name__)


class RateLimitedError(RuntimeError):
    """La API de GitHub agotó la cuota de peticiones del token."""

    def __init__(self, reset_epoch: float) -> None:
        self.reset_epoch = reset_epoch
        super().__init__(f"Rate limit de GitHub alcanzado (reset epoch={reset_epoch:.0f})")

    def seconds_to_wait(self) -> float:
        return max(0.0, self.reset_epoch - time.time()) + 2.0


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str, url: str) -> None:
        super().__init__(f"HTTP {status} en {url}: {message}")
        self.status = status
        self.url = url


class GitHubClient:
    def __init__(self, token: str, api_url: str = "https://api.github.com") -> None:
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "kody-automerge-bot",
            }
        )
        self._api_url = api_url

    # ------------------------------------------------------------------ base

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        url = f"{self._api_url}{path}"
        resp = self._session.request(method, url, timeout=30, **kwargs)

        if resp.status_code in (403, 429):
            remaining = resp.headers.get("X-RateLimit-Remaining")
            if remaining == "0" or resp.status_code == 429:
                reset = float(resp.headers.get("X-RateLimit-Reset", time.time() + 60))
                raise RateLimitedError(reset)

        if resp.status_code >= 400:
            try:
                message = resp.json().get("message", resp.text[:200])
            except ValueError:
                message = resp.text[:200]
            raise ApiError(resp.status_code, message, url)
        return resp

    def get(self, path: str, **params: Any) -> Any:
        return self._request("GET", path, params=params).json()

    def _relative_path(self, url: str) -> str:
        """Convierte una URL de la misma API en ruta relativa (path + query).

        Funciona con URLs absolutas de api.github.com, de GitHub Enterprise
        (incluido con subruta, p. ej. ``https://ghe/api/v3``) y rutas relativas.
        """
        parsed = urlparse(url)
        path = parsed.path or "/"
        base = urlparse(self._api_url)
        if base.path and base.path != "/":
            if path == base.path:
                path = ""
            elif path.startswith(base.path + "/"):
                path = path[len(base.path):]
        query = f"?{parsed.query}" if parsed.query else ""
        return f"{path}{query}"

    def _iter_pages(
        self, path: str, params: dict[str, Any], items_key: str | None = None
    ) -> Iterator[Any]:
        """Itera todas las páginas de un endpoint; ``items_key`` para respuestas objeto."""
        params.setdefault("per_page", 100)
        url_path: str | None = path
        while url_path:
            resp = self._request("GET", url_path, params=params)
            params = {}
            payload = resp.json()
            batch = payload.get(items_key) if items_key else payload
            if not isinstance(batch, list):
                expected = "un objeto con lista" if items_key else "una lista"
                raise ApiError(resp.status_code, f"Se esperaba {expected} en {url_path}", url_path)
            yield from batch
            next_url = resp.links.get("next", {}).get("url")
            url_path = self._relative_path(next_url) if next_url else None

    def paginate(self, path: str, **params: Any) -> Iterator[dict]:
        yield from self._iter_pages(path, params)

    # --------------------------------------------------------------- usuario

    def current_user(self) -> dict:
        return self.get("/user")

    # ------------------------------------------------------------ repositorios

    def list_repositories(self, explicit: list[str]) -> list[str]:
        if explicit:
            repos: list[str] = []
            for full_name in explicit:
                data = self.get(f"/repos/{full_name}")
                repos.append(data["full_name"])
            return sorted(repos)

        repos = []
        for repo in self.paginate(
            "/user/repos",
            affiliation="owner,collaborator,organization_member",
            sort="full_name",
        ):
            if repo.get("archived") or repo.get("fork"):
                continue
            permissions = repo.get("permissions") or {}
            if not permissions.get("push"):
                continue
            repos.append(repo["full_name"])
        return sorted(repos)

    # ---------------------------------------------------------------- PRs

    def open_pull_requests(self, full_name: str) -> Iterator[dict]:
        return self.paginate(f"/repos/{full_name}/pulls", state="open", sort="updated")

    def pull_request(self, full_name: str, number: int) -> dict:
        return self.get(f"/repos/{full_name}/pulls/{number}")

    def issue_comments(self, full_name: str, number: int) -> Iterator[dict]:
        return self.paginate(f"/repos/{full_name}/issues/{number}/comments")

    def review_comments(self, full_name: str, number: int) -> Iterator[dict]:
        return self.paginate(f"/repos/{full_name}/pulls/{number}/comments")

    def commit_time(self, full_name: str, sha: str) -> str:
        data = self.get(f"/repos/{full_name}/commits/{sha}")
        commit = data.get("commit") or {}
        return (commit.get("committer") or {}).get("date") or (commit.get("author") or {}).get("date")

    # --------------------------------------------------------------- checks

    def checks_report(self, full_name: str, sha: str) -> dict:
        check_runs = list(
            self._iter_pages(
                f"/repos/{full_name}/commits/{sha}/check-runs", {"per_page": 100}, "check_runs"
            )
        )
        combined = self.get(f"/repos/{full_name}/commits/{sha}/status")
        return {
            "check_runs": check_runs,
            "combined_state": combined.get("state"),
            "statuses": combined.get("statuses", []),
        }

    # ---------------------------------------------------------------- merge

    def merge_pull_request(self, full_name: str, number: int, method: str, expected_sha: str) -> dict:
        return self._request(
            "PUT",
            f"/repos/{full_name}/pulls/{number}/merge",
            json={"merge_method": method, "sha": expected_sha},
        ).json()

    def delete_branch(self, full_name: str, branch: str) -> None:
        self._request("DELETE", f"/repos/{full_name}/git/refs/heads/{branch}")
