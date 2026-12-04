"""Load real pull requests from a public GitHub repository into the database."""

from __future__ import annotations

import os
import sqlite3

import httpx2 as httpx

from .db import upsert_repo

API = "https://api.github.com"


def ingest(conn: sqlite3.Connection, full_name: str, max_pages: int = 3) -> int:
    """Fetch up to max_pages x 100 most recently created PRs. Set GITHUB_TOKEN for a higher rate limit.

    The list endpoint has no size or review data, so additions, deletions and first_review_at
    stay empty; size and review metrics will report "no data" for ingested repositories.
    """
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "grounded-metrics-agent"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    repo_id = upsert_repo(conn, full_name)
    count = 0
    with httpx.Client(headers=headers, timeout=30) as client:
        for page in range(1, max_pages + 1):
            resp = client.get(f"{API}/repos/{full_name}/pulls",
                              params={"state": "all", "sort": "created", "direction": "desc",
                                      "per_page": 100, "page": page})
            resp.raise_for_status()
            items = resp.json()
            if not items:
                break
            for pr in items:
                state = "merged" if pr.get("merged_at") else pr["state"]
                conn.execute(
                    "INSERT OR REPLACE INTO pull_requests (repo_id, number, title, author, state, created_at,"
                    " first_review_at, merged_at, closed_at, additions, deletions)"
                    " VALUES (?,?,?,?,?,?,NULL,?,?,NULL,NULL)",
                    (repo_id, pr["number"], pr["title"], (pr.get("user") or {}).get("login", "unknown"),
                     state, pr["created_at"], pr.get("merged_at"), pr.get("closed_at")))
                count += 1
    conn.commit()
    return count
