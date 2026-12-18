"""Tests de la lógica de detección de Kody con cuerpos reales capturados."""

from __future__ import annotations

from bot.kody import (
    active_findings,
    completion_is_fresh,
    decide,
    finding_severity,
    is_active_finding,
    latest_completion,
)

COMPLETION_MARKER = "kody-codereview-completed-"
FINDING_MARKER = "img.shields.io/badge/kody-code--review"

# Cuerpo real (recortado) del comentario de finalización publicado por Kody
COMPLETION_BODY = """## Code Review Completed! 🔥

The code review was successfully completed based on your current configurations.

<details>
<summary>Kody Guide: Usage and Configuration</summary>
...
</details>

<!-- kody-codereview-completed-1797507
"""

FINDING_BODY = """![kody code-review](https://img.shields.io/badge/kody-code--review-312B4B?labelColor=C9BBF2) ![Bug](https://img.shields.io/badge/Bug-B71C1C) ![high](https://img.shields.io/badge/severity_level-high-6B6B92)

**File contains pasted review prose instead of valid TypeScript module**
"""


def completion(created_at: str, author: str = "kody-bot-admin") -> dict:
    return {"user": {"login": author}, "created_at": created_at, "body": COMPLETION_BODY}


def finding(created_at: str = "2026-12-17T11:33:42Z", severity: str = "high") -> dict:
    body = FINDING_BODY.replace("severity_level-high", f"severity_level-{severity}")
    return {
        "user": {"login": "kody-bot-admin"},
        "created_at": created_at,
        "body": body,
        "position": 11,
        "original_position": 11,
    }


class TestCompletion:
    def test_detects_real_comment(self):
        assert latest_completion([completion("2026-12-17T11:31:58Z")], COMPLETION_MARKER)

    def test_returns_most_recent(self):
        old = completion("2026-12-17T11:30:33Z")
        new = completion("2026-12-17T11:31:58Z")
        assert latest_completion([old, new], COMPLETION_MARKER)["created_at"] == new["created_at"]

    def test_author_filter(self):
        kody = completion("2026-12-17T11:31:58Z")
        human = {"user": {"login": "eztornado"}, "created_at": "2026-12-17T12:00:00Z",
                 "body": COMPLETION_BODY}
        assert latest_completion([human], COMPLETION_MARKER, ["kody-bot-admin"]) is None
        assert latest_completion([human, kody], COMPLETION_MARKER, ["kody-bot-admin"]) == kody

    def test_none_without_marker(self):
        assert latest_completion([{"body": "hola", "created_at": "2026-12-17T11:31:58Z"}], COMPLETION_MARKER) is None


class TestFindings:
    def test_severity_extraction(self):
        assert finding_severity(FINDING_BODY) == "high"
        assert finding_severity("sin badge") is None

    def test_active_finding(self):
        assert is_active_finding(finding(), FINDING_MARKER)

    def test_outdated_finding_is_ignored(self):
        stale = finding()
        stale["position"] = None  # diff cambió: obsoleto
        assert not is_active_finding(stale, FINDING_MARKER)

    def test_thread_reply_without_positions_is_ignored(self):
        """Regresión Kody: respuesta de hilo (ambas posiciones null) no bloquea el merge."""
        reply = finding()
        reply["position"] = None
        reply["original_position"] = None
        assert not is_active_finding(reply, FINDING_MARKER)

    def test_finding_from_other_commit_is_ignored(self):
        old = finding()
        old["commit_id"] = "old-sha"
        assert not is_active_finding(old, FINDING_MARKER, head_sha="new-sha")

    def test_finding_on_head_commit_is_active(self):
        current = finding()
        current["commit_id"] = "head-sha"
        assert is_active_finding(current, FINDING_MARKER, head_sha="head-sha")

    def test_ignore_low_severity(self):
        low = finding(severity="low")
        assert not is_active_finding(low, FINDING_MARKER, ["low"])
        assert is_active_finding(low, FINDING_MARKER, [])

    def test_active_findings_filters_other_bots(self):
        other = finding()
        other["user"]["login"] = "dependabot[bot]"
        assert active_findings([other], FINDING_MARKER, [], ["kody-bot-admin"]) == []
        assert active_findings([finding()], FINDING_MARKER, [], ["kody-bot-admin"])


class TestFreshness:
    def test_fresh(self):
        assert completion_is_fresh(completion("2026-12-17T11:31:58Z"), "2026-12-17T11:30:00Z")

    def test_same_second_counts_as_fresh(self):
        assert completion_is_fresh(completion("2026-12-17T11:31:58Z"), "2026-12-17T11:31:58Z")

    def test_stale(self):
        assert not completion_is_fresh(completion("2026-12-17T11:31:58Z"), "2026-12-17T11:40:00Z")

    def test_missing_head_time_is_stale(self):
        assert not completion_is_fresh(completion("2026-12-17T11:31:58Z"), None)


class TestDecide:
    def base_pr(self, **overrides):
        pr = {"state": "open", "draft": False, "mergeable": True}
        pr.update(overrides)
        return pr

    def test_ready_to_merge(self):
        d = decide(self.base_pr(), "2026-12-17T11:30:00Z", completion("2026-12-17T11:31:58Z"), [], True, "ok")
        assert d.should_merge

    def test_no_completion(self):
        d = decide(self.base_pr(), "2026-12-17T11:30:00Z", None, [], True, "ok")
        assert not d.should_merge and "sin revisión" in d.reason

    def test_stale_completion_waits(self):
        d = decide(self.base_pr(), "2026-12-17T11:40:00Z", completion("2026-12-17T11:31:58Z"), [], True, "ok")
        assert not d.should_merge and "re-revisión" in d.reason

    def test_active_findings_block(self):
        d = decide(self.base_pr(), "2026-12-17T11:30:00Z", completion("2026-12-17T11:31:58Z"), [finding()], True, "ok")
        assert not d.should_merge and "hallazgo" in d.reason

    def test_failed_checks_block(self):
        d = decide(self.base_pr(), "2026-12-17T11:30:00Z", completion("2026-12-17T11:31:58Z"), [], False, "check fallido: ci")
        assert not d.should_merge and "checks" in d.reason

    def test_draft_and_conflicts_block(self):
        assert not decide(self.base_pr(draft=True), "2026-12-17T11:30:00Z", completion("2026-12-17T11:31:58Z"), [], True, "ok").should_merge
        assert not decide(self.base_pr(mergeable=False), "2026-12-17T11:30:00Z", completion("2026-12-17T11:31:58Z"), [], True, "ok").should_merge
