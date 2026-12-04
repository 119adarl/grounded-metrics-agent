"""Command line: gma seed | ask | ingest | eval."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import db, evals, seed

DEFAULT_DB = Path("metrics.db")
NO_CREDENTIALS = "No Anthropic credentials found. Set ANTHROPIC_API_KEY or run `ant auth login`."


def _client():
    """The SDK client, or None if no credentials are configured (the SDK itself raises a bare TypeError)."""
    import anthropic

    client = anthropic.Anthropic()
    if client.api_key is None and client.auth_token is None and getattr(client, "credentials", None) is None:
        return None
    return client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gma", description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="create the database with the synthetic sample data")
    p = sub.add_parser("ingest", help="load real PRs from a public GitHub repository")
    p.add_argument("repo", help="owner/name")
    p.add_argument("--pages", type=int, default=3)
    p = sub.add_parser("ask", help="ask a question (needs Anthropic credentials)")
    p.add_argument("question")
    p.add_argument("--trace", action="store_true", help="show tool calls and rejected drafts")
    p = sub.add_parser("eval", help="run the eval suite")
    p.add_argument("--live", action="store_true", help="use the real model instead of scripted turns")
    p.add_argument("--only", help="run one live case by id")
    p.add_argument("--model")
    args = parser.parse_args(argv)

    if args.cmd == "seed":
        if Path(args.db).exists():
            Path(args.db).unlink()
        print(f"seeded {seed.seed(db.connect(args.db))} pull requests into {args.db}")
        return 0

    if args.cmd == "ingest":
        from .ingest import ingest
        print(f"loaded {ingest(db.connect(args.db), args.repo, args.pages)} pull requests from {args.repo}")
        return 0

    if args.cmd == "ask":
        import anthropic

        from .agent import Agent
        if not Path(args.db).exists():
            print(f"{args.db} not found; run `gma seed` or `gma ingest owner/repo` first", file=sys.stderr)
            return 2
        client = _client()
        if client is None:
            print(NO_CREDENTIALS, file=sys.stderr)
            return 2
        try:
            answer = Agent(client, db.connect(args.db)).ask(args.question)
        except anthropic.AuthenticationError:
            print("No valid Anthropic credentials. Set ANTHROPIC_API_KEY or run `ant auth login`.", file=sys.stderr)
            return 2
        except anthropic.RateLimitError:
            print("Rate limited by the API; try again shortly.", file=sys.stderr)
            return 1
        except anthropic.APIStatusError as exc:
            print(f"API error {exc.status_code}: {exc.message}", file=sys.stderr)
            return 1
        except anthropic.APIConnectionError:
            print("Could not reach the API.", file=sys.stderr)
            return 1
        if args.trace:
            for call in answer.tool_calls:
                print(f"  tool {call.name} {call.input}{' (error)' if call.is_error else ''}", file=sys.stderr)
            for draft, problems in answer.rejected_drafts:
                print(f"  rejected draft: {draft!r}\n    because it {'; '.join(problems)}", file=sys.stderr)
            print(f"  status={answer.status} turns={answer.turns} tokens={answer.input_tokens}+{answer.output_tokens}",
                  file=sys.stderr)
        print(answer.text)
        return 0

    if args.cmd == "eval":
        if args.live:
            client = _client()
            if client is None:
                print(NO_CREDENTIALS, file=sys.stderr)
                return 2
            results = evals.run_live(only=args.only, model=args.model, client=client)
        else:
            results = evals.run_scripted()
        print(evals.report(results))
        print(f"\nfull transcripts: {evals.save(results, 'live' if args.live else 'scripted')}")
        return 0 if all(r.passed for r in results) else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
