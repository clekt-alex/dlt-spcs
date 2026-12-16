# dlt-spcs

Runs [dlt](https://dlthub.com/docs) pipelines inside Snowflake. Each pipeline is one YAML file. It can load CSV files from S3 or Azure, call a REST API, or run custom Python.

1. You add `pipelines/<environment>/<name>.yaml`.
2. Terraform turns the file into a scheduled Snowflake task, with its own secrets and a list of hosts it may reach.
3. GitHub Actions builds one container image, shared by all pipelines, and pushes it to a Snowflake image repository.
4. On schedule, the task starts the image as a job in a compute pool. The job reads its config, loads the data and exits.

## Status

Tested with local data and a mocked Snowflake provider. It has not yet run against a real Snowflake account, S3 or Azure, so treat the deployment steps as unproven until someone has completed them once.

### Known problem: image push from newer GitHub repositories

The push to Snowflake is expected to fail at login. Repositories created after July 15, 2026, including `clekt-alex/dlt-spcs`, put numeric IDs in the subject of their OIDC token (`repo:owner@123/name@456:environment:dev`). Terraform creates the Snowflake user with the older form, `repo:owner/name:environment:dev`, and Snowflake needs the two to match. To see which form a repository uses:

```powershell
gh api repos/<owner>/<repo>/actions/oidc/customization/sub
```

If `use_immutable_subject` is `true`, the subject in `terraform/platform.tf` has to be fixed before step 4 of the deployment can succeed.

## Prerequisites

- Terraform 1.14 or later.
- [uv](https://docs.astral.sh/uv/), for the Python tests. Docker is not needed locally.
- A Snowflake user with `ACCOUNTADMIN`, or an equivalent role named in the `admin_role` variable.
- A Snowflake account that allows external access integrations. Trial accounts don't by default; Snowflake has to enable them.
- Admin rights on the GitHub repository, to create the environment and its secrets. The commands below also use the [GitHub CLI](https://cli.github.com/).

### Python on Windows ARM64

Use an x64 Python 3.14, because the locked version of `snowflake-connector-python` has no ARM64 wheel for Windows. A uv released before the final Python 3.14 may only offer a release candidate. These commands fetch the final version through a newer uv, from the repository root:

```powershell
uvx uv@0.13.16 python install cpython-3.14-windows-x86_64-none
uv venv --clear --python cpython-3.14-windows-x86_64-none
uv sync
```

## Snowflake login for Terraform

The organization, account and user names go in the `.tfvars` file. Credentials come from environment variables, which you set in the PowerShell session that runs Terraform. Prefer a key pair or browser login to a password.

Key pair, after [registering the public key](https://docs.snowflake.com/en/user-guide/key-pair-auth) on your user:

```powershell
$env:SNOWFLAKE_AUTHENTICATOR = "SNOWFLAKE_JWT"
$env:SNOWFLAKE_PRIVATE_KEY = (Get-Content -Raw "$HOME\.ssh\snowflake_key.p8").Trim()
$env:SNOWFLAKE_PRIVATE_KEY_PASSPHRASE = "<passphrase>"   # only for an encrypted key
```

Browser, if your account has single sign-on:

```powershell
$env:SNOWFLAKE_AUTHENTICATOR = "EXTERNALBROWSER"
```

Terraform logs in twice with these credentials: once as the admin role and once as the loader role, which owns the tasks. A browser login may therefore prompt more than once.

## First deployment

The examples use an environment called `dev` with the prefix `DEV`. Keep the quotes around arguments that contain a dot, because PowerShell splits them otherwise.

### 1. Prepare the workspace

The workspace name must equal `environment` in the `.tfvars` file.

```powershell
cd terraform
terraform init
terraform workspace new dev
Copy-Item environments/dev.tfvars.example environments/dev.tfvars
```

Edit `environments/dev.tfvars`, which Git ignores. Set `github_repository` to your `owner/name`, or Terraform won't create the user that pushes the image. `image_tag` has no default and no image exists yet, so leave the placeholder `0000000`. A pipeline with `enabled: false` never tries to use it unless you run its task by hand.

Both example pipelines in `pipelines/dev` will be created too, switched off. Delete `sales_csv.yaml` if you don't want it.

### 2. Create the loader role

Do this once per environment.

```powershell
terraform apply "-var-file=environments/dev.tfvars" "-target=snowflake_grant_account_role.loader_to_admin"
```

The second login uses the loader role and connects as soon as it starts, so that role has to exist first. Terraform warns that the plan is incomplete, which is expected here.

### 3. Create everything else

```powershell
terraform apply "-var-file=environments/dev.tfvars"
```

### 4. Build and push the image

Do the [GitHub setup](#github-setup), then run the workflow from `main`. The workflow file must already be merged there.

```powershell
gh workflow run image.yml --ref main -f environment=dev
```

The job summary shows `Pushed tag: dlt-runner:<commit SHA>`. Put the SHA in `image_tag` and repeat the apply from step 3.

### 5. Set the secrets

See [Secrets](#secrets) for the command. Every secret listed in a pipeline file needs a value before that pipeline can run.

### 6. Test, then switch on

[Run the task by hand](#running-and-checking-a-pipeline) and check the result. Then set `enabled: true` in the pipeline file and apply again.

## GitHub setup

The push uses GitHub's short-lived OIDC token. No Snowflake key or password is stored in GitHub.

1. Under Settings > Environments, create an environment with the same name as the Terraform `environment`, here `dev`.
2. In that environment, under "Deployment branches and tags", choose selected branches and allow only `main`.
3. From the `terraform` folder, add two environment secrets and one repository variable:

```powershell
gh secret set SNOWFLAKE_ACCOUNT --env dev --body "<organization_name>-<account_name>"
gh secret set IMAGE_REPOSITORY_URL --env dev --body "$(terraform output -raw image_repository_url)"
gh variable set SNOWFLAKE_PUSH_ENABLED --body "true"
```

`SNOWFLAKE_ACCOUNT` is the two names from your `.tfvars` file joined by a hyphen, without `.snowflakecomputing.com`. This query returns it:

```sql
SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME();
```

Pull requests build and test the image but never push it. A merge to `main` pushes to `dev`, and only if it changes `runner/`, `pyproject.toml`, `uv.lock`, `.dockerignore` or the workflow itself. Other commits have no image, so don't use their SHA as a tag. For another environment, or to build the current `main` regardless of what changed, start the workflow by hand.

## Adding a pipeline

Create `pipelines/<environment>/<name>.yaml` and apply. The file name is the pipeline name: lower-case letters, digits and single underscores, starting with a letter. CSV and API pipelines need no new image.

| Key | Required | Meaning |
| --- | --- | --- |
| `type` | yes | `csv`, `api` or `custom` |
| `schedule` | yes | Five cron fields and a time zone, such as `"0 2 * * * UTC"` |
| `dataset` | yes | Target schema, created by dlt. It can't be `DLT_PLATFORM`. |
| `egress` | yes | Hosts the job may reach, such as `api.example.com:443` or `*.example.com`. At least one, without `https://`. |
| `source` | yes | Settings for the type, described below |
| `secrets` | no | Secret names: lower-case letters, digits and underscores. Default: none. |
| `enabled` | no | Whether the schedule runs. Default: `false`. |
| `timeout_minutes` | no | Whole number from 1 to 10080 (7 days). Default: 60. |

Unknown keys are rejected. Quote dates and times, and don't use two dollar signs in a row. Write `${name}` anywhere in `source` to insert the value of a listed secret when the job starts.

This repository is public, and so are the host and bucket names in its pipeline files.

### csv

See [`sales_csv.yaml`](pipelines/dev/sales_csv.yaml).

| Setting | Meaning |
| --- | --- |
| `bucket_url` | `s3://`, `az://` or `abfss://` address |
| `region_name` | S3 only. Set it, so that requests go to the regional host. |
| `azure_storage_account_name` | Azure only, required |
| `files` | List of tables to load |

Each entry in `files` needs `table`, `glob` and a `write_disposition` of `append`, `replace` or `merge`. `merge` also needs `primary_key`. With `append` and `merge`, a run reads only files modified since the last one. `replace` reads every matching file, and fails if there are none.

The secret names are fixed:

- S3: `aws_access_key_id` and `aws_secret_access_key`. The egress host is `<bucket>.s3.<region>.amazonaws.com:443`.
- Azure: `azure_storage_account_key`. The egress host should be `<account>.blob.core.windows.net:443`; this comes from reading the client library, not from a test.

### api

`source` is passed unchanged to dlt's [REST API source](https://dlthub.com/docs/dlt-ecosystem/verified-sources/rest_api/basic), after secrets are filled in. See [`github_api.yaml`](pipelines/dev/github_api.yaml).

### custom

Set `module` in `source` to the name of a Python file in `runner/custom/`. Any other settings in `source` are yours to define. The file provides one function:

```python
def build(config, secrets):
    """config is the source section, secrets maps names to values; return a dlt source."""
```

Custom code is part of the image, so a change needs a new image and a new `image_tag`. The code can read its secrets in plain text. Review it accordingly.

## Secrets

Terraform creates each secret with the value `REPLACE_ME` and never changes it afterwards, which keeps real values out of the Terraform state. A job refuses to start while a placeholder remains. Secret objects are named `<PIPELINE>__<SECRET>`, in upper case with two underscores:

```sql
USE ROLE ACCOUNTADMIN;  -- or your admin_role
ALTER SECRET DEV_DLT.DLT_PLATFORM.GITHUB_API__ACCESS_TOKEN
  SET SECRET_STRING = '<token>';
```

## Running and checking a pipeline

Tasks are named `DLT_<PIPELINE>`, and `terraform output task_names` lists them in full. A task can be run by hand while it is switched off:

```sql
EXECUTE TASK DEV_DLT.DLT_PLATFORM.DLT_GITHUB_API;
```

The command returns before the run finishes. Check the outcome with:

```sql
SELECT name, state, error_message, scheduled_time, completed_time
FROM TABLE(DEV_DLT.INFORMATION_SCHEMA.TASK_HISTORY(TASK_NAME => 'DLT_GITHUB_API'))
ORDER BY scheduled_time DESC;
```

The runner exits with an error when a load fails. Whether Snowflake then shows the task as `FAILED` is not confirmed, so check the logs and the loaded tables as well until it is.

The job is named after the task with `_JOB` added. To read its last 200 log lines:

```sql
SELECT SYSTEM$GET_SERVICE_LOGS('DEV_DLT.DLT_PLATFORM.DLT_GITHUB_API_JOB', 0, 'runner', 200);
```

This works during a run and for a short time after it. Later, try the logs that Snowflake saved to the account's event table, which covers the last day by default:

```sql
SELECT * FROM TABLE(DEV_DLT.DLT_PLATFORM.DLT_GITHUB_API_JOB!SPCS_GET_LOGS());
```

Each run replaces the previous job.

## Things to know

- Renaming a pipeline file recreates its secrets as placeholders. Set them again before the next run.
- Deleting a pipeline can leave its last job behind. Remove it with `DROP SERVICE IF EXISTS DEV_DLT.DLT_PLATFORM.DLT_<PIPELINE>_JOB;`.
- `terraform destroy` refuses to drop the database, because it holds the loaded data. To delete an environment and its data on purpose, first remove `prevent_destroy` from `snowflake_database.main` in `terraform/platform.tf`.
- Terraform rejects an empty pipelines folder, since that usually means a wrong path. If it is intended, add an empty `.gitkeep` file.
- All pipelines in an environment share one role. Code in one can use another's secrets and change its tables, so separate pipelines are not a security boundary.
- Terraform state is local by default. `terraform/versions.tf` has a commented example of a shared backend.
- The warehouse may stay on for as long as a job runs. This is unconfirmed.
- Logs hide secrets in plain, URL-encoded and escaped form only. A Base64 copy would be visible, and so would anything custom code writes with `print`.
- Oracle is not supported yet.

## Development

Python tests, from the repository root:

```powershell
uv run pytest
```

Terraform tests use a mocked provider and need no Snowflake login. They also validate the files in `pipelines/dev`.

```powershell
cd terraform
terraform init -backend=false
terraform test
```
