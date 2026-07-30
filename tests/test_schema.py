from connector import schema


def test_schema_declares_all_four_tables():
    tables = {t["table"] for t in schema({})}
    assert tables == {"repos", "commits", "pull_requests", "issues"}


def test_schema_primary_keys():
    by_table = {t["table"]: t["primary_key"] for t in schema({})}
    assert by_table["repos"] == ["repo_name"]
    assert by_table["commits"] == ["repo_name", "sha"]
    assert by_table["pull_requests"] == ["repo_name", "number"]
    assert by_table["issues"] == ["repo_name", "number"]
