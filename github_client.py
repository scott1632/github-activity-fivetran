"""GitHub REST API client: pagination, retry/backoff, and rate-limit handling.

Kept separate from connector.py so it can be unit tested without importing
the Fivetran SDK, and so the resilience logic (the part with actual bugs to
have) is isolated from the schema/upsert plumbing.
"""

from __future__ import annotations

import time
from typing import Any, Iterator, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

GITHUB_API_BASE = "https://api.github.com"


class GitHubClient:
    def __init__(self, token: str, session: Optional[requests.Session] = None) -> None:
        self._session = session or self._build_session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )

    @staticmethod
    def _build_session() -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=3,
            backoff_factor=2,
            status_forcelist=(500, 502, 503, 504),
            allowed_methods=("GET",),
        )
        session.mount("https://", HTTPAdapter(max_retries=retry))
        return session

    def _get(self, url: str, params: Optional[dict[str, Any]] = None) -> requests.Response:
        response = self._session.get(url, params=params, timeout=30)
        if response.status_code in (403, 429) and response.headers.get("X-RateLimit-Remaining") == "0":
            reset_at = int(response.headers.get("X-RateLimit-Reset", time.time() + 60))
            sleep_for = max(reset_at - time.time(), 1)
            time.sleep(sleep_for)
            response = self._session.get(url, params=params, timeout=30)
        response.raise_for_status()
        return response

    def _paginate(self, url: str, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        next_url: Optional[str] = url
        next_params: Optional[dict[str, Any]] = dict(params)
        while next_url:
            response = self._get(next_url, params=next_params)
            yield from response.json()
            next_url = response.links.get("next", {}).get("url")
            next_params = None  # the `next` link is already a fully-formed URL with query params

    def get_repo(self, repo_full_name: str) -> dict[str, Any]:
        return self._get(f"{GITHUB_API_BASE}/repos/{repo_full_name}").json()

    def list_commits(self, repo_full_name: str, since: Optional[str] = None) -> Iterator[dict[str, Any]]:
        params: dict[str, Any] = {"per_page": 100}
        if since:
            params["since"] = since
        yield from self._paginate(f"{GITHUB_API_BASE}/repos/{repo_full_name}/commits", params)

    def list_issues(self, repo_full_name: str, since: Optional[str] = None) -> Iterator[dict[str, Any]]:
        """The `/issues` endpoint also returns pull requests; callers filter those out."""
        params: dict[str, Any] = {"per_page": 100, "state": "all"}
        if since:
            params["since"] = since
        yield from self._paginate(f"{GITHUB_API_BASE}/repos/{repo_full_name}/issues", params)

    def list_pull_requests(
        self, repo_full_name: str, updated_since: Optional[str] = None
    ) -> Iterator[dict[str, Any]]:
        """
        GitHub's `/pulls` endpoint has no `since` filter (unlike `/issues` and
        `/commits`), so incremental sync is done client-side: page through
        results sorted by `updated` descending and stop as soon as a row's
        `updated_at` is no newer than the last checkpoint.
        """
        params = {"per_page": 100, "state": "all", "sort": "updated", "direction": "desc"}
        for pr in self._paginate(f"{GITHUB_API_BASE}/repos/{repo_full_name}/pulls", params):
            if updated_since and pr["updated_at"] <= updated_since:
                return
            yield pr
