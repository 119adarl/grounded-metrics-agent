import statistics

import pytest

from gma import metrics
from gma.evals import fresh_db


@pytest.fixture(scope="module")
def conn():
    return fresh_db()


def rows(conn, where="1=1"):
    return conn.execute(f"SELECT * FROM pr_facts WHERE {where}").fetchall()


def one(conn, name, **kw):
    kw.setdefault("repo", None)
    kw.setdefault("start", "2026-01-01")
    kw.setdefault("end", "2026-06-30")
    return metrics.compute(conn, metrics.all_metrics(conn)[name], **kw)[0].value


def test_counts_match_raw_rows(conn):
    assert one(conn, "prs_opened") == len(rows(conn)) == 590
    assert one(conn, "prs_merged") == len(rows(conn, "merged_at IS NOT NULL AND merged_at < '2026-07-01'"))


def test_median_matches_python(conn):
    hours = [r["hours_to_merge"] for r in rows(conn, "repo='acme/api' AND merged_at < '2026-07-01'")
             if r["hours_to_merge"] is not None]
    assert one(conn, "median_hours_to_merge", repo="acme/api") == pytest.approx(statistics.median(hours))


def test_merge_rate_excludes_open(conn):
    done = rows(conn, "state != 'open'")
    assert one(conn, "merge_rate") == pytest.approx(100 * sum(r["is_merged"] for r in done) / len(done))


def test_window_is_inclusive(conn):
    day = "2026-06-12"
    expected = len(rows(conn, f"substr(created_at,1,10)='{day}'"))
    assert expected > 0
    assert one(conn, "prs_opened", start=day, end=day) == expected


def test_group_by_month_sums_to_total(conn):
    spec = metrics.BUILTIN["prs_opened"]
    monthly = metrics.compute(conn, spec, repo="acme/web", start="2026-01-01", end="2026-06-30", group_by="month")
    assert [r.group for r in monthly] == [f"2026-0{m}" for m in range(1, 7)]
    assert sum(r.value for r in monthly) == one(conn, "prs_opened", repo="acme/web")


def test_empty_window_reports_no_data_not_zero(conn):
    assert one(conn, "median_hours_to_merge", start="2030-01-01", end="2030-01-02") is None
    assert one(conn, "prs_merged", start="2030-01-01", end="2030-01-02") == 0


@pytest.mark.parametrize("kw", [
    {"start": "last week"}, {"start": "2026-06-30", "end": "2026-01-01"}, {"repo": "nope/none"},
    {"group_by": "title"},
])
def test_bad_arguments_are_rejected(conn, kw):
    with pytest.raises(metrics.MetricError):
        one(conn, "prs_opened", **kw)


def good_spec(**over):
    spec = {"name": "big_merged", "description": "x", "aggregate": "count", "field": None,
            "date_field": "merged_at", "unit": "count", "filters": [{"field": "size", "op": "gt", "value": "500"}]}
    spec.update(over)
    return spec


def test_custom_metric_round_trip():
    conn = fresh_db()
    metrics.save_custom(conn, good_spec())
    expected = len(rows(conn, "size > 500 AND merged_at IS NOT NULL AND merged_at < '2026-07-01'"))
    assert one(conn, "big_merged") == expected


@pytest.mark.parametrize("over", [
    {"name": "x; DROP TABLE repos"},
    {"name": "prs_merged"},
    {"aggregate": "exec"},
    {"aggregate": "avg", "field": "title"},
    {"aggregate": "avg", "field": "size) FROM repos; --"},
    {"date_field": "created_at; DELETE FROM repos"},
    {"filters": [{"field": "1=1 OR size", "op": "gt", "value": "1"}]},
    {"filters": [{"field": "size", "op": "gt; --", "value": "1"}]},
    {"filters": [{"field": "size", "op": "gt", "value": "1 OR 1=1"}]},
    {"unit": "dollars"},
])
def test_spec_cannot_smuggle_sql(over):
    conn = fresh_db()
    with pytest.raises(metrics.MetricError):
        metrics.save_custom(conn, good_spec(**over))
    assert len(conn.execute("SELECT * FROM repos").fetchall()) == 3


def test_filter_text_value_is_bound_not_interpolated():
    conn = fresh_db()
    metrics.save_custom(conn, good_spec(filters=[{"field": "author", "op": "eq", "value": "x' OR '1'='1"}]))
    assert one(conn, "big_merged") == 0
