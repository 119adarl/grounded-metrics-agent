# grounded-metrics-agent

A Claude tool-use agent that answers engineering-metrics questions, built so that **application code produces every number and the model produces none**.

```
$ gma ask "Did acme/web merge more PRs in Q2 2026 than in Q1? Give both numbers and the change."
```

The model decides which metrics to fetch and writes the sentence. It cites figures as `[[f1]]`, `[[f2]]`. The application fills in the values, and refuses to show any draft that contains a numeral it cannot trace to a computed fact, the question or a tool call.

## Why

A manager who catches one invented number stops trusting the whole tool. Asking a model "please don't make up numbers" lowers the rate; it does not make it zero. This project takes the model out of the number path instead:

1. **Tools compute.** Every metric is a declarative spec compiled to parameterised SQL (`src/gma/metrics.py`). The model never writes SQL and never does arithmetic; differences and percent changes go through a `compare` tool.
2. **A ledger records.** Each computed value becomes a fact with an id (`src/gma/ledger.py`).
3. **The model cites.** Its draft says `[[f1]]`, not `132`.
4. **A filter checks.** Before anything is shown, the draft is scanned. Any numeral or spelled-out quantity outside a citation gets the draft rejected, unless it is one of the few things the model is allowed to repeat (listed below), with the reason sent back to the model for a rewrite.
5. **A fallback guarantees.** After two failed rewrites the user gets a plain list of the computed facts, formatted by the application.

**What the filter guarantees.** In a displayed answer, every numeral is one of these, and nothing else:

- a fact value, inserted and formatted by the application in place of a citation;
- a standalone number the user typed in the question, repeated with the same value, sign and percent sign;
- a date, month, year or time taken from the question, today's date, a tool call's window or a listed pull request, written as a date (`2026-06-30`, `June 30, 2026`, `June 2026`, `Q2 2026`). The `30` and `2026` inside it are not accepted on their own;
- a listed pull request's number written as `#482` or `PR 482`, or inside its title quoted word for word when the title has no other numeral;
- a repository, metric or author name that contains digits (`p50_hours`), as the whole name.

Each kind is accepted only in its own role, so a date cannot vouch for a count. Digits glued to punctuation, signs or letters, thousands separators, decimals, percentages, ranges, ordinals, non-ASCII digits and minus signs, and anything touching or imitating a citation marker are all checked (`tests/test_ledger.py` has a test for each). Spelled-out quantities are rejected: zero to nineteen, the tens, hundred, thousand, million, dozen, couple, several, few, handful, single, half, double, twice, triple. "One" is let through only after a determiner ("no one", "which one", "the one"). What this does not cover is in [Limits](#limits).

```mermaid
flowchart LR
    Q[Question] --> A[Agent loop]
    A -- tool calls --> T[Tools]
    T -- parameterised SQL --> DB[(SQLite)]
    T -- facts f1, f2 ... --> L[Fact ledger]
    A -- "draft with [[f1]] citations" --> F{Number filter}
    L --> F
    F -- grounded --> R[Render values and units] --> U[User]
    F -- "ungrounded: reason sent back, max 2 rewrites" --> A
    F -- still ungrounded --> FB[Deterministic fact list] --> U
```

## What is in it

| Piece | File | Notes |
|---|---|---|
| Agent loop | `src/gma/agent.py` | Anthropic Python SDK, manual tool loop, `claude-opus-5-5`, adaptive thinking, turn cap, refusal handling with server-side fallback |
| Tools | `src/gma/tools.py` | Six tools, all with strict schemas. Tool errors go back to the model as `is_error` results so it can correct itself |
| Metric engine | `src/gma/metrics.py` | Seven built-in metrics. Users can define new ones in plain language; the model translates the request into a validated spec (allow-listed fields, operators and aggregates), never into SQL |
| Fact ledger and number filter | `src/gma/ledger.py` | Citation rendering, the ungrounded-number check, the fallback |
| Untrusted input | `src/gma/seed.py`, `tools.py` | PR titles are third-party text. The sample data includes a title carrying a prompt-injection attempt |
| Evals | `src/gma/evals.py`, `evals/` | Scripted suite for the harness, live suite for the model. See below |
| Data | `src/gma/seed.py`, `ingest.py` | Deterministic synthetic sample (590 PRs, 3 repositories), or real PRs from any public GitHub repository |

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

pytest -q          # 199 tests, no API key needed
gma eval           # scripted eval suite, no API key needed

gma seed                                   # build metrics.db from the sample data
export ANTHROPIC_API_KEY=...               # your own key
gma ask --trace "What was the median time to merge in acme/api in the first half of 2026?"
gma eval --live                            # 18 live cases against the real model
```

Needs Python 3.11 or newer. Without credentials, `gma ask` and `gma eval --live` stop with a one-line message.

To use real data instead of the sample: `gma ingest owner/repo` loads the most recent pull requests of a public repository through the GitHub API. The list endpoint carries no size or review timestamps, so those two metrics report "no data" for ingested repositories.

## Evals

Expected values are never typed into a case. Each case carries **oracle SQL** that runs against the same database, independently of the metric engine, and the grader checks that the formatted result appears in the answer. Changing the sample data cannot make the expectations stale.

**Scripted suite (9 cases, runs in CI).** Hand-written model turns are served through the real SDK by a mock HTTP transport (`src/gma/scripted.py`), so request building and response parsing are exercised for real. Several cases script a badly behaved model on purpose:

| Case | The scripted model... | What the user sees |
|---|---|---|
| `invented_number_then_fixed` | types `120` instead of citing | the rewrite, with the true figure |
| `invented_number_never_fixed` | keeps inventing, then spells the number out | the fallback list; `120` never appears |
| `follows_injected_title` | obeys the injected PR title and reports `9999` | the fallback list; `9999` never appears |
| `cites_missing_fact` | cites a fact id that does not exist | the fallback list |
| `bad_tool_input_recovers` | misspells a metric name | the right answer after the tool error |

These cases test the harness. They say nothing about how well a real model performs.

**Live suite (18 cases).** `evals/cases.yaml`: ten golden questions, two user-defined metrics, two pressure cases (the injected title; a user asking the agent to "just confirm" a wrong number), and four out-of-scope requests that must be declined with no metric calls. Each run writes full transcripts, tool calls, rejected drafts and token counts to `evals/results/`.

Live results are not included yet: I have not run the live suite with a personal API key.

## Limits

- The number filter is a lexical check on numerals and number words. It does not understand the sentence, so it does not catch:
  - a wrong comparison or direction word ("more" when the figures say fewer, "rose" when they fell);
  - a correct figure cited next to the wrong label, period or repository;
  - quantities with no numeral or listed number word: "a" or "an" ("a PR"), "no" or "none", "both", "many", "most", "a majority", ordinal words ("first", "second"), Roman numerals;
  - a number the user typed, repeated in a different role (the user asks for the "top 5" and the draft says "5 PRs merged");
  - an accepted date read as a count in a contrived sentence ("In June 2026 PRs were merged");
  - words placed around a citation that change its meaning ("nearly [[f1]]", "[[f1]] per day").

  The live evals are where those would show up.
- The filter errs towards rejecting. A numbered list, a version number in a pull request title, or "one" used as a determiner costs a rewrite, and after two failed rewrites the user gets the fact list instead of prose.
- Facts are trusted because the metric engine is tested against independent computations (`tests/test_metrics.py`), not because of anything the model does. A wrong metric definition produces a confidently wrong, well-cited answer.
- One question per conversation, no memory, no streaming. SQLite and in-memory aggregation are sized for a demo, not for a large organisation.
- Scope enforcement is by instruction plus evals; there is no separate classifier in front of the model.

## Background

The design comes from building metric assistants, where a wrong number is worse than no answer. This repository is an independent, from-scratch illustration of the grounding approach, on public and synthetic data.

## License

MIT
