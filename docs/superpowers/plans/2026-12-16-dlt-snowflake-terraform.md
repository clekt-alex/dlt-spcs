# dlt on Snowflake with Terraform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run scheduled CSV and API dlt pipelines inside Snowflake, with each pipeline defined by one YAML file and deployed by Terraform.

**Architecture:** A Python runner in one shared image reads its config from `PIPELINE_CONFIG` and builds a dlt source. Terraform reads `pipelines/<environment>/*.yaml` and creates a task, network rule, access integration and secrets for each file. Each task starts a Snowpark Container Services job with an inline specification.

**Tech Stack:** Python 3.14, uv, dlt 1.33, pytest, DuckDB (tests only), Docker, GitHub Actions, Terraform 1.14+, `snowflakedb/snowflake` provider.

**Spec:** `docs/superpowers/specs/2026-12-16-dlt-snowflake-terraform-design.md`

## Global Constraints

- Provider `snowflakedb/snowflake` `~> 2.25`; Terraform `>= 1.14`; commit `.terraform.lock.hcl`.
- `preview_features_enabled = ["snowflake_external_access_integration_resource"]`. Confirm the exact string in the provider docs during Task 6.
- Image: Python 3.14 slim, non-root, `linux/amd64`, dlt pinned to `1.33.0`.
- Python dependencies are managed by uv: `pyproject.toml` and `uv.lock` at the repository root, with `.venv` beside them. Run tests from the root with `uv run pytest`.
- No credentials in the image, Git or Terraform state. Error messages may name a secret but never show its value.
- Pipeline names match `^[a-z][a-z0-9_]*$`.
- Pipeline types are `csv`, `api` and `custom`. Oracle is out of scope.
- `image_tag` has no default and rejects `latest`.
- Never run `terraform apply` or push an image without the user's go-ahead. Merging to `main` pushes an image once the GitHub environment is configured.
- GitHub Actions logs in to Snowflake and pushes images with OIDC only. Store no Snowflake key or password in GitHub.
- The GitHub repository `clekt-alex/dlt-spcs` is public. Commit no account identifiers, real hosts, bucket names or personal email addresses.

## Review Focus

1. A CSV table with `write_disposition: replace`: loading only new files would discard the older rows, so `replace` must read every matching file. (Task 2)
2. Two CSV tables in one pipeline: each needs its own incremental cursor, or the second skips files. (Task 2)
3. `replace` with no matching files: fail, leaving the existing table alone. (Task 2)
4. A secret still holding its placeholder: fail at startup and name the secret. (Task 1)
5. A YAML file containing `$$`, which would end the SQL quoting early: reject it at plan time. (Task 7)

## File Structure

```
pyproject.toml, uv.lock        Python dependencies and pytest settings
runner/
  dlt_runner/config.py         config parsing and secret substitution
  dlt_runner/sources.py        csv, api and custom source builders
  dlt_runner/__main__.py       entry point
  custom/__init__.py           home for custom modules
  tests/
  Dockerfile
.dockerignore                  at the root, which is the build context
.github/workflows/image.yml    test, build and push the image
terraform/
  versions.tf, providers.tf, variables.tf, outputs.tf
  platform.tf                  shared objects and grants
  pipelines.tf                 YAML loading, validation, per-pipeline objects
  tests/*.tftest.hcl, tests/fixtures/
  environments/dev.tfvars.example
pipelines/dev/sales_csv.yaml, pipelines/dev/github_api.yaml
README.md, .gitignore
```

---

### Task 1: Runner config and secrets

**Files:**
- Create: `.gitignore`, `pyproject.toml`, `uv.lock`, `runner/dlt_runner/__init__.py`, `runner/dlt_runner/config.py`
- Test: `runner/tests/test_config.py`

**Interfaces:**
- Produces:
  - `PLACEHOLDER = "REPLACE_ME"`
  - `@dataclass PipelineConfig: name: str; type: str; dataset: str; source: dict; secrets: dict[str, str]`
  - `load_config(env: Mapping[str, str]) -> PipelineConfig`. All failures raise `ValueError`.
  - Environment contract: `PIPELINE_CONFIG` is JSON with keys `name`, `type`, `dataset`, `source`, `secrets` (a list of names). Secret `foo` arrives as `SECRET_FOO`.

- [ ] **Step 1: Create the branch `feat/dlt-snowflake`** from `main`, which already holds `docs/`, and add `.gitignore`. `.gitignore` covers `.venv/`, `__pycache__/`, `.dlt/`, `.terraform/`, `*.tfstate*`, `*.tfvars` (not `*.tfvars.example`) and `*.duckdb`.
- [ ] **Step 2: Create the uv project.** Use `package = false` and `requires-python = "==3.14.*"`. Runtime: `dlt[snowflake,s3,az]==1.33.0` and `pandas`, pinned to the version that resolves. The `dev` group adds `pytest` and `dlt[duckdb]==1.33.0`. Commit `uv.lock`. On Windows ARM64, create `.venv` with an x64 Python 3.14, because `pyarrow` has no ARM64 wheel.
- [ ] **Step 3: Write the failing tests**

```python
def env(source, secrets=(), **values):
    cfg = {"name": "p", "type": "api", "dataset": "d", "source": source, "secrets": list(secrets)}
    return {"PIPELINE_CONFIG": json.dumps(cfg), **values}

def test_substitutes_nested_secret_verbatim():
    cfg = load_config(env({"a": [{"t": "Bearer ${tok}"}]}, ["tok"], SECRET_TOK='x"$\\y'))
    assert cfg.source == {"a": [{"t": 'Bearer x"$\\y'}]}

def test_leaves_rest_api_placeholders_alone():
    assert load_config(env({"path": "r/{resources.x.id}"})).source["path"] == "r/{resources.x.id}"

def test_undeclared_secret_is_named():
    with pytest.raises(ValueError, match="tok"):
        load_config(env({"t": "${tok}"}))

@pytest.mark.parametrize("value", [{}, {"SECRET_TOK": ""}, {"SECRET_TOK": "REPLACE_ME"}])
def test_unset_or_placeholder_secret_is_named(value):
    with pytest.raises(ValueError, match="tok"):
        load_config(env({}, ["tok"], **value))

def test_missing_config():
    with pytest.raises(ValueError, match="PIPELINE_CONFIG"):
        load_config({})
```

- [ ] **Step 4: Run** `uv run pytest runner/tests/test_config.py -v`. Expected: import failure.
- [ ] **Step 5: Implement `load_config`.** Parse the JSON first, then substitute `\$\{([a-z0-9_]+)\}` in string values recursively, so secret characters cannot break the JSON.
- [ ] **Step 6: Run the tests again.** Expected: all pass.
- [ ] **Step 7: Commit** `feat: add runner config and secret handling`.

### Task 2: CSV source

**Files:**
- Create: `runner/dlt_runner/sources.py`
- Test: `runner/tests/test_csv.py`

**Interfaces:**
- Consumes: `PipelineConfig`
- Produces:
  - `build_source(cfg: PipelineConfig) -> Any` (anything `pipeline.run` accepts); unknown types raise `ValueError`
  - `csv_credentials(source: dict, secrets: dict[str, str]) -> AwsCredentials | AzureCredentialsWithoutDefaults | None`

- [ ] **Step 1: Write the failing tests.** Use real CSV files in `tmp_path`, a `file://` bucket URL and a DuckDB pipeline. The helper `load(files)` runs the pipeline and `rows(table)` returns the row count.

```python
def test_append_loads_only_new_files():      # 2 rows; rerun unchanged: 2; add a newer 1-row file: 3
def test_replace_keeps_rows_from_old_files():# 2 rows; add a newer 1-row file, rerun: 3
def test_tables_have_separate_cursors():     # orders file newer than customers file: both tables load
def test_replace_without_files_fails():      # ValueError naming the glob; earlier rows still present
def test_aws_credentials():                  # keys from secrets, region_name from source
def test_azure_credentials():                # account name from source, key from secrets
def test_local_url_has_no_credentials():     # None
def test_unknown_type():                     # ValueError containing the type
```

Set file times with `os.utime` so the tests do not depend on clock resolution.

- [ ] **Step 2: Run** `uv run pytest runner/tests/test_csv.py -v`. Expected: import failure.
- [ ] **Step 3: Implement.** For each entry in `source["files"]` (`table`, `glob`, `write_disposition`, optional `primary_key`):
  - name the `filesystem` resource `<table>_files`, which gives it a separate cursor
  - use `incremental("modification_date")` unless the disposition is `replace`
  - pipe into `read_csv()`, rename to `<table>`, then set the disposition and key on the piped resource
  - for `replace`, list the files first and raise if there are none

  `s3://` selects AWS and `az://` or `abfss://` selects Azure.
- [ ] **Step 4: Run the tests again.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add CSV source`.

### Task 3: API and custom sources

**Files:**
- Modify: `runner/dlt_runner/sources.py`
- Create: `runner/custom/__init__.py`
- Test: `runner/tests/test_api.py`, `runner/tests/test_custom.py`

**Interfaces:**
- Consumes: `build_source`
- Produces: the custom module contract `build(config: dict, secrets: dict[str, str])`, loaded from `custom.<source["module"]>`

- [ ] **Step 1: Write the failing tests**

```python
def test_api_loads_with_bearer_token():  # local http.server requires "Bearer t0k"; 2 items load to "repos"
def test_custom_module_receives_config_and_secrets():  # monkeypatched module custom.demo
@pytest.mark.parametrize("module", ["../x", "os.path", ""])
def test_custom_module_name_is_restricted(module):     # ValueError
```

- [ ] **Step 2: Run both files.** Expected: failures for the unsupported types.
- [ ] **Step 3: Implement.** `api` passes `cfg.source` to `rest_api_source`. `custom` uses `importlib`, and module names must match `^[a-z][a-z0-9_]*$`.
- [ ] **Step 4: Run the whole suite.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add API and custom sources`.

### Task 4: Entry point

**Files:**
- Create: `runner/dlt_runner/__main__.py`
- Test: `runner/tests/test_main.py`

**Interfaces:**
- Consumes: `load_config`, `build_source`
- Produces: `run(env: Mapping[str, str]) -> None`. The container command is `python -m dlt_runner`. `PIPELINE_DESTINATION` overrides the default destination, `snowflake`.

- [ ] **Step 1: Write the failing tests.** Run the module as a subprocess with `PIPELINE_DESTINATION=duckdb`: a valid CSV config exits 0 and loads its rows; a missing config exits non-zero; a failing API call exits non-zero, and its output does not contain the secret value.
- [ ] **Step 2: Run them.** Expected: "No module named dlt_runner.__main__".
- [ ] **Step 3: Implement.** Use `dlt.pipeline(pipeline_name=cfg.name, dataset_name=cfg.dataset, progress="log")` and print the load info. Let exceptions propagate.
- [ ] **Step 4: Run the whole suite.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add runner entry point`.

### Task 5: Image and GitHub Actions workflow

**Files:**
- Create: `runner/Dockerfile`, `.dockerignore`, `.github/workflows/image.yml`

**Interfaces:**
- Consumes: the Snowflake user and repository URL created in Task 6, supplied as GitHub environment secrets `SNOWFLAKE_ACCOUNT` and `IMAGE_REPOSITORY_URL`. They are secrets so that public logs mask them.
- Produces: image `dlt-runner:<full commit SHA>`, with the tag written to the job summary

- [ ] **Step 1: Write the Dockerfile and `.dockerignore`.** The ignore file starts with `*` and re-allows only `pyproject.toml`, `uv.lock`, `runner/dlt_runner/` and `runner/custom/`, then excludes `**/__pycache__`. The build context is the repository root. Install with `uv sync --locked --no-dev`, with the uv version pinned.
- [ ] **Step 2: Write the workflow.**
  - Triggers: `pull_request` and `push` to `main`, both limited to `runner/**`, `pyproject.toml`, `uv.lock`, `.dockerignore` and the workflow file, plus `workflow_dispatch` with an `environment` input (default `dev`).
  - Job `build`, with `contents: read` only: run the tests, create dummy `.dlt/secrets.toml` and `runner/.dlt/secrets.toml` files, build for `linux/amd64`, then assert that the container's user ID is not 0 and no `.dlt` folder exists under `/app`.
  - Job `push`: needs `build`, runs only on `main` and never for pull requests, uses the GitHub environment, and adds `id-token: write`. It builds, sets up `snowflakedb/snowflake-actions` v3 with `use-oidc: true` and a pinned `cli-version`, runs `snow spcs image-registry login -x`, then tags and pushes.
  - Skip `push` while the repository variable `SNOWFLAKE_PUSH_ENABLED` is not `true`, so merging before Snowflake is set up does not fail.
  - Set `persist-credentials: false` on every checkout.
  - Pin every action to a full commit SHA, with its version in a comment.
- [ ] **Step 3: Commit** `feat: add runner image and build workflow`, push the branch and open a pull request. Expected: `build` passes and `push` is skipped.

### Task 6: Shared Terraform platform

**Files:**
- Create: `terraform/versions.tf`, `providers.tf`, `variables.tf`, `platform.tf`, `outputs.tf`, `environments/dev.tfvars.example`
- Test: `terraform/tests/platform.tftest.hcl`

**Interfaces:**
- Produces:
  - Variables: `organization_name`, `account_name`, `user`, `environment`, `name_prefix`, `image_tag` (all required); `github_repository` (`null`, for example `clekt-alex/dlt-spcs`; when null, no CI user is created); `admin_role` (`"ACCOUNTADMIN"`); `create_database` and `create_warehouse` (`true`); `database_name` and `warehouse_name` (`null`, required when the matching `create_` flag is false); `max_nodes` (`1`); `reader_roles` (`[]`); `pipelines_path` (`null`, meaning `../pipelines/<environment>`)
  - Locals: `database`, `warehouse`, `loader_role`, `platform_schema`, `compute_pool`, `image_path`
  - Resource `snowflake_grant_account_role.loader_to_admin`
  - Provider alias `snowflake.loader`
  - Outputs `image_repository_url` and `ci_user`

Names, for prefix `DEV`: `DEV_DLT` (database), `DEV_DLT_WH`, `DEV_DLT_LOADER`, `DEV_DLT_POOL`, schema `DLT_PLATFORM`, repository `IMAGES`. The prefix must match `^[A-Z][A-Z0-9_]*$`.

- [ ] **Step 1: Write the failing tests** with `mock_provider` for both provider configurations, `environment = "default"` (the test workspace) and an empty fixtures folder:
  - default names match the list above
  - `create_database = false` with a name creates no database and uses that name; without a name it fails
  - `image_tag = "latest"` fails
  - an `environment` that differs from the workspace fails
  - each entry in `reader_roles` gets the reader grants
  - with `github_repository = "o/r"`, the CI user's OIDC subject is `repo:o/r:environment:snowflake-image-<environment>`; with `null`, there is no CI user
- [ ] **Step 2: Run** `terraform init -backend=false` and `terraform test` in `terraform/`. Expected: failures.
- [ ] **Step 3: Implement the objects and grants in the spec.**
  - Authentication settings beyond account and user come from the provider's environment variables.
  - Grant the loader role to `admin_role`, so the admin's login can use it.
  - Pool: `CPU_X64_XS`, `min_nodes = 1`, `auto_suspend_secs = 60`, auto-resume on, initially suspended.
  - Reader grants: `USAGE` on the database, `USAGE` on future schemas, `SELECT` on future tables and views.
  - CI access: a `snowflake_service_user` (`DEV_DLT_CI`) with issuer `https://token.actions.githubusercontent.com` and the subject above, and a role of the same name as its default role. The role gets only `USAGE` on the database and platform schema, and `READ` and `WRITE` on the image repository.
  - Include the commented remote backend example.
- [ ] **Step 4: Run** `terraform fmt -check -recursive`, `terraform validate` and `terraform test`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: add shared Snowflake platform`, including the lock file.

### Task 7: Per-pipeline Terraform

**Files:**
- Create: `terraform/pipelines.tf`, `terraform/tests/fixtures/`
- Test: `terraform/tests/pipelines.tftest.hcl`

**Interfaces:**
- Consumes: Task 6 locals and the `snowflake.loader` alias; the `PIPELINE_CONFIG` and `SECRET_<NAME>` contract from Task 1
- Produces: task `DLT_<NAME>`, job service `DLT_<NAME>_JOB`, network rule `DLT_<NAME>_EGRESS`, integration `<PREFIX>_DLT_<NAME>_EAI`, secret `<NAME>__<SECRET>` (names upper-cased); output `task_names`

- [ ] **Step 1: Write the failing tests** using fixture folders:
  - a valid CSV and API pair creates two tasks, and each job specification contains only its own secrets and integration
  - `enabled: false` gives `started = false`
  - `timeout_minutes: 60` gives `user_task_timeout_ms = 3600000`
  - secrets have the value `REPLACE_ME`
  - each of these fails at plan time, naming the file: bad pipeline name, unknown type, missing `schedule`, empty `egress`, a `$$` anywhere
- [ ] **Step 2: Run** `terraform test`. Expected: failures.
- [ ] **Step 3: Implement.** Validation uses preconditions on one `terraform_data.validate_pipelines`, which the pipeline resources depend on. Secrets use `ignore_changes = [secret_string]`. Only the task uses `provider = snowflake.loader`, and it depends on all grants. Task SQL:

```sql
BEGIN
  DROP SERVICE IF EXISTS <db>.<schema>.DLT_<NAME>_JOB;
  EXECUTE JOB SERVICE
    IN COMPUTE POOL <pool>
    NAME = <db>.<schema>.DLT_<NAME>_JOB
    EXTERNAL_ACCESS_INTEGRATIONS = (<eai>)
    QUERY_WAREHOUSE = <warehouse>
    FROM SPECIFICATION $$<yamlencode of the specification>$$;
END;
```

  The container is named `runner` and its image is `local.image_path`. Its environment holds `PIPELINE_CONFIG` plus:

```
DESTINATION__SNOWFLAKE__CREDENTIALS__AUTHENTICATOR = oauth
DESTINATION__SNOWFLAKE__CREDENTIALS__DATABASE      = <db>
DESTINATION__SNOWFLAKE__CREDENTIALS__WAREHOUSE     = <warehouse>
RUNTIME__DLTHUB_TELEMETRY                          = "false"
```

  Telemetry is off because its host is not in the egress list. Secrets use `snowflakeSecret.objectName`, `secretKeyRef: secret_string` and `envVarName`.
- [ ] **Step 4: Run** `fmt -check`, `validate` and `test`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: create Snowflake objects from pipeline files`.

### Task 8: Examples, README and live check

**Files:**
- Create: `pipelines/dev/sales_csv.yaml`, `pipelines/dev/github_api.yaml`, `README.md`

- [ ] **Step 1: Add both examples from the spec**, each with `enabled: false`. Add `region_name` to the CSV source so S3 requests go to the regional host in `egress`.
- [ ] **Step 2: Add a test** that plans the real `pipelines/dev` folder with the mocked provider. Expected: pass.
- [ ] **Step 3: Write the README**: prerequisites, adding a pipeline, setting secrets, manual runs, logs, known limits, and this first deployment order:
  1. `terraform workspace new dev`
  2. `terraform apply -target=snowflake_grant_account_role.loader_to_admin`, once per environment. The provider connects as soon as it starts, so the loader role must exist before the alias can use it.
  3. full `terraform apply`
  4. add the GitHub environment and its secrets, run the workflow, set `image_tag` and apply again
  5. set each secret with `ALTER SECRET`
  6. `EXECUTE TASK`, check the result, then set `enabled: true` and apply
- [ ] **Step 4: Commit** `docs: add examples and deployment guide`.
- [ ] **Step 5: Live check, only with the user's account and go-ahead.** Follow the README with `github_api` and confirm:
  - the targeted first apply works
  - the workflow logs in to the image registry with OIDC and pushes. The CLI requests the registry token from the logged-in session, so the login method should not matter, but only a live run proves it. If it fails, debug the OIDC setup; do not switch to a stored key.
  - rows arrive, and a second run succeeds
  - a deliberately wrong token makes the task run show `FAILED` in `TASK_HISTORY`. If it shows success, add a job status check to the task SQL that raises an error.

  Until this has run, describe the project as tested locally but not against Snowflake.
