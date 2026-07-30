"""Unit tests for connector.update()'s own logic: routing rows to the right
table, filtering PR-shaped rows out of /issues, and computing the per-repo
checkpoint state. GitHubClient itself is faked out here (it's covered by
test_github_client.py) so these tests only exercise connector.py's code.
"""

import connector


class FakeGitHubClient:
    def __init__(self, repo_fixture, commits_page1, pulls_page1, issues_page1):
        self._repo_fixture = repo_fixture
        self._commits = commits_page1
        self._prs = pulls_page1[:2]  # simulate the client having already applied its own cutoff
        self._issues = issues_page1

    def get_repo(self, repo_full_name):
        return self._repo_fixture

    def list_commits(self, repo_full_name, since=None):
        yield from self._commits

    def list_pull_requests(self, repo_full_name, updated_since=None):
        yield from self._prs

    def list_issues(self, repo_full_name, since=None):
        yield from self._issues


class FakeOperations:
    def upsert(self, table, data):
        return ("upsert", table, data)

    def checkpoint(self, state):
        return ("checkpoint", state)


def test_update_routes_rows_filters_prs_out_of_issues_and_checkpoints(
    monkeypatch, repo_fixture, commits_page1, pulls_page1, issues_page1
):
    fake_client = FakeGitHubClient(repo_fixture, commits_page1, pulls_page1, issues_page1)
    monkeypatch.setattr(connector, "GitHubClient", lambda token: fake_client)
    monkeypatch.setattr(connector, "op", FakeOperations())

    configuration = {"github_token": "fake-token", "repos": "acme/widgets"}
    operations = list(connector.update(configuration, {}))

    upserts = [op for op in operations if op[0] == "upsert"]
    checkpoints = [op for op in operations if op[0] == "checkpoint"]

    tables_synced = [table for (_, table, _) in upserts]
    assert tables_synced == ["repos", "commits", "commits", "pull_requests", "pull_requests", "issues"]

    issue_rows = [data for (_, table, data) in upserts if table == "issues"]
    assert [row["number"] for row in issue_rows] == [7]  # the PR-shaped issue (#12) is filtered out

    assert len(checkpoints) == 1
    state = checkpoints[0][1]["acme/widgets"]
    assert state["commits_since"] == "2026-07-21T09:30:00Z"
    assert state["prs_updated_since"] == "2026-07-22T16:00:00Z"
    assert state["issues_since"] == "2026-07-20T09:00:00Z"


def test_update_carries_forward_prior_state_as_the_since_cursor(monkeypatch, repo_fixture):
    calls = {}

    class RecordingClient:
        def get_repo(self, repo_full_name):
            return repo_fixture

        def list_commits(self, repo_full_name, since=None):
            calls["commits_since"] = since
            return iter([])

        def list_pull_requests(self, repo_full_name, updated_since=None):
            calls["prs_updated_since"] = updated_since
            return iter([])

        def list_issues(self, repo_full_name, since=None):
            calls["issues_since"] = since
            return iter([])

    monkeypatch.setattr(connector, "GitHubClient", lambda token: RecordingClient())
    monkeypatch.setattr(connector, "op", FakeOperations())

    prior_state = {
        "acme/widgets": {
            "commits_since": "2026-07-01T00:00:00Z",
            "prs_updated_since": "2026-07-02T00:00:00Z",
            "issues_since": "2026-07-03T00:00:00Z",
        }
    }
    configuration = {"github_token": "fake-token", "repos": "acme/widgets"}
    list(connector.update(configuration, prior_state))

    assert calls == {
        "commits_since": "2026-07-01T00:00:00Z",
        "prs_updated_since": "2026-07-02T00:00:00Z",
        "issues_since": "2026-07-03T00:00:00Z",
    }
