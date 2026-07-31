# github-activity-fivetran

A custom [Fivetran Connector SDK](https://fivetran.com/docs/connectors/connector-sdk) connector, written in Python, that syncs GitHub repo activity — repos, commits, pull requests, and issues — into a Databricks Unity Catalog destination.

## Why this exists

Every ingestion path in this portfolio so far (`weather-data-demo/ingestion`, the data generators in `databricks-lakehouse-demo` and `retail-dimensional-model`) is a hand-written Python script talking directly to a source and a destination. None of them demonstrate a **managed EL tool** — the piece of the modern data stack that most data teams don't build themselves.

This repo is that piece. Rather than clicking through one of Fivetran's ~700 prebuilt connectors, it uses the **Connector SDK** to write a real one from scratch: pagination, retry/backoff, rate-limit handling, and incremental checkpointing, all unit tested. It's the EL half of a two-repo pipeline; the transform half lives in the sibling repo [`github-activity-dbt-databricks`](../github-activity-dbt-databricks), which builds staging/mart models on top of the raw tables this connector lands.

```mermaid
flowchart LR
    GH[GitHub REST API] -->|Connector SDK: connector.py| FT[Fivetran]
    FT -->|managed sync| DBX[(Databricks Unity Catalog<br/>main.github_activity_raw)]
    DBX -.->|consumed by| DBT[github-activity-dbt-databricks]
```

## What it syncs

| Table           | Grain                    | Notes                                                                 |
|-----------------|---------------------------|------------------------------------------------------------------------|
| `repos`         | one row per repo          | description, default branch, visibility, star count, topics           |
| `commits`       | one row per commit SHA    | incremental via GitHub's own `since` filter on commit date             |
| `pull_requests` | one row per PR number     | incremental client-side (see design notes) — includes cycle-time inputs |
| `issues`        | one row per issue number  | excludes PRs, which GitHub's `/issues` endpoint also returns            |

The repo list is configurable (`configuration.json`, `repos` key — a comma-separated string, since Fivetran configuration values must be flat strings). It defaults to `octocat/Hello-World,octocat/Spoon-Knife` — GitHub's own tiny demo repos, chosen for their trivial *commit* history (3 commits each) — see the note on repo choice further down for why that's a much smaller win than it sounds. Swapping in this portfolio's own repos once they're pushed to GitHub, or any larger repo you actually want activity data for, is a one-line config change.

Fivetran automatically adds `_fivetran_synced` / `_fivetran_deleted` to every table it lands — `github-activity-dbt-databricks` uses `_fivetran_synced` as both its incremental-model watermark and its `dbt source freshness` field, so the two repos are linked by more than just a README cross-reference.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp configuration.json.example configuration.json   # fill in a GitHub PAT
fivetran debug --configuration configuration.json    # runs the connector against a local simulated destination
```

(The venv isn't optional on Debian/Ubuntu-based systems — `pip install` at the system level fails with `error: externally-managed-environment`, PEP 668's guard against clobbering OS-managed Python packages.)

`fivetran debug` (installed by `fivetran-connector-sdk`) loads `configuration.json` automatically, spins up the connector as a local gRPC server, and runs it through Fivetran's own Java-based tester against a local DuckDB-backed destination — no live Fivetran account needed, and no separate Java install either (the tester bundles its own JRE, downloaded once from `fivetran/fivetran_sdk_tools` releases on first run). This is the same thing CI does. Deploying for real is a separate, manual step:

```bash
fivetran deploy --api-key <FIVETRAN_API_KEY> --destination <destination-name> --connection github_activity_raw --configuration configuration.json
```

## Querying the local sandbox

`fivetran debug` lands data in a real DuckDB file at `files/warehouse.db`, schema `tester` — it's not connected to anything, purely a local sandbox for testing the connector without a Fivetran account. Query it directly:

```bash
pip install duckdb
python3 -c "
import duckdb
con = duckdb.connect('files/warehouse.db', read_only=True)
print(con.sql('select repo_name, count(*) from tester.pull_requests group by 1'))
"
```

or with the `duckdb` CLI: `duckdb files/warehouse.db`, then `select * from tester.commits limit 10;`.

Run once against `dbt-labs/dbt-core` and `databricks/databricks-sdk-py` (an earlier, larger default repo list — see the note on repo choice below), this actually landed **11,442 commits**, **7,378 pull requests**, and **9,068 issues** — confirmed by querying the sandbox after a real sync, not just asserted. The current default repos (`octocat/Hello-World`, `octocat/Spoon-Knife`) will land a handful of rows in each table instead, in a couple of seconds.

## Deploying for real (Fivetran → Databricks)

`fivetran debug`'s sandbox never touches a real warehouse. To actually land data in Databricks:

1. **Add a Databricks destination in Fivetran**: sign up at fivetran.com (free tier is enough), then add a destination with your workspace hostname, a SQL warehouse HTTP path, a personal access token, and catalog `main`.
2. **Get a Fivetran API key**: from the dashboard's account/API settings, generate an API key + secret. The page shows three separate values — **API Key**, **API Secret**, and **Base64-encoded API key** — and it's specifically the third one `--api-key` expects, not the raw key by itself and not something you manually combine. Using the plain API Key alone produces a bare `Forbidden` on upload with no other hint of what's wrong, confirmed the hard way.
3. **Deploy this connector**, from this repo:
   ```bash
   export FIVETRAN_API_KEY=<the combined base64 string from the dashboard>
   fivetran deploy --api-key $FIVETRAN_API_KEY --destination <destination-name> --connection github_activity_raw --configuration configuration.json
   ```
   `--connection` *is* the destination schema name (Fivetran's own CLI help calls it "Connection name (aka 'destination schema')") — there's no separate prompt for it, and it must be `github_activity_raw` to match what `github-activity-dbt-databricks/models/staging/sources.yml` expects. It also has stricter naming rules than a repo/table name: lowercase letters, digits, and underscores only — no hyphens, no uppercase (confirmed the hard way: `github-activity` was rejected outright with `SEVERE: Connection name ... is invalid`).
4. **Trigger a sync** from the Fivetran dashboard.
5. Once data has landed in `main.github_activity_raw`, switch to the sibling repo and run the transform:
   ```bash
   cd ../github-activity-dbt-databricks
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   dbt deps
   export DBT_DATABRICKS_HOST=<workspace-host>
   export DBT_DATABRICKS_HTTP_PATH=<sql-warehouse-http-path>
   export DBT_DATABRICKS_TOKEN=<personal-access-token>
   dbt build
   ```
   Then query `main.github_activity_marts.fact_pull_requests` etc. in a Databricks SQL editor.

(Steps 1-4 are documented from Fivetran's CLI/docs, and both `fivetran debug`'s local sandbox and `fivetran deploy` against a real account have been verified end-to-end for real. If something here doesn't match what you see, trust the Fivetran dashboard over this README.)

### Resolved issue: `fivetran deploy` failed with `Forbidden` on SDK 1.4.5

Deploying initially failed at the upload stage with a bare `SEVERE Fivetran-Connector-SDK: Unable to upload the project, failed with error: Forbidden` — reproduced identically across three attempts, surviving an API-key-format fix, a dedicated Connector SDK system key, and confirming both the destination name and Account Administrator role were correct. A Fivetran support ticket identified the root cause: **SDK version 1.4.5 was too old**. Upgrading to the latest (`fivetran-connector-sdk==2.10.4` at the time) resolved it immediately — `fivetran deploy` succeeded on the next attempt with no other changes.

`scripts/load_sandbox_to_databricks.py` still exists in this repo as the fallback that unblocked the transform-layer demo while this was being diagnosed — it loads `fivetran debug`'s local sandbox data (`files/warehouse.db`) straight into `main.github_activity_raw`, bypassing `fivetran deploy` entirely. It's no longer necessary now that deploy works, but is kept around and documented (`pip install -r requirements-dev.txt`, then `python scripts/load_sandbox_to_databricks.py` with the same `DBT_DATABRICKS_*` env vars as the dbt repo) as a quick way to reload sandbox data without waiting on a real sync.

**Why the default repos changed from `dbt-labs/dbt-core` to `octocat/Hello-World`/`octocat/Spoon-Knife` — and why that turned out to be a smaller win than expected.** `dbt-core` proved the connector handles pagination and rate limits against a genuinely large, real-world repo (11k+ commits, 7k+ PRs), rather than a toy example, but a first sync with no `since` cutoff has to walk that entire history before finishing, which took several minutes and burned a meaningful chunk of an hourly rate limit. Switching the default to GitHub's own tiny demo repos was meant to fix that — except a from-scratch sync of just those two still took **14.5 minutes and landed 39,663 rows**, confirmed by actually running it. `Hello-World`/`Spoon-Knife` do have a trivial *commit* history (3 commits each), but they're GitHub's official "fork this and open a PR" tutorial repos, so beginners have piled up **1,718 PRs / 8,145 issues** on `Hello-World` and **36,232 PRs / 3,424 issues** on `Spoon-Knife` — table-specific volume the commit count gives no hint of. The lesson generalizes: "small repo" isn't one number, and assuming commit count is a proxy for total sync volume is exactly the kind of assumption real connector work exposes as wrong. Point `configuration.json`'s `repos` field at `dbt-labs/dbt-core` when you specifically want to see the connector handle large *commit* volume instead.

## Design notes

**Why a custom connector instead of a prebuilt one.** Fivetran has no first-party GitHub connector aimed at this kind of activity analytics, but more importantly: configuring a prebuilt connector demonstrates clicking through a UI, while writing one demonstrates the actual engineering — pagination, backoff, checkpointing — that a data engineer is expected to reason about.

**Why no separate `contributors` table.** A contributor is just the set of distinct authors across `commits`/`pull_requests`/`issues`. Materializing it here would be a redundant, un-testable copy of data already present in three other tables — it's built downstream instead, in `github-activity-dbt-databricks`'s `dim_contributor` model, where it belongs as a transform, not an extract.

**Why `/pulls` incremental sync is client-side.** GitHub's `/repos/{o}/{r}/commits` and `/issues` endpoints both support a `since` query parameter, but `/pulls` doesn't. `github_client.py`'s `list_pull_requests` instead pages through results sorted by `updated` descending and stops as soon as a row's `updated_at` is no newer than the last checkpoint — the same outcome as a `since` filter, implemented by hand because the API doesn't offer one. This is exactly the kind of API-shape inconsistency real connectors have to work around, and it's covered by `tests/test_github_client.py`.

**Why `requirements.txt` only lists `urllib3`.** Fivetran's production runtime already bundles `fivetran_connector_sdk` and `requests` — `fivetran debug` actively warns (SEVERE) if either is listed in `requirements.txt`, since a stale pinned copy could shadow the version Fivetran actually runs against. `urllib3` is imported directly in `github_client.py` (for the `Retry` adapter), so it does need to be declared. Everything only needed for local development — `pytest`, `ruff`, `responses`, `pipreqs` (see below), and the SDK/`requests` themselves for local runs — lives in `requirements-dev.txt` instead, the same split `weather-data-demo` already uses for its own dev-only tooling.

**Why `pipreqs` has to be installed even though nothing imports it.** `fivetran debug` shells out to `pipreqs` to cross-check `requirements.txt` against the project's actual imports, and fails with a bare `FileNotFoundError` if it's missing from `PATH` — an easy-to-miss undocumented prerequisite, confirmed by actually running `fivetran debug` locally while building this repo (it also does not auto-load `configuration.json` merely from its presence — `--configuration configuration.json` must be passed explicitly, another behavior only surfaced by running it for real rather than reading docs).

**Why `fivetran deploy`'s "missing dependency" prompt gets declined.** `fivetran deploy` (SDK 2.x) scans every `.py` file it packages — not just `connector.py`/`github_client.py` — and, on this repo, flags `duckdb`, `databricks-sql-connector`, `pytest`, and `responses` as undeclared, because `tests/` and `scripts/load_sandbox_to_databricks.py` get swept into the same package. None of those are actual connector runtime dependencies (`schema()`/`update()` never import them), so the prompt is declined rather than added to `pyproject.toml`. Worth noting the scanner isn't perfectly reliable either: it identified `databricks-sql-connector`'s `databricks.sql` import as the unrelated PyPI package literally named `databricks`, which would install the wrong thing if it were ever accepted.

**Why `fivetran debug` counts as real CI, not just a lint pass.** Unlike deploying to a live Fivetran connection, `fivetran debug` runs the actual `schema()`/`update()` functions against a local DuckDB-backed simulated destination — no Fivetran account, destination, or configured repo secret needed. CI writes a throwaway `configuration.json` using GitHub Actions' own automatically-provided `secrets.GITHUB_TOKEN` (read-only, always present, no setup required) and runs `fivetran debug` against the real GitHub API — the same "hit the real external dependency in CI" pattern `weather-data-demo`'s `dbt-ci.yml` uses against the Open-Meteo API, but here it needs zero configured secrets to do it.

## Testing

```bash
pytest -v          # all unit tests — mocked HTTP, no network, no token required
ruff check .
```

(`pyproject.toml` sets `pythonpath = ["."]` for pytest — without it, plain `pytest` can't import root-level `connector`/`github_client` modules, though `python -m pytest` happens to work anyway since `-m` already prepends the cwd to `sys.path`. Confirmed both ways while building this.)

`tests/test_github_client.py` covers pagination via the `Link` header, the retry policy configuration (3 attempts, exponential backoff, 5xx status codes), rate-limit wait-and-retry behavior, and the client-side incremental cutoff for pull requests — all against recorded fixture payloads in `tests/fixtures/`, not live API calls.

## Related repos

- [`github-activity-dbt-databricks`](../github-activity-dbt-databricks) — transforms the raw tables this connector lands into a dimensional model, with incremental models, an SCD snapshot, a dbt exposure, and dbt unit tests.
- [`weather-data-demo`](../weather-data-demo) — this portfolio's other ingestion example, a hand-written script rather than a managed EL tool; a useful point of contrast.
