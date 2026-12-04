"""Metric definitions and the only code that turns rows into numbers.

A metric is a small declarative spec (aggregate + field + filters + date field).
Built-in and user-defined metrics use the same spec, and specs compile to
parameterised SQL over the `pr_facts` view. No SQL ever comes from the model.
"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import date

AGGREGATES = {"count", "sum", "avg", "median", "min", "max", "distinct_count", "pct_true"}
NUMERIC_FIELDS = {"hours_to_merge", "hours_to_first_review", "size", "additions", "deletions", "is_merged"}
TEXT_FIELDS = {"author", "state"}
FILTER_OPS = {"eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
DATE_FIELDS = {"created_at", "merged_at", "closed_at"}
GROUPS = {"none": None, "author": "author", "month": "substr({date_field}, 1, 7)", "repo": "repo"}
UNITS = {"count", "hours", "lines", "percent"}
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")


class MetricError(ValueError):
    """Raised for an invalid spec or invalid query arguments. The message is safe to show the model."""


@dataclass(frozen=True)
class Filter:
    field: str
    op: str
    value: str | float | int


@dataclass(frozen=True)
class MetricSpec:
    name: str
    description: str
    aggregate: str
    field: str | None
    date_field: str
    unit: str
    filters: tuple[Filter, ...] = field(default_factory=tuple)

    def to_json(self) -> str:
        return json.dumps({
            "name": self.name, "description": self.description, "aggregate": self.aggregate,
            "field": self.field, "date_field": self.date_field, "unit": self.unit,
            "filters": [{"field": f.field, "op": f.op, "value": f.value} for f in self.filters],
        })


def validate_spec(raw: dict) -> MetricSpec:
    name = str(raw.get("name", ""))
    if not NAME_RE.match(name):
        raise MetricError("name must be snake_case, 3-41 characters, starting with a letter")
    aggregate = raw.get("aggregate")
    if aggregate not in AGGREGATES:
        raise MetricError(f"aggregate must be one of {sorted(AGGREGATES)}")
    fld = raw.get("field")
    if aggregate == "count":
        fld = None
    elif aggregate == "distinct_count":
        if fld not in TEXT_FIELDS:
            raise MetricError(f"distinct_count needs a text field: {sorted(TEXT_FIELDS)}")
    elif aggregate == "pct_true":
        if fld != "is_merged":
            raise MetricError("pct_true only supports the field is_merged")
    elif fld not in NUMERIC_FIELDS:
        raise MetricError(f"{aggregate} needs a numeric field: {sorted(NUMERIC_FIELDS)}")
    date_field = raw.get("date_field")
    if date_field not in DATE_FIELDS:
        raise MetricError(f"date_field must be one of {sorted(DATE_FIELDS)}")
    unit = raw.get("unit")
    if unit not in UNITS:
        raise MetricError(f"unit must be one of {sorted(UNITS)}")
    filters = []
    for f in raw.get("filters") or []:
        if f.get("field") not in NUMERIC_FIELDS | TEXT_FIELDS:
            raise MetricError(f"filter field must be one of {sorted(NUMERIC_FIELDS | TEXT_FIELDS)}")
        if f.get("op") not in FILTER_OPS:
            raise MetricError(f"filter op must be one of {sorted(FILTER_OPS)}")
        value = f.get("value")
        if f["field"] in NUMERIC_FIELDS:
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise MetricError(f"filter on {f['field']} needs a number") from None
        else:
            value = str(value)
            if f["op"] not in ("eq", "ne"):
                raise MetricError(f"filter on {f['field']} only supports eq and ne")
        filters.append(Filter(f["field"], f["op"], value))
    return MetricSpec(name, str(raw.get("description", ""))[:300], aggregate, fld, date_field, unit, tuple(filters))


def _b(name, description, aggregate, fld, date_field, unit, filters=()):
    return MetricSpec(name, description, aggregate, fld, date_field, unit, tuple(filters))


BUILTIN: dict[str, MetricSpec] = {m.name: m for m in [
    _b("prs_opened", "Pull requests opened in the window.", "count", None, "created_at", "count"),
    _b("prs_merged", "Pull requests merged in the window.", "count", None, "merged_at", "count"),
    _b("median_hours_to_merge", "Median hours from open to merge, for PRs merged in the window.",
       "median", "hours_to_merge", "merged_at", "hours"),
    _b("median_hours_to_first_review", "Median hours from open to first review, for PRs opened in the window.",
       "median", "hours_to_first_review", "created_at", "hours"),
    _b("merge_rate", "Share of finished PRs (merged or closed) opened in the window that were merged.",
       "pct_true", "is_merged", "created_at", "percent", [Filter("state", "ne", "open")]),
    _b("active_authors", "Distinct PR authors who opened a PR in the window.",
       "distinct_count", "author", "created_at", "count"),
    _b("median_pr_size", "Median lines changed (additions + deletions) for PRs opened in the window.",
       "median", "size", "created_at", "lines"),
]}


def all_metrics(conn: sqlite3.Connection) -> dict[str, MetricSpec]:
    out = dict(BUILTIN)
    for row in conn.execute("SELECT spec_json FROM custom_metrics ORDER BY name"):
        spec = validate_spec(json.loads(row["spec_json"]))
        out[spec.name] = spec
    return out


def save_custom(conn: sqlite3.Connection, raw: dict) -> MetricSpec:
    spec = validate_spec(raw)
    if spec.name in BUILTIN:
        raise MetricError(f"{spec.name} is a built-in metric and cannot be redefined")
    conn.execute("INSERT OR REPLACE INTO custom_metrics (name, spec_json) VALUES (?, ?)", (spec.name, spec.to_json()))
    conn.commit()
    return spec


def _parse_date(value: str, label: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise MetricError(f"{label} must be a date like 2026-03-31") from None


def _aggregate(spec: MetricSpec, values: list) -> float | int | None:
    if spec.aggregate == "count":
        return len(values)
    if spec.aggregate == "distinct_count":
        return len(set(values))
    if not values:
        return None
    if spec.aggregate == "sum":
        return sum(values)
    if spec.aggregate == "avg":
        return sum(values) / len(values)
    if spec.aggregate == "median":
        return statistics.median(values)
    if spec.aggregate == "min":
        return min(values)
    if spec.aggregate == "max":
        return max(values)
    if spec.aggregate == "pct_true":
        return 100.0 * sum(values) / len(values)
    raise MetricError(f"unknown aggregate {spec.aggregate}")


@dataclass(frozen=True)
class Result:
    group: str | None
    value: float | int | None
    rows: int


def compute(conn: sqlite3.Connection, spec: MetricSpec, *, repo: str | None, start: str, end: str,
            group_by: str = "none") -> list[Result]:
    """Compute one metric. Dates are inclusive. Returns one Result, or one per group."""
    start, end = _parse_date(start, "start"), _parse_date(end, "end")
    if start > end:
        raise MetricError("start must not be after end")
    if group_by not in GROUPS:
        raise MetricError(f"group_by must be one of {sorted(GROUPS)}")
    if repo is not None and not conn.execute("SELECT 1 FROM repos WHERE full_name = ?", (repo,)).fetchone():
        raise MetricError(f"unknown repo {repo!r}; call list_repos")

    select_value = spec.field if spec.field else "1"
    group_expr = GROUPS[group_by]
    group_sql = group_expr.format(date_field=spec.date_field) if group_expr else "NULL"
    where = [f"{spec.date_field} >= ?", f"{spec.date_field} < date(?, '+1 day')"]
    params: list = [start, end]
    if repo is not None:
        where.append("repo = ?")
        params.append(repo)
    if spec.field:
        where.append(f"{spec.field} IS NOT NULL")
    for f in spec.filters:
        where.append(f"{f.field} {FILTER_OPS[f.op]} ?")
        params.append(f.value)
    # Every identifier above comes from the allow-lists at the top of this file; values are bound.
    sql = f"SELECT {group_sql} AS g, {select_value} AS v FROM pr_facts WHERE {' AND '.join(where)}"
    buckets: dict[str | None, list] = {}
    for row in conn.execute(sql, params):
        buckets.setdefault(row["g"], []).append(row["v"])
    if group_by == "none":
        values = buckets.get(None, [])
        return [Result(None, _aggregate(spec, values), len(values))]
    results = [Result(str(g), _aggregate(spec, v), len(v)) for g, v in buckets.items()]
    if group_by == "month":
        results.sort(key=lambda r: r.group)
    else:
        results.sort(key=lambda r: (-(r.value or 0), r.group))
    return results[:12]
