"""Orquestación: evalúa cada PR abierto y ejecuta el merge cuando procede."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .config import Config
from .github_client import ApiError, GitHubClient, RateLimitedError
from .kody import active_findings, decide, effective_findings, finding_severity, latest_completion

LOG = logging.getLogger(__name__)

FAILED_CHECK_CONCLUSIONS = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}


@dataclass(frozen=True)
class MergeResult:
    repo: str
    number: int
    title: str
    action: str  # merged | skipped | dry_run | error
    reason: str


def evaluate_checks(report: dict) -> tuple[bool, str]:
    """Evalúa check runs + estados de commit de un SHA. (True, motivo) si todo OK."""
    runs = report.get("check_runs") or []
    for run in runs:
        conclusion = run.get("conclusion")
        if conclusion in FAILED_CHECK_CONCLUSIONS:
            return False, f"check fallido: {run.get('name')}"
        if conclusion is None:
            return False, f"check en progreso: {run.get('name')}"

    # La API de commit status devuelve state="pending" con la lista vacía
    # cuando nadie ha publicado estados para ese SHA: en ese caso no bloquea.
    statuses = report.get("statuses") or []
    state = report.get("combined_state")
    if statuses:
        if state == "pending":
            return False, "commit status pendiente"
        if state in ("failure", "error"):
            return False, f"commit status {state}"

    return True, "todos los checks OK" if runs else "sin checks configurados"


class AutoMerger:
    def __init__(self, client: GitHubClient, config: Config) -> None:
        self._client = client
        self._cfg = config

    def process_pull_request(self, full_name: str, pr_stub: dict) -> MergeResult:
        number = pr_stub["number"]
        title = (pr_stub.get("title") or "")[:80]
        base = MergeResult(full_name, number, title, "skipped", "")

        try:
            return self._process(full_name, pr_stub, base)
        except RateLimitedError:
            raise
        except ApiError as exc:
            if exc.status in (405, 409):
                # 405: merge no permitido (protección de rama, aprobaciones requeridas...)
                # 409: la rama head cambió mientras se intentaba mergear
                return MergeResult(full_name, number, title, "skipped", str(exc))
            LOG.warning("Error de API en %s#%s: %s", full_name, number, exc)
            return MergeResult(full_name, number, title, "error", str(exc))
        except Exception as exc:  # no dejar que un PR rompa el ciclo
            LOG.exception("Error inesperado en %s#%s", full_name, number)
            return MergeResult(full_name, number, title, "error", str(exc))

    def _process(self, full_name: str, pr_stub: dict, base: MergeResult) -> MergeResult:
        cfg = self._cfg
        number = pr_stub["number"]
        pr = self._client.pull_request(full_name, number)

        head_sha = (pr.get("head") or {}).get("sha") or ""
        try:
            head_time = self._client.commit_time(full_name, head_sha) if head_sha else None
        except ApiError as exc:
            return MergeResult(
                base.repo, number, base.title, "skipped",
                f"no se pudo obtener la fecha del commit head: {exc}",
            )

        comments = list(self._client.issue_comments(full_name, number))
        review_comments = list(self._client.review_comments(full_name, number))
        completion = latest_completion(comments, cfg.completion_marker, cfg.kodus_authors)
        findings = effective_findings(
            active_findings(
                review_comments, cfg.finding_marker, cfg.ignore_severities, cfg.kodus_authors, head_sha
            ),
            completion,
            cfg.clean_pattern,
        )

        if cfg.require_checks_pass and head_sha:
            checks = self._client.checks_report(full_name, head_sha)
            checks_ok, checks_reason = evaluate_checks(checks)
        else:
            checks_ok, checks_reason = True, "comprobación de checks desactivada"

        decision = decide(pr, head_time, completion, findings, checks_ok, checks_reason)
        if not decision.should_merge:
            return MergeResult(base.repo, number, base.title, "skipped", decision.reason)

        if cfg.dry_run:
            LOG.info("[DRY-RUN] %s#%s mergeable: %s", full_name, number, decision.reason)
            return MergeResult(base.repo, number, base.title, "dry_run", decision.reason)

        result = self._client.merge_pull_request(
            full_name, number, cfg.merge_method, head_sha
        )
        merged = bool(result.get("merged"))
        if merged:
            LOG.info("MERGEADO %s#%s (%s): %s", full_name, number, cfg.merge_method, base.title)
            if cfg.delete_branch_after_merge:
                self._try_delete_branch(full_name, pr)
            return MergeResult(base.repo, number, base.title, "merged", decision.reason)
        return MergeResult(
            base.repo, number, base.title, "error",
            f"GitHub no mergeó el PR: {result.get('message', 'sin detalle')}",
        )

    def _try_delete_branch(self, full_name: str, pr: dict) -> None:
        head = pr.get("head") or {}
        branch = head.get("ref")
        head_repo = (head.get("repo") or {}).get("full_name")
        if not branch or head_repo != full_name:
            return  # rama de un fork: no se borra desde el repo base
        try:
            self._client.delete_branch(full_name, branch)
            LOG.info("Rama %s borrada en %s", branch, full_name)
        except ApiError as exc:
            LOG.warning("No se pudo borrar la rama %s en %s: %s", branch, full_name, exc)
