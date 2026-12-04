from datetime import date

import pytest

from gma import evals
from gma.agent import SYSTEM_PROMPT, Agent
from gma.scripted import ScriptedAPI
from gma.tools import TOOLS

CASES = evals.load_cases(evals.SCRIPTED_CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_scripted_case(case):
    conn = evals.fresh_db()
    answer = Agent(ScriptedAPI(case["turns"]).client(), conn, today=evals.EVAL_TODAY).ask(case["question"])
    result = evals.grade(case, answer, conn)
    assert result.passed, result.notes


def run(turns, question="How many PRs did acme/web merge in Q1 2026?"):
    api = ScriptedAPI(turns)
    answer = Agent(api.client(), evals.fresh_db(), today=date(2026, 7, 1)).ask(question)
    return api, answer


GET = {"tool": "get_metric", "input": {"metric": "prs_merged", "repo": "acme/web", "start": "2026-01-01",
                                        "end": "2026-03-31", "group_by": "none"}}


def test_request_shape_sent_by_the_sdk():
    api, _ = run([[GET], [{"text": "Merged [[f1]]."}]])
    first = api.requests[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"] == {"effort": "medium"}
    assert "temperature" not in first and "tool_choice" not in first
    assert first["system"] == SYSTEM_PROMPT and "2026-07-01" not in first["system"]
    assert first["messages"][0]["content"].startswith("Today is 2026-07-01.")


def test_tool_results_return_in_one_user_message_with_matching_ids():
    api, _ = run([[GET, {**GET, "input": {**GET["input"], "repo": "acme/api"}}], [{"text": "[[f1]] and [[f2]]."}]])
    results = api.requests[1]["messages"][-1]
    assert results["role"] == "user" and [b["type"] for b in results["content"]] == ["tool_result"] * 2
    sent_ids = [b["id"] for b in api.requests[1]["messages"][-2]["content"] if b["type"] == "tool_use"]
    assert [b["tool_use_id"] for b in results["content"]] == sent_ids


def test_rejection_message_tells_the_model_why():
    api, answer = run([[GET], [{"text": "Merged 120."}], [{"text": "Merged [[f1]]."}]])
    assert answer.status == "grounded" and len(answer.rejected_drafts) == 1
    assert "'120'" in api.requests[2]["messages"][-1]["content"]


def test_tool_error_is_reported_to_the_model_not_raised():
    api, answer = run([[{**GET, "input": {**GET["input"], "repo": "nope/none"}}], [GET], [{"text": "[[f1]]"}]])
    block = api.requests[1]["messages"][-1]["content"][0]
    assert block["is_error"] is True and "unknown repo" in block["content"]
    assert answer.status == "grounded" and answer.tool_calls[0].is_error


def test_runaway_tool_loop_stops():
    api, answer = run([[GET]] * 30)
    assert len(api.requests) == 10 and answer.status == "fallback"


def test_every_tool_schema_is_strict():
    for tool in TOOLS:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


LIST = {"tool": "list_pull_requests", "input": {"repo": "acme/web", "start": "2026-06-11", "end": "2026-06-11",
                                                "limit": 20}}


def listed_pull_request():
    return evals.fresh_db().execute(
        "SELECT number, title FROM pr_facts WHERE repo = 'acme/web' AND substr(created_at, 1, 10) = '2026-06-11'"
        " AND title LIKE 'Change %' LIMIT 1").fetchone()


def test_pull_requests_can_be_listed_by_reference_and_title():
    pr = listed_pull_request()
    _, answer = run([[LIST], [{"text": f"#{pr['number']} \"{pr['title']}\", opened 2026-06-11."}]],
                    question="List the PRs opened in acme/web on 2026-06-11.")
    assert answer.status == "grounded" and pr["title"] in answer.text


def test_pull_request_number_cannot_pose_as_a_count():
    pr = listed_pull_request()
    _, answer = run([[LIST]] + [[{"text": f"acme/web merged {pr['number']} pull requests."}]] * 3,
                    question="List the PRs opened in acme/web on 2026-06-11.")
    assert answer.status == "fallback" and len(answer.rejected_drafts) == 3


def test_tool_arguments_chosen_by_the_model_do_not_vouch_for_numbers():
    window = {**GET, "input": {**GET["input"], "start": "2026-01-20", "end": "2026-03-25"}}
    _, answer = run([[window], [{"text": "Merged 20."}], [{"text": "Merged 25."}], [{"text": "Merged 2026."}]])
    assert answer.status == "fallback" and len(answer.rejected_drafts) == 3
