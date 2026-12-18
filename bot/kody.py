"""Lógica de detección de revisiones de Kody (Kody AI, kodus.io) sobre un PR.

Señales verificadas contra PRs reales (repo `kodus-e2e/tiny-url`, diciembre 2026):

* Kody publica SIEMPRE un comentario de finalización cuando acaba la revisión,
  haya hallazgos o no. El comentario contiene el marcador HTML oculto
  ``<!-- kody-codereview-completed-<id>`` y el título ``## Code Review Completed!``.
* Los hallazgos son comentarios en línea (review comments) con el badge
  ``img.shields.io/badge/kody-code--review-...`` y la severidad en el badge
  ``severity_level-<nivel>`` (p. ej. ``severity_level-high``).
* En instalaciones self-hosted el autor es un usuario normal (p. ej.
  ``kody-bot-admin``), no una cuenta ``[bot]``, por lo que la detección se basa
  en los marcadores del contenido. El filtro por autor es opcional.

Condición de auto-merge: existe una finalización de Kody posterior al último
commit de la rama del PR y no quedan hallazgos activos de Kody.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

SEVERITY_RE = re.compile(r"severity[_-]level-([A-Za-z]+)")

# Cuerpo de la variante "revisión limpia" del comentario de finalización de Kody.
# Real (ES): "# Revisión de Kody completada / **¡Grandes noticias!** 🎉 / No se encontraron problemas..."
# En instancias en inglés: "Great news! ... no issues were found...".
CLEAN_COMPLETION_RE = re.compile(
    r"grandes noticias|great news|no issues|no problems|"
    r"no se (encontraron|han encontrado) problemas|sin problemas",
    re.IGNORECASE,
)


def is_clean_completion(comment: dict | None, pattern: re.Pattern[str] | None = None) -> bool:
    """El último comentario de finalización de Kody concluye explícitamente sin problemas.

    Cuando Kody re-revisa tras aplicar/corregir hallazgos, publica esta variante
    aunque los comentarios inline de ciclos anteriores sigan visibles en el PR:
    quedan sustituidos por esa conclusión.
    """
    if comment is None:
        return False
    body = comment.get("body") or ""
    regex = pattern or CLEAN_COMPLETION_RE
    return bool(regex.search(body))


@dataclass(frozen=True)
class Decision:
    should_merge: bool
    reason: str


def parse_github_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def author_matches(comment: dict, authors: list[str]) -> bool:
    if not authors:
        return True
    login = ((comment.get("user") or {}).get("login") or "").lower()
    return login in authors


def is_completion_comment(comment: dict, marker: str) -> bool:
    body = comment.get("body") or ""
    return marker in body


def latest_completion(
    comments: list[dict], marker: str, authors: list[str] | None = None
) -> dict | None:
    """Comentario de finalización de Kody más reciente (y opcionalmente del autor dado)."""
    candidates = [
        c
        for c in comments
        if is_completion_comment(c, marker) and author_matches(c, authors or [])
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda c: parse_github_time(c.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
    )


def finding_severity(body: str | None) -> str | None:
    if not body:
        return None
    match = SEVERITY_RE.search(body)
    return match.group(1).lower() if match else None


def is_active_finding(
    comment: dict,
    finding_marker: str,
    ignore_severities: list[str] | None = None,
    head_sha: str | None = None,
) -> bool:
    """Un hallazgo de Kody vigente: badge de Kody, en el commit actual y severidad bloqueante.

    Un comentario inline es obsoleto (no bloquea) si ``position`` es ``None``
    (el diff cambió, o es una respuesta de hilo sin posición en el diff); en
    ese caso Kody re-revisará y publicará hallazgos nuevos. Si se conoce el
    SHA head del PR, un comentario anclado a otro commit tampoco bloquea.
    """
    body = comment.get("body") or ""
    if finding_marker not in body:
        return False
    if comment.get("position") is None:
        return False  # obsoleto o respuesta de hilo: Kody re-revisará
    commit_id = comment.get("commit_id")
    if head_sha and commit_id and commit_id != head_sha:
        return False  # anclado a un commit anterior al head actual
    severity = finding_severity(body)
    if severity and severity in (ignore_severities or []):
        return False
    return True


def active_findings(
    review_comments: list[dict],
    finding_marker: str,
    ignore_severities: list[str] | None = None,
    authors: list[str] | None = None,
    head_sha: str | None = None,
) -> list[dict]:
    return [
        c
        for c in review_comments
        if is_active_finding(c, finding_marker, ignore_severities, head_sha)
        and author_matches(c, authors or [])
    ]


def completion_is_fresh(completion: dict | None, head_commit_time: str | None) -> bool:
    """La revisión de Kody debe ser posterior (o simultánea) al último commit del PR."""
    if completion is None or head_commit_time is None:
        return False
    reviewed_at = parse_github_time(completion.get("created_at"))
    pushed_at = parse_github_time(head_commit_time)
    if reviewed_at is None or pushed_at is None:
        return False
    return reviewed_at >= pushed_at


def effective_findings(
    findings: list[dict],
    completion: dict | None,
    clean_pattern: re.Pattern[str] | None = None,
) -> list[dict]:
    """Hallazgos que bloquean el merge tras aplicar la conclusión del último ciclo.

    Si la última revisión de Kody concluyó limpia ("¡Grandes noticias! / no
    issues found"), los hallazgos de ciclos anteriores quedan sustituidos y
    solo bloquean los publicados en esa misma conclusión o después de ella.
    """
    if not findings or completion is None:
        return findings
    if not is_clean_completion(completion, clean_pattern):
        return findings
    cutoff = parse_github_time(completion.get("created_at"))
    if cutoff is None:
        return findings
    return [
        f
        for f in findings
        if (parse_github_time(f.get("created_at")) or cutoff) >= cutoff
    ]


def decide(
    pr: dict,
    head_commit_time: str | None,
    completion: dict | None,
    findings: list[dict],
    checks_ok: bool,
    checks_reason: str,
) -> Decision:
    """Decisión de auto-merge puramente funcional (sin I/O), testeable."""
    if pr.get("state") != "open":
        return Decision(False, f"el PR no está abierto (estado={pr.get('state')})")
    if pr.get("draft"):
        return Decision(False, "el PR está en borrador")
    if pr.get("mergeable") is False:
        return Decision(False, "el PR tiene conflictos de merge")

    if completion is None:
        return Decision(False, "sin revisión de Kody (no hay comentario de finalización)")
    if not completion_is_fresh(completion, head_commit_time):
        return Decision(False, "revisión de Kody anterior al último commit: esperando re-revisión")
    if findings:
        severities = ", ".join(filter(None, (finding_severity(c.get("body")) for c in findings)))
        return Decision(False, f"{len(findings)} hallazgo(s) activo(s) de Kody (severidad: {severities or 'n/d'})")
    if not checks_ok:
        return Decision(False, f"checks no superados: {checks_reason}")

    return Decision(True, "revisión de Kody limpia y checks OK")
