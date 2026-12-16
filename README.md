# dlt-spcs

Runs [dlt](https://dlthub.com/docs) pipelines inside Snowflake. Each pipeline is one YAML file. It can load CSV files from S3 or Azure, call a REST API, or run custom Python.

1. You add `pipelines/<environment>/<name>.yaml`.
2. Terraform turns the file into a scheduled Snowflake task, with its own secrets and a list of hosts it may reach.
3. GitHub Actions builds one container image, shared by all pipelines, and pushes it to a Snowflake image repository.
4. On schedule, the task starts the image as a job in a compute pool. The job reads its config, loads the data and exits.

## Status

The `dev` environment was deployed and the `github_api` example run against a real Snowflake account on 16 December 2026. That run confirmed:

- the first deployment from a local machine, with browser login through Entra
- the image push from GitHub with OIDC
- plans on pull requests and the `deploy` workflow, both through OIDC
- that a task starts the image under the moved `dev` tag
- that Snowflake secrets reach the container, egress to the API works, and dlt loads through Snowflake's stage without an extra egress rule

Not yet tested: the CSV source against S3 or Azure, whether a failed run shows as `FAILED` in the task history, and any environment other than `dev`. The rest is tested with local data and a mocked Snowflake provider.

## Prerequisites

- Terraform 1.14 or later.
- [uv](https://docs.astral.sh/uv/), for the Python tests. Docker is not needed locally.
- A Snowflake user with `ACCOUNTADMIN`, or an equivalent role named in the `admin_role` variable.
- A Snowflake account that allows external access integrations. Trial accounts don't by default; Snowflake has to enable them.
- Admin rights on the GitHub repository, to create the environments and their secrets.
- The [GitHub CLI](https://cli.github.com/), used to clone the repository and in later steps:

```powershell
gh auth login
gh repo clone <owner>/<repo>
cd <repo>
```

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

Edit `environments/dev.tfvars`, which Git ignores. Choose `name_prefix` with care and don't change it after the first deployment: Terraform would recreate the secrets and the image repository, and their values and images would be lost. Leave `image_tag` out: the tasks then use the image tagged with the environment's name, here `dev`. No image exists yet, but a pipeline with `enabled: false` never tries to use one unless you run its task by hand.

Before you set `github_repository`, create and restrict the GitHub environment `snowflake-image-dev`, as described in steps 1 and 2 of the [GitHub setup](#github-setup). Terraform creates a Snowflake user that trusts this environment by name. If it doesn't exist, GitHub creates it on first use without any protection, and anyone with write access could then log in from any branch.

Set `github_repository` to the value this prints:

```powershell
$repo = "<owner>/<repo>"
$prefix = (gh api "repos/$repo/actions/oidc/customization/sub" | ConvertFrom-Json).sub_claim_prefix
if ($prefix) { $prefix -replace '^repo:', '' } else { $repo }
```

Repositories created after July 15, 2026 print `owner@<id>/name@<id>`, and older ones normally print `owner/name`. If GitHub returns no prefix, the command prints the plain name. Snowflake compares this value with GitHub's login token, so a mismatch makes the image push fail at login. Without `github_repository`, Terraform doesn't create the user that pushes the image.

The other variables are optional:

| Variable | Default | Effect |
| --- | --- | --- |
| `reader_roles` | `[]` | Existing roles, such as an analyst role, that may read the loaded data. They get access to the database and to schemas, tables and views created after the grant, but not to a warehouse. |
| `platform_schema` | `DLT` | Schema in the admin database for this environment's tasks, secrets, network rules and image repository. Keep `DLT` with one environment per account. When environments share an account, give each its own, such as `DLT_DEV` and `DLT_TEST`; the example file uses `DLT_DEV`. |
| `admin_database_name` | `ADMIN_DB` | Database that holds the platform schema. |
| `create_admin_database` | `true` | Creates the admin database. When environments share an account, set it to `false` in all but one of them: the first to apply creates it, and Terraform refuses to drop it. |
| `create_database` | `true` | Creates `<name_prefix>_DLT` for the loaded data. If `false`, set `database_name` to an existing database. Environments sharing an account need different ones, since dataset schemas would collide. |
| `create_warehouse` | `true` | Creates the X-Small warehouse `<name_prefix>_DLT_WH`. If `false`, set `warehouse_name` to an existing one. |
| `max_nodes` | `1` | Maximum nodes in the compute pool that runs the jobs. |
| `extra_egress_hosts` | `[]` | Hosts that every pipeline may reach, in addition to its own list. See [below](#if-a-job-cant-reach-snowflakes-stage). |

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

Finish the [GitHub setup](#github-setup), then run the workflow from `main`. The workflow file must already be merged there.

```powershell
gh workflow run image.yml --ref main -f environment=dev
```

The job summary shows two tags: `dlt-runner:<commit SHA>` and `dlt-runner:dev`. The tasks use `dev`, so no apply is needed.

### 5. Set the secrets

See [Secrets](#secrets) for the command. Every secret listed in a pipeline file needs a value before that pipeline can run.

### 6. Test, then switch on

[Run the task by hand](#running-and-checking-a-pipeline) and check the result. Then set `enabled: true` in the pipeline file and apply again.

### Coming back later

In a new PowerShell session, set the [login variables](#snowflake-login-for-terraform) again and select the workspace before you apply:

```powershell
cd terraform
terraform workspace select dev
terraform apply "-var-file=environments/dev.tfvars"
```

### What each environment creates

Every environment is a separate copy, named by its `name_prefix`: here `DEV`, `TEST` and `PROD`. Apart from the admin database in an account they share, nothing is shared between them, so a pipeline runs in an environment only if its file is in that environment's folder under `pipelines/`.

| Object | Name, for prefix `DEV` | Notes |
| --- | --- | --- |
| Admin database | `ADMIN_DB` | Shared with whatever else the account keeps there. Created by one environment per account; Terraform refuses to drop it. |
| Platform schema | `ADMIN_DB.DLT_DEV` | `platform_schema`: `DLT` with one environment per account. Holds the objects below that live in a schema. |
| Data database | `DEV_DLT` | Holds the loaded data, one schema per `dataset`. Terraform refuses to drop it. Skipped if `create_database = false`. |
| Warehouse | `DEV_DLT_WH` | X-Small, suspends after 60 seconds. Skipped if `create_warehouse = false`. |
| Compute pool | `DEV_DLT_POOL` | `CPU_X64_XS`, 1 to `max_nodes` nodes, suspends after 60 seconds |
| Image repository | `ADMIN_DB.DLT_DEV.IMAGES` | Holds `dlt-runner`, tagged by commit SHA and by environment name |
| Role | `DEV_DLT_LOADER` | Runs the tasks and jobs, and owns the loaded tables. Granted to `admin_role`. |
| Per pipeline: task | `ADMIN_DB.DLT_DEV.DLT_<PIPELINE>` | On its `schedule`, while `enabled: true` |
| Per pipeline: job | `ADMIN_DB.DLT_DEV.DLT_<PIPELINE>_JOB` | Created by each run, replacing the last |
| Per pipeline: network rule and external access integration | `DLT_<PIPELINE>_EGRESS`, `DEV_DLT_<PIPELINE>_EAI` | The hosts in `egress` |
| Per pipeline: secrets | `ADMIN_DB.DLT_DEV.<PIPELINE>__<SECRET>` | Created as `REPLACE_ME` |
| With `github_repository`: CI user and role | `DEV_DLT_CI` | Pushes images with OIDC from GitHub environment `snowflake-image-dev` |
| With `github_deploy`: deploy user | `DEV_DLT_DEPLOY` | Holds `admin_role`. Runs Terraform with OIDC from `snowflake-terraform-dev`. |

Outside Snowflake, each environment has its own Terraform workspace and `.tfvars` file, its own encrypted state file on the `terraform-state` branch with its own `TFSTATE_KEY`, and two GitHub environments, `snowflake-image-<environment>` and `snowflake-terraform-<environment>`.

Merges to `main` push the image to `dev` and deploy `dev` only. `test` and `prod` change only when you start `image.yml` and `deploy.yml` by hand with `-f environment=<name>`.

### Adding a second environment

For `prod`, say, create the folder `pipelines/prod` with its pipeline files and a GitHub environment `snowflake-image-prod`, restricted to `main`, with its own two secrets. Then follow the steps above with a new workspace `prod` and a file `environments/prod.tfvars`, which needs its own `environment` and `name_prefix`. The targeted apply in step 2 is needed again. Each environment has its own image repository, so run the workflow with `-f environment=prod` too. To deploy it from GitHub as well, repeat [that section](#deploying-from-github) with `snowflake-terraform-prod`, and start `deploy.yml` with `-f environment=prod`: merges deploy only `dev`.

Environments can share a Snowflake account or use one each, since each `.tfvars` file and GitHub environment holds its own account.

| Layout | `platform_schema` | `create_admin_database` |
| --- | --- | --- |
| dev and test in one account | `DLT_DEV` and `DLT_TEST` | `true` in dev, `false` in test |
| prod in its own account | `DLT` (the default) | `true` |
| one account per environment | `DLT` everywhere | `true` everywhere |

Each environment also needs its own `name_prefix`, which keeps its data database, warehouse, pool and roles apart. Sharing an account doesn't isolate environments: the deploy login of either is an admin of the whole account.

## GitHub setup

This covers the image push. Do steps 1 and 2 before Terraform creates the Snowflake user, and step 3 after the first deployment. Running Terraform from GitHub is [separate and optional](#deploying-from-github).

The push uses GitHub's short-lived OIDC token. No Snowflake key or password is stored in GitHub.

Protect `main` before you enable pushes or deployments: under Settings > Rules > Rulesets, require a pull request and passing checks. Whatever reaches `main` is built, pushed and, if you enable it, deployed. `terraform` and `image` run only when their files change, and a required check that never starts blocks the merge, so make a check required only if it runs on every pull request you expect.

1. Under Settings > Environments, create an environment named `snowflake-image-<environment>` after the Terraform `environment`, here `snowflake-image-dev`.
2. In that environment, under "Deployment branches and tags", choose selected branches and allow only `main`. Never delete or rename the environment while its Snowflake user exists, because GitHub would recreate it without this rule.
3. From the `terraform` folder, add two environment secrets and one repository variable:

```powershell
gh secret set SNOWFLAKE_ACCOUNT --env snowflake-image-dev --body "<organization_name>-<account_name>"
gh secret set IMAGE_REPOSITORY_URL --env snowflake-image-dev --body "$(terraform output -raw image_repository_url)"
gh variable set SNOWFLAKE_PUSH_ENABLED --body "true"
```

`SNOWFLAKE_ACCOUNT` is the two names from your `.tfvars` file joined by a hyphen, without `.snowflakecomputing.com`. This query returns it:

```sql
SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME();
```

The workflow runs on its own only for changes to `runner/`, `pyproject.toml`, `uv.lock`, `.dockerignore` or the workflow file. Pull requests that touch these build and test the image but never push it; merging to `main` also pushes it to `dev`. The image is built and tested once, and that same image is pushed twice: under its commit SHA and under the environment's name. The tasks use the environment's tag, so the next task run after a push starts the new image without a Terraform apply, and its log begins with `dlt-runner built from commit <SHA>`. Other commits have no image, so don't use their SHA as a tag.

To hold an environment on one image, set `image_tag` to that image's commit SHA and apply; pushes then no longer reach its tasks. Remove the setting and apply again to follow the environment's tag once more. To roll back without pinning, start the workflow by hand on the older commit's code, which moves the tag back. Each task run picks up the moved tag, and the first line of its log names the commit. For another environment, or to build the current `main` regardless of what changed, start the workflow by hand. Its `environment` input is the short name, such as `dev`.

## Deploying from GitHub

The `deploy` workflow runs Terraform after a merge to `main` that changes `terraform/` or `pipelines/`. It plans, waits for approval if the environment has required reviewers, then applies exactly that plan. It is off until you enable it.

State is kept on a branch called `terraform-state`, one encrypted file per environment. The plan passed between the two jobs is encrypted too.

### Enabling it

The first deployment stays manual, because it creates the user that the workflow logs in as. Finish the steps above, then continue from the `terraform` folder with the `dev` workspace selected. Keep the order of the first two steps: the user has admin rights, and only the environment's rules decide who can log in as it.

1. Under Settings > Environments, create `snowflake-terraform-dev`. Allow only the `main` branch for now. "Required reviewers" are optional. Without them every run starts at once, which suits a repository where only you can push. Add them before anyone else gets write access: see [Approving a run](#approving-a-run). If you are the only reviewer, leave "Prevent self-review" off. Repository admins can skip the approval by default, which can be turned off in the environment's settings.
2. Add `github_deploy = true` to `environments/dev.tfvars` and apply. `github_repository` must be set. This creates the service user `DEV_DLT_DEPLOY` with your `admin_role`. From now on, never delete or rename the GitHub environment while this user exists. GitHub would recreate it without protection, and anyone with write access could log in as that admin.
3. Create a key, a separate one for each environment. Save it in a password manager before going on.

```powershell
$env:TFSTATE_KEY = uv run --only-group tfstate ../scripts/tfstate.py new-key
$env:TFSTATE_KEY
```

4. Store the state for the first time, which also creates the branch:

```powershell
uv run --only-group tfstate ../scripts/tfstate.py push --environment dev
```

5. Add the settings and switch the workflow on:

```powershell
$env:TFSTATE_KEY | gh secret set TFSTATE_KEY --env snowflake-terraform-dev
Get-Content -Raw environments/dev.tfvars | gh secret set TFVARS --env snowflake-terraform-dev
gh variable set SNOWFLAKE_DEPLOY_ENABLED --body "true"
```

The workflow replaces `user` from the file with the deploy user. If the environment has an `IMAGE_TAG` variable, that replaces `image_tag` too and pins the image; leave it unset to follow the environment's tag. Everything else comes from `TFVARS`, so set that secret again whenever you change the file. Keep each list in the file on one line: GitHub masks every line of a secret, and a line with only `]` would blank out that character throughout the plan. A new image needs no deployment, unless `IMAGE_TAG` pins one.

### Approving a run

This applies only if the environment has required reviewers. Without them, both jobs run straight away.

GitHub asks for approval twice, before the plan and before the apply, because both jobs use the same environment. The first approval is the important one, because the plan job already logs in with full admin rights and runs whatever is on `main`. Before you give it, check the commit and everything merged since the last deployment. Before the second, read the plan in the log of the `plan` job. Reject it if it wants to create objects that should already exist, since that can mean it started from an old state. When nothing has changed, there is no second request.

A waiting run blocks later ones for that environment. Reject it if you don't want it. Don't cancel an apply that is running. Terraform is asked to stop and save its state, but GitHub allows it only about ten seconds. An apply that takes longer than 50 minutes is stopped the same way, with five minutes to finish.

If an apply fails, the state is still stored. Fix the cause and start a new run; the old plan is refused once the state has changed.

### Plans on pull requests

The `terraform-plan` workflow shows what a pull request would change in `dev` before it is merged. It runs when the pull request changes `terraform/` or `pipelines/`, logs in as the same deploy user, and never applies anything or stores state.

`SNOWFLAKE_DEPLOY_ENABLED` switches it on together with `deploy`. The environment must also accept pull requests: in `snowflake-terraform-dev`, under "Deployment branches and tags", add a branch rule `refs/pull/*/merge` next to `main`. Do this for `dev` only. Without the rule GitHub refuses to start the job, and the check fails. Plans also need the state that `dev`'s first deployment stores, so they fail until you have finished the steps above.

A plan runs code that nobody has merged, with the admin login, `TFVARS` and the state key within its reach. It could change the Snowflake account or copy those secrets, whatever the workflow file says, because that file comes from the pull request too. Without required reviewers, every plan starts as soon as a commit is pushed, so anyone who can push a branch to this repository can use the admin login. That is acceptable only while you are the sole person with write access; add reviewers before that changes. With reviewers, every plan and every new commit waits, and a new commit cancels the plan before it. Read the whole diff before approving, including changes under `.github/` and `scripts/`, and check that the run is for the commit you read.

The plan's log is public, like that of a deployment. The pull request comment gets the counts, such as "2 to add, 1 to change, 0 to destroy", the address of each resource that changes with `+`, `~`, `-` or `-/+` in front (up to 30), and a link to the run. It never shows values: for those, read the log. A replaced object counts once as added and once as destroyed, as in Terraform's own summary. Three zeros mean that only outputs or addresses in the state change.

Until a plan finishes, the comment has no row for it. A rejected plan is shown as not run. If you cancel the run yourself, no row is added. The plan uses `main` as it was when the commit was pushed and the stored state at the time of approval, so the plan made after the merge can differ. A waiting plan doesn't hold up deployments or other checks. It blocks the merge only if you make it a required check, which is best avoided. Reject plans you no longer need; closing the pull request doesn't cancel them.

Pull requests from forks and Dependabot get no plan.

### Working locally afterwards

Pull first and push straight after, with `TFSTATE_KEY` set in the session:

```powershell
uv run --only-group tfstate ../scripts/tfstate.py pull --environment dev
terraform apply "-var-file=environments/dev.tfvars"
uv run --only-group tfstate ../scripts/tfstate.py push --environment dev
```

If `IMAGE_TAG` is set, keep `image_tag` in your file equal to it, or a local apply changes the image back. Switch `github_deploy` off only from your own machine: the workflow would be deleting the user it is logged in as.

If the workflow couldn't store the state, it attaches it to the run, encrypted, as `unpushed-state`. Don't approve another run until you have put it in place and pushed it:

```powershell
gh run download <run id> -n unpushed-state
uv run --only-group tfstate ../scripts/tfstate.py restore dev.tfstate.enc --environment dev
uv run --only-group tfstate ../scripts/tfstate.py push --environment dev
```

`restore` refuses to replace a local state that is newer or belongs to another deployment, and `push` refuses if the stored state has changed since that run.

### Limits

- The deploy user holds `admin_role`, which is `ACCOUNTADMIN` by default, in the plan job as well as the apply job. Anyone who can change `main`, and get the run approved if the environment has reviewers, can do anything in the account. For `dev`, once [pull requests may plan](#plans-on-pull-requests), pushing a branch is enough, plus an approval if there are reviewers. Snowflake checks only the repository and environment name, so the branch rules and the reviewers are what protect it.
- In a public repository the plan and apply logs are public. The organization and account names are masked; role, database and pipeline names are not, and a Snowflake error message may show more.
- Nothing locks the state against a local apply. If two people apply from the same state, the second push is refused, whatever its serial number, and someone has to compare the two by hand. `pull` and `push` note which stored file the local state came from in `terraform.tfstate.pulled`, next to the state. If that file is missing, `push` refuses too and says how to continue.
- Without the key, the stored state can't be read. Unless a local copy survives, every object has to be imported again.
- Each stored file names its environment, so one environment's state is refused in another. An older state of the same environment, put back by someone with write access to the branch, would still be accepted.
- The branch keeps old versions. Changing the key doesn't protect those, so a leaked key exposes them.
- A Snowflake network policy that blocks GitHub's runners also blocks this workflow.

## Adding a pipeline

Create `pipelines/<environment>/<name>.yaml` and apply. The file name is the pipeline name: lower-case letters, digits and single underscores, starting with a letter. CSV and API pipelines need no new image.

| Key | Required | Meaning |
| --- | --- | --- |
| `type` | yes | `csv`, `api` or `custom` |
| `schedule` | yes | Five cron fields and a time zone, such as `"0 2 * * * UTC"` |
| `dataset` | yes | Target schema, created by dlt. It must be new or owned by the loader role, and can't be `PUBLIC`. |
| `egress` | yes | Hosts the job may reach, such as `api.example.com:443` or `*.example.com`. At least one, without `https://`. |
| `source` | yes | Settings for the type, described below |
| `secrets` | no | Secret names: lower-case letters, digits and underscores. Default: none. |
| `enabled` | no | Whether the schedule runs. Default: `false`. |
| `timeout_minutes` | no | Whole number from 1 to 2880 (2 days). Default: 60. |

Unknown keys are rejected. Quote dates and times, and don't use two dollar signs in a row. Write `${name}` anywhere in `source` to insert the value of a listed secret when the job starts. Never put a password, key or token directly in `source`: it would end up in Git, in the Terraform state and in the task definition.

Two days is also Snowflake's default limit for a single statement, `STATEMENT_TIMEOUT_IN_SECONDS`. If your account, user or warehouse has a lower value, that one applies.

Anyone who can read the repository can read the host and bucket names in its pipeline files. In a public repository, that is everyone.

### csv

See [`sales_csv.yaml`](pipelines/dev/sales_csv.yaml).

| Setting | Meaning |
| --- | --- |
| `bucket_url` | `s3://`, `az://` or `abfss://` address |
| `region_name` | S3 only. The bucket's region, which decides the egress host (see below). |
| `azure_storage_account_name` | Azure only, required |
| `files` | List of tables to load |

Each entry in `files` needs `table`, `glob` and a `write_disposition` of `append`, `replace` or `merge`. `merge` also needs `primary_key`. With `append` and `merge`, a run reads only files modified since the last one. `replace` reads every matching file, and fails if there are none.

The secret names are fixed:

- S3: `aws_access_key_id` and `aws_secret_access_key`. The egress host is `<bucket>.s3.<region>.amazonaws.com:443`, except in `us-east-1`, where it is `<bucket>.s3.amazonaws.com:443`.
- Azure: `azure_storage_account_key`. The egress host should be `<account>.blob.core.windows.net:443`; this comes from reading the client library, not from a test.

### api

`source` is passed unchanged to dlt's [REST API source](https://dlthub.com/docs/dlt-ecosystem/verified-sources/rest_api/basic), after secrets are filled in. See [`github_api.yaml`](pipelines/dev/github_api.yaml).

### custom

Set `module` in `source` to the name of a Python file in `runner/custom/`. Any other settings in `source` are yours to define. The file provides one function:

```python
def build(config, secrets):
    """config is the source section, secrets maps names to values; return a dlt source."""
```

Custom code is part of the image, so a change takes effect once the image workflow has pushed it. The code can read its secrets in plain text. Review it accordingly.

## Secrets

Terraform creates each secret with the value `REPLACE_ME` and never changes it afterwards, which keeps real values out of the Terraform state. A job refuses to start while a placeholder remains. Secret objects are named `<PIPELINE>__<SECRET>`, in upper case with two underscores:

```sql
USE ROLE ACCOUNTADMIN;  -- or your admin_role
ALTER SECRET ADMIN_DB.DLT_DEV.GITHUB_API__ACCESS_TOKEN
  SET SECRET_STRING = '<token>';
```

While a placeholder remains, the job's log ends with `secret '<name>' is unset or still the placeholder`.

The `github_api` example reads public repositories, so a fine-grained personal access token with access to public repositories only and no permissions is enough; it raises GitHub's rate limit. Don't use the token from `gh auth token`, which can write to your repositories. When the token expires, the run fails with a 401 until you set a new one.

## Running and checking a pipeline

Tasks are named `DLT_<PIPELINE>`, and `terraform output task_names` lists them in full. A task can be run by hand while it is switched off:

```sql
EXECUTE TASK ADMIN_DB.DLT_DEV.DLT_GITHUB_API;
```

The command returns before the run finishes. Check the outcome with:

```sql
SELECT name, state, error_message, scheduled_time, completed_time
FROM TABLE(ADMIN_DB.INFORMATION_SCHEMA.TASK_HISTORY(TASK_NAME => 'DLT_GITHUB_API'))
ORDER BY scheduled_time DESC;
```

The runner exits with an error when a load fails. Whether Snowflake then shows the task as `FAILED` is not confirmed, so check the logs and the loaded tables as well until it is.

A successful run ends its log with `Load package … is LOADED and contains no failed jobs`.

The job is named after the task with `_JOB` added. To read its last 200 log lines:

```sql
SELECT SYSTEM$GET_SERVICE_LOGS('ADMIN_DB.DLT_DEV.DLT_GITHUB_API_JOB', 0, 'runner', 200);
```

This works during a run and for a short time after it. Later, try the logs that Snowflake saved to the account's event table, which covers the last day by default:

```sql
SELECT * FROM TABLE(ADMIN_DB.DLT_DEV.DLT_GITHUB_API_JOB!SPCS_GET_LOGS());
```

Each run replaces the previous job.

### Where the data lands

Each pipeline loads into the schema named by its `dataset`, in the environment's database. dlt writes Snowflake names in upper case, so `dataset: github` in `dev` becomes `DEV_DLT.GITHUB`. Each resource becomes a table, such as `REPOS`. A nested list becomes a child table with two underscores, such as `REPOS__TOPICS`, linked to its parent through `_DLT_PARENT_ID`. dlt also keeps its own tables in the same schema: `_DLT_LOADS`, `_DLT_VERSION` and `_DLT_PIPELINE_STATE`.

```sql
SELECT * FROM DEV_DLT.GITHUB.REPOS;
SELECT * FROM DEV_DLT.GITHUB._DLT_LOADS ORDER BY inserted_at DESC;
```

A column that is empty in every row of a run isn't created until a later run has a value for it. dlt warns about this in the log.

### If a job can't reach Snowflake's stage

dlt uploads files to Snowflake's internal stage before loading them. The first deployment needed no egress rule for this, but an account with different network settings might. If a load fails while uploading, find the stage's host with:

```sql
SELECT value:type::STRING AS type, value:host::STRING AS host, value:port::STRING AS port
FROM TABLE(FLATTEN(INPUT => PARSE_JSON(SYSTEM$ALLOWLIST())))
WHERE value:type::STRING = 'STAGE';
```

Add it to the `.tfvars` file as `extra_egress_hosts = ["<host>:443"]` and apply. Don't put it in a pipeline file, which may be public. Plans then hide the host lists of all network rules, and the deploy workflow masks these hosts in its logs.

## Things to know

- Renaming a pipeline file recreates its secrets as placeholders, so set them again before the next run. It also loses the load history, which dlt stores under the pipeline name. The next run starts from the beginning: `append` tables load every matching file again and end up with duplicate rows, and incremental API cursors return to their initial value.
- Changing `dataset` also starts from the beginning, but in the new schema. The old tables stay as they are.
- Deleting a pipeline can leave its last job behind. Remove it with `DROP SERVICE IF EXISTS ADMIN_DB.DLT_DEV.DLT_<PIPELINE>_JOB;`.
- `terraform destroy` refuses to drop the database, because it holds the loaded data. To delete an environment and its data on purpose, first remove `prevent_destroy` from `snowflake_database.main` in `terraform/platform.tf`.
- Terraform rejects an empty pipelines folder, since that usually means a wrong path. If it is intended, add an empty `.gitkeep` file.
- All pipelines in an environment share one role. Code in one can use another's secrets and change its tables, so separate pipelines are not a security boundary.
- Terraform state is local unless you [deploy from GitHub](#deploying-from-github). `terraform/versions.tf` has a commented example of a shared backend.
- The warehouse may stay on for as long as a job runs. This is unconfirmed.
- Logs hide secrets in plain, URL-encoded and escaped form only. A Base64 copy would be visible, and so would anything custom code writes with `print`.
- Oracle is not supported yet.

## Development

Python tests for the runner and the scripts, from the repository root:

```powershell
uv run pytest
```

Terraform tests use a mocked provider and need no Snowflake login. They also validate the files in `pipelines/dev`. GitHub runs them on pull requests that change `terraform/`, `pipelines/` or `scripts/`.

```powershell
cd terraform
$env:TF_WORKSPACE = "default"
terraform init -backend=false
terraform test
Remove-Item Env:TF_WORKSPACE
```

The tests expect the `default` workspace and fail while `dev` is selected. `TF_WORKSPACE` overrides the selection for every Terraform command, including `plan` and `apply`, so don't skip the last line.

Each pull request gets one comment, updated on every run, with the result of the image build (its tests and checks included) and, if [plans on pull requests](#plans-on-pull-requests) are on, the plan's counts and changed resources. The Terraform checks and script tests show only as the pull request's own checks. Pull requests from forks and Dependabot get no comment.
