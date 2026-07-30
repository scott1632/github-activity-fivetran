import responses

from github_client import GITHUB_API_BASE, GitHubClient


def make_client():
    return GitHubClient(token="fake-token")


def test_retry_policy_is_configured_for_transient_server_errors():
    client = make_client()
    adapter = client._session.get_adapter(GITHUB_API_BASE)
    retry = adapter.max_retries
    assert retry.total == 3
    assert retry.backoff_factor == 2
    assert set(retry.status_forcelist) == {500, 502, 503, 504}


@responses.activate
def test_get_repo(repo_fixture):
    responses.add(
        responses.GET,
        f"{GITHUB_API_BASE}/repos/acme/widgets",
        json=repo_fixture,
        status=200,
    )
    client = make_client()
    repo = client.get_repo("acme/widgets")
    assert repo["full_name"] == "acme/widgets"


@responses.activate
def test_list_commits_follows_link_header_pagination(commits_page1, commits_page2):
    page1_url = f"{GITHUB_API_BASE}/repos/acme/widgets/commits"
    page2_url = f"{GITHUB_API_BASE}/repos/acme/widgets/commits?page=2"
    responses.add(
        responses.GET,
        page1_url,
        json=commits_page1,
        status=200,
        headers={"Link": f'<{page2_url}>; rel="next"'},
    )
    responses.add(responses.GET, page2_url, json=commits_page2, status=200)

    client = make_client()
    commits = list(client.list_commits("acme/widgets"))

    assert [c["sha"] for c in commits] == ["aaa111", "bbb222", "ccc333"]


@responses.activate
def test_get_waits_out_rate_limit_then_succeeds(monkeypatch, repo_fixture):
    sleep_calls = []
    monkeypatch.setattr("github_client.time.sleep", lambda seconds: sleep_calls.append(seconds))

    url = f"{GITHUB_API_BASE}/repos/acme/widgets"
    responses.add(
        responses.GET,
        url,
        status=403,
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9999999999"},
        json={"message": "rate limited"},
    )
    responses.add(responses.GET, url, json=repo_fixture, status=200)

    client = make_client()
    repo = client.get_repo("acme/widgets")

    assert repo["full_name"] == "acme/widgets"
    assert len(sleep_calls) == 1
    assert sleep_calls[0] > 0


@responses.activate
def test_list_pull_requests_stops_at_client_side_incremental_cutoff(pulls_page1):
    responses.add(
        responses.GET,
        f"{GITHUB_API_BASE}/repos/acme/widgets/pulls",
        json=pulls_page1,
        status=200,
    )
    client = make_client()

    prs = list(client.list_pull_requests("acme/widgets", updated_since="2026-07-15T00:00:00Z"))

    assert [pr["number"] for pr in prs] == [12, 11]
