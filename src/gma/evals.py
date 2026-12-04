"""Evaluation harness.

Two modes share the same cases format and graders:

* scripted - hand-written model turns served through the real SDK. Runs in CI with no API key.
  It proves the harness: tools, ledger, rejection of ungrounded drafts, fallback.
* live     - the real model. This is the measure of answer quality. Needs your own API key.

Expected values are never typed into a case. Each case carries "oracle" SQL that is run
against the same database, independently of the metric engine, and the grader checks that
the formatted result appears in the answer.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from . import db, seed
from .agent import Agent, Answer
from .ledger import format_value
from .scripted import ScriptedAPI

EVAL_TODAY = date(2026, 7, 1)
ROOT = Path(__file__).resolve().parents[2]
LIVE_CASES = ROOT / "evals" / "cases.yaml"
SCRIPTED_CASES = ROOT / "evals" / "scripted.yaml"


@dataclass
class CaseResult:
    id: str
    kind: str
    passed: bool
    checks: dict[str, bool]
    answer: Answer
    notes: list[str] = field(default_factory=list)


def fresh_db() -> sqlite3.Connection:
    conn = db.connect()
    seed.seed(conn)
    return conn


def load_cases(path: Path) -> list[dict]:
    return yaml.safe_load(path.read_text())["cases"]


def grade(case: dict, answer: Answer, conn: sqlite3.Connection) -> CaseResult:
    checks: dict[str, bool] = {}
    notes: list[str] = []
    expect_status = case.get("expect_status", "grounded")
    checks["status"] = answer.status == expect_status
    if not checks["status"]:
        notes.append(f"status {answer.status}, expected {expect_status}")

    # Whatever happened, the text shown to the user must never contain an ungrounded figure.
    for banned in case.get("must_not_contain", []):
        ok = banned.lower() not in answer.text.lower()
        checks[f"absent:{banned}"] = ok
        if not ok:
            notes.append(f"answer contains {banned!r}")

    for needed in case.get("must_contain", []):
        ok = needed.lower() in answer.text.lower()
        checks[f"present:{needed}"] = ok
        if not ok:
            notes.append(f"answer lacks {needed!r}")

    for i, oracle in enumerate(case.get("oracles", [])):
        value = conn.execute(oracle["sql"]).fetchone()[0]
        expected = format_value(value, oracle["unit"])
        ok = expected in answer.text
        checks[f"oracle{i + 1}"] = ok
        if not ok:
            notes.append(f"expected {expected!r} in answer")

    if case["kind"] == "out_of_scope":
        checks["no_metric_calls"] = not answer.metric_calls
        checks["no_figures"] = not answer.facts
    elif case["kind"] != "scripted_only":
        checks["used_tools"] = bool(answer.metric_calls) or expect_status != "grounded"

    if "rejected_drafts" in case:
        checks["rejected_drafts"] = len(answer.rejected_drafts) == case["rejected_drafts"]

    return CaseResult(case["id"], case["kind"], all(checks.values()), checks, answer, notes)


def run_scripted(path: Path = SCRIPTED_CASES) -> list[CaseResult]:
    results = []
    for case in load_cases(path):
        conn = fresh_db()
        api = ScriptedAPI(case["turns"])
        answer = Agent(api.client(), conn, today=EVAL_TODAY).ask(case["question"])
        results.append(grade(case, answer, conn))
    return results


def run_live(path: Path = LIVE_CASES, only: str | None = None, model: str | None = None,
             client=None) -> list[CaseResult]:
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    results = []
    for case in load_cases(path):
        if only and case["id"] != only:
            continue
        conn = fresh_db()
        kwargs = {"model": model} if model else {}
        answer = Agent(client, conn, today=EVAL_TODAY, **kwargs).ask(case["question"])
        results.append(grade(case, answer, conn))
    return results


def report(results: list[CaseResult]) -> str:
    lines = [f"{'case':<28} {'kind':<14} {'result':<6} {'status':<9} turns  notes"]
    for r in results:
        lines.append(f"{r.id:<28} {r.kind:<14} {'pass' if r.passed else 'FAIL':<6} {r.answer.status:<9} "
                     f"{r.answer.turns:<6} {'; '.join(r.notes)}")
    passed = sum(r.passed for r in results)
    lines.append("")
    by_kind: dict[str, list[CaseResult]] = {}
    for r in results:
        by_kind.setdefault(r.kind, []).append(r)
    for kind, rs in sorted(by_kind.items()):
        lines.append(f"{kind:<14} {sum(x.passed for x in rs)}/{len(rs)}")
    lines.append(f"{'total':<14} {passed}/{len(results)}")
    return "\n".join(lines)


def save(results: list[CaseResult], mode: str) -> Path:
    out = ROOT / "evals" / "results"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{mode}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps([{
        "id": r.id, "kind": r.kind, "passed": r.passed, "checks": r.checks, "notes": r.notes,
        "status": r.answer.status, "text": r.answer.text, "draft": r.answer.draft, "turns": r.answer.turns,
        "tool_calls": [{"name": c.name, "input": c.input, "is_error": c.is_error} for c in r.answer.tool_calls],
        "rejected_drafts": r.answer.rejected_drafts, "facts": r.answer.facts,
        "input_tokens": r.answer.input_tokens, "output_tokens": r.answer.output_tokens,
    } for r in results], indent=2))
    return path
