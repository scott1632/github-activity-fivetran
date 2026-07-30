"""Fivetran Connector SDK entrypoint: syncs GitHub repo activity into 4 tables
(repos, commits, pull_requests, issues) for a configurable list of repos.

`schema()` declares the tables/keys; `update()` does the actual sync and is
the only place with GitHub-shaped logic (pagination/retry/rate-limits live in
github_client.py so they can be unit tested independently of the SDK).
"""

from __future__ import annotations

from fivetran_connector_sdk import Connector
from fivetran_connector_sdk import Logging as log
from fivetran_connector_sdk import Operations as op

from github_client import GitHubClient


def schema(configuration: dict) -> list[dict]:
    return [
        {"table": "repos", "primary_key": ["repo_name"]},
        {"table": "commits", "primary_key": ["repo_name", "sha"]},
        {"table": "pull_requests", "primary_key": ["repo_name", "number"]},
        {"table": "issues", "primary_key": ["repo_name", "number"]},
    ]


def _repo_row(repo_full_name: str, repo: dict) -> dict:
    return {
        "repo_name": repo_full_name,
        "description": repo.get("description"),
        "default_branch": repo.get("default_branch"),
        "visibility": repo.get("visibility"),
        "stargazer_count": repo.get("stargazers_count"),
        "topics": ",".join(repo.get("topics", [])),
    }


def _commit_row(repo_full_name: str, commit: dict) -> dict:
    commit_detail = commit.get("commit", {})
    git_author = commit_detail.get("author") or {}
    return {
        "repo_name": repo_full_name,
        "sha": commit["sha"],
        "author_name": git_author.get("name"),
        "author_email": git_author.get("email"),
        "authored_at": git_author.get("date"),
        "message": commit_detail.get("message"),
        "github_login": (commit.get("author") or {}).get("login"),
    }


def _pull_request_row(repo_full_name: str, pr: dict) -> dict:
    return {
        "repo_name": repo_full_name,
        "number": pr["number"],
        "title": pr.get("title"),
        "state": pr.get("state"),
        "author_login": (pr.get("user") or {}).get("login"),
        "created_at": pr.get("created_at"),
        "updated_at": pr.get("updated_at"),
        "merged_at": pr.get("merged_at"),
        "closed_at": pr.get("closed_at"),
    }


def _issue_row(repo_full_name: str, issue: dict) -> dict:
    return {
        "repo_name": repo_full_name,
        "number": issue["number"],
        "title": issue.get("title"),
        "state": issue.get("state"),
        "author_login": (issue.get("user") or {}).get("login"),
        "created_at": issue.get("created_at"),
        "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
    }


def update(configuration: dict, state: dict):
    client = GitHubClient(token=configuration["github_token"])
    repos = [r.strip() for r in configuration["repos"].split(",") if r.strip()]

    for repo_full_name in repos:
        repo_state = state.get(repo_full_name, {})
        log.info(f"Syncing {repo_full_name}")

        repo = client.get_repo(repo_full_name)
        yield op.upsert(table="repos", data=_repo_row(repo_full_name, repo))

        commits_since = repo_state.get("commits_since")
        latest_commit_ts = commits_since
        for commit in client.list_commits(repo_full_name, since=commits_since):
            yield op.upsert(table="commits", data=_commit_row(repo_full_name, commit))
            authored_at = (commit.get("commit", {}).get("author") or {}).get("date")
            if authored_at and (latest_commit_ts is None or authored_at > latest_commit_ts):
                latest_commit_ts = authored_at

        prs_since = repo_state.get("prs_updated_since")
        latest_pr_ts = prs_since
        for pr in client.list_pull_requests(repo_full_name, updated_since=prs_since):
            yield op.upsert(table="pull_requests", data=_pull_request_row(repo_full_name, pr))
            if latest_pr_ts is None or pr["updated_at"] > latest_pr_ts:
                latest_pr_ts = pr["updated_at"]

        issues_since = repo_state.get("issues_since")
        latest_issue_ts = issues_since
        for issue in client.list_issues(repo_full_name, since=issues_since):
            if "pull_request" in issue:
                continue  # /issues also returns PRs; those are synced separately above
            yield op.upsert(table="issues", data=_issue_row(repo_full_name, issue))
            if issue["updated_at"] and (latest_issue_ts is None or issue["updated_at"] > latest_issue_ts):
                latest_issue_ts = issue["updated_at"]

        state[repo_full_name] = {
            "commits_since": latest_commit_ts,
            "prs_updated_since": latest_pr_ts,
            "issues_since": latest_issue_ts,
        }
        yield op.checkpoint(state)


connector = Connector(update=update, schema=schema)

if __name__ == "__main__":
    # Prefer the `fivetran debug` CLI (it loads configuration.json
    # automatically). Connector.debug() does NOT do that on its own when
    # called directly -- configuration must be passed in explicitly, or
    # update() fails with a bare KeyError on "github_token".
    import json

    with open("configuration.json") as config_file:
        local_configuration = json.load(config_file)
    connector.debug(configuration=local_configuration)
