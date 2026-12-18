"""Configuración del bot a partir de variables de entorno."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un entero, recibido: {raw!r}") from exc


def _env_list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]


def _env_str(name: str, default: str) -> str:
    """Valor de entorno recortado; cadena vacía o en blanco -> default."""
    raw = os.getenv(name, "").strip()
    return raw if raw else default


MERGE_METHODS = ("merge", "squash", "rebase")


@dataclass(frozen=True)
class Config:
    github_token: str
    github_api_url: str
    repositories: list[str]
    kodus_authors: list[str]
    completion_marker: str
    finding_marker: str
    clean_pattern: re.Pattern[str]
    ignore_severities: list[str]
    poll_interval_seconds: int
    merge_method: str
    delete_branch_after_merge: bool
    require_checks_pass: bool
    dry_run: bool
    healthcheck_port: int
    log_level: str

    @classmethod
    def from_env(cls) -> "Config":
        token = os.getenv("GITHUB_TOKEN", "").strip()
        if not token:
            raise ValueError(
                "GITHUB_TOKEN es obligatorio: PAT con acceso de lectura a los repositorios "
                "y permiso para mergear PRs (repo / pull requests)."
            )

        api_url = os.getenv("GITHUB_API_URL", "https://api.github.com").strip().rstrip("/")

        method = os.getenv("MERGE_METHOD", "squash").strip().lower()
        if method not in MERGE_METHODS:
            raise ValueError(
                f"MERGE_METHOD debe ser uno de {list(MERGE_METHODS)}, recibido: {method!r}"
            )

        interval = _env_int("POLL_INTERVAL_SECONDS", 300)
        if interval < 10:
            raise ValueError("POLL_INTERVAL_SECONDS debe ser >= 10 para no saturar la API.")

        return cls(
            github_token=token,
            github_api_url=api_url,
            repositories=_env_list("GITHUB_REPOSITORIES"),
            kodus_authors=[a.lower() for a in _env_list("KODUS_AUTHORS")],
            completion_marker=os.getenv(
                "KODUS_COMPLETION_MARKER", "kody-codereview-completed-"
            ).strip(),
            finding_marker=os.getenv(
                "KODUS_FINDING_MARKER", "img.shields.io/badge/kody-code--review"
            ).strip(),
            clean_pattern=re.compile(
                _env_str(
                    "KODUS_CLEAN_PATTERN",
                    r"^[#*\s¡!]*(grandes noticias|great news)[ 🎉!*]*$",
                ),
                re.IGNORECASE | re.MULTILINE,
            ),
            ignore_severities=[s.lower() for s in _env_list("KODUS_IGNORE_SEVERITIES")],
            poll_interval_seconds=interval,
            merge_method=method,
            delete_branch_after_merge=_env_bool("DELETE_BRANCH_AFTER_MERGE", False),
            require_checks_pass=_env_bool("REQUIRE_CHECKS_PASS", True),
            dry_run=_env_bool("DRY_RUN", False),
            healthcheck_port=_env_int("HEALTHCHECK_PORT", 8080),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
