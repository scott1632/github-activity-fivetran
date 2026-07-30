import json
from pathlib import Path

import pytest
from fivetran_connector_sdk import Logging

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _initialize_sdk_logging():
    """connector.update() calls Logging.info(), but Logging.LOG_LEVEL is only
    ever set by the SDK's own runner (debug()/run()) -- calling update()
    directly in a unit test, without going through that harness, raises a
    TypeError comparing None to a Level otherwise."""
    Logging.LOG_LEVEL = Logging.Level.INFO


def load_fixture(name: str):
    with open(FIXTURES_DIR / name) as f:
        return json.load(f)


@pytest.fixture
def repo_fixture():
    return load_fixture("repo.json")


@pytest.fixture
def commits_page1():
    return load_fixture("commits_page1.json")


@pytest.fixture
def commits_page2():
    return load_fixture("commits_page2.json")


@pytest.fixture
def pulls_page1():
    return load_fixture("pulls_page1.json")


@pytest.fixture
def issues_page1():
    return load_fixture("issues_page1.json")
