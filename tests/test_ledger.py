import pytest

from gma.ledger import Ledger, format_value


def ledger():
    lg = Ledger()
    lg.add("merged", 1234, "count")
    lg.add("median", 22.7089, "hours")
    lg.add("rate", 87.755, "percent")
    lg.allow("How did acme/web do between 2026-01-01 and 2026-03-31? Top 5 please.")
    return lg


def test_render_uses_application_formatting():
    text = ledger().render("Merged [[f1]] PRs, median [[f2]], rate [[f3]].")
    assert text == "Merged 1,234 PRs, median 22.7 hours, rate 87.8%."


@pytest.mark.parametrize("draft", [
    "Merged [[f1]] PRs.",
    "Between 2026-01-01 and 2026-03-31, acme/web merged [[f1]].",
    "Here are the top 5: [[f1]].",
    "No figures here at all.",
])
def test_grounded_drafts_pass(draft):
    assert ledger().violations(draft) == []


@pytest.mark.parametrize("draft", [
    "Merged 1234 PRs.",                  # right value, but typed by the model
    "Merged [[f1]] PRs, about 12% up.",  # invented percent
    "Merged [[f9]] PRs.",                # citation that does not exist
    "Roughly twenty hours.",             # spelled-out quantity
    "Merged 1,300.",                     # rounded
    "It took 22.7 hours.",               # copied by hand instead of cited
])
def test_ungrounded_drafts_are_rejected(draft):
    assert ledger().violations(draft)


def test_identifiers_with_digits_are_not_numbers():
    assert ledger().violations("See metric p50_hours and repo acme/web2, fact [[f2]].") == []


def test_no_data_is_stated_not_zero():
    assert format_value(None, "hours") == "no data"


def test_fallback_lists_only_computed_facts():
    text = ledger().fallback()
    assert "1,234" in text and "22.7 hours" in text
