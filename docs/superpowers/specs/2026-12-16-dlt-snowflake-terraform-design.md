# dlt on Snowflake with Terraform: design

Status: approved 2026-12-16; image build by GitHub Actions and Terraform deployment and pull request plans from GitHub added at the user's request afterwards
Date: 2026-12-16

## Intent

Terraform sets up everything needed to run dlt pipelines inside Snowflake on Snowpark Container Services (SPCS), on a schedule. It starts from [Module 2 of the dltHub Snowflake course](https://github.com/dlt-hub/dlthub-education/tree/main/courses/Snowflake/Module_02), which does this by hand for one GitHub pipeline.

Requested so far:

- the module's setup expressed as Terraform
- generic to dlt, with CSV, Oracle and APIs as the common sources
- one shared image for all pipelines
- CSV and API pipelines first, Oracle later
- a GitHub Action that builds and pushes the image
- a GitHub Action that runs Terraform, with state on a separate branch for now
- a Terraform plan on pull requests, for dev only, behind an approval

The wider purpose and who will operate it have not been stated. Everything marked "our call" below is a proposal.

## Goals

- Adding a CSV or ordinary REST API source means adding one YAML file and running `terraform apply`. No Python, no image rebuild.
- No credentials in the image, in Git or in Terraform state.
- Each job is given only the hosts and secrets its pipeline lists. This is per-job wiring, not a hard boundary; see Roles.

## Non-goals for the first version

- Oracle, including any private connectivity to it. See Adding Oracle later.
- External S3 staging. Snowflake's internal stage is dlt's default and needs no AWS account.
- Transformations after loading.
- Isolating pipelines from each other with a separate role for each.
- Running ad hoc jobs through Terraform. The provider's job resource is a preview feature and executes the job when created. `EXECUTE TASK` covers manual runs.

## Approaches considered

| Approach | Trade-off |
|---|---|
| One shared image, pipelines as config (chosen by the user) | Little repeated code and one image to patch. An image change affects every pipeline. |
| One image per pipeline with a reusable Terraform module | Full isolation, but more images to build, patch and keep consistent. |

The chosen approach fits because dlt has built-in sources for all three types: `filesystem` for CSV, `rest_api` for APIs and, later, `sql_database` for Oracle.

## How it works

1. A Snowflake Task fires on the pipeline's schedule.
2. The task drops the previous job service of the same name, then runs `EXECUTE JOB SERVICE` synchronously with an inline specification.
3. The specification names the shared image, passes the pipeline's config as JSON in the `PIPELINE_CONFIG` environment variable, and maps Snowflake secrets to environment variables.
4. The runner in the image reads the config, builds the matching dlt source and loads it to Snowflake.
5. dlt restores its incremental state from the destination, so the container keeps nothing between runs.

The module's stage for specification files is dropped, because the specification is inline.

## Pipeline files

One file per pipeline in `pipelines/<environment>/`; the file name is the pipeline name (lower-case letters, digits and underscores). Terraform reads them with `fileset` and `yamldecode`.

```yaml
# pipelines/dev/sales_csv.yaml
type: csv                     # csv | api | custom
enabled: false                # whether the task is started
schedule: "0 2 * * * UTC"     # cron with time zone
dataset: sales                # target schema
timeout_minutes: 60
egress: ["example-bucket.s3.eu-west-2.amazonaws.com:443"]
secrets: [aws_access_key_id, aws_secret_access_key]
source:
  bucket_url: s3://example-bucket/sales
  files:
    - table: orders
      glob: "orders/*.csv"
      write_disposition: append
```

```yaml
# pipelines/dev/github_api.yaml, source section: dlt's rest_api config, passed through
source:
  client:
    base_url: https://api.github.com
    auth: { type: bearer, token: "${access_token}" }
  resources:
    - name: repos
      write_disposition: replace
      endpoint: { path: orgs/dlt-hub/repos }
```

- `${name}` in `source` is replaced by the runner with the value of that secret. Terraform never sees the value.
- CSV loads only files modified since the last run, using `modification_date`. `bucket_url` covers S3 and Azure. CSV credentials use fixed secret names: `aws_access_key_id` and `aws_secret_access_key`, or `azure_storage_account_key`, with `azure_storage_account_name` set in `source`.
- `type: custom` names a Python module in the image's `custom/` folder that exposes `build(config, secrets)` and returns a dlt source. This type does need an image rebuild.

## Terraform

Provider `snowflakedb/snowflake`, version `~> 2.25`, Terraform 1.14 or later. One root configuration.

Shared resources:

- database, warehouse and loader role, created by default. The database and warehouse can be existing ones instead, through `create_database` and `create_warehouse`.
- platform schema for the image repository, tasks, network rules and secrets
- image repository
- compute pool: `CPU_X64_XS`, 1 node minimum, 60-second auto-suspend, configurable maximum nodes
- grants to the loader role: `USAGE` and `CREATE SCHEMA` on the database; `USAGE`, `CREATE SERVICE` and `CREATE TASK` on the platform schema; `READ` on the image repository; `USAGE` on the warehouse; `USAGE` and `MONITOR` on the pool; `EXECUTE TASK` on the account

Per pipeline:

- one egress network rule, holding the file's hosts and any `extra_egress_hosts` from the `.tfvars` file
- one external access integration and its `USAGE` grant
- one secret per listed name, with `READ` granted to the loader role
- one task

**Roles.** The container logs in as the role that owns the service, which is the task's owner. Tasks are therefore created through a provider alias using the loader role, and the Terraform user must be granted that role. Everything else uses an admin role, `ACCOUNTADMIN` by default, because compute pools, integrations and the `EXECUTE TASK` grant are account-level. (Our call: whoever applies this has those rights.)

All pipelines share the loader role, so code running in one container could in principle use another pipeline's secrets or write to its schema. That is acceptable while the same team writes and reviews every pipeline. Untrusted `custom` code would need a role per pipeline, which changes the Terraform structure.

**Readers.** dlt creates the target schemas, so the loader role owns them. A `reader_roles` list grants existing roles `USAGE` on the database and on future schemas, and `SELECT` on future tables and views.

**Preview feature.** `snowflake_external_access_integration` is a preview resource in the provider and must be listed in `preview_features_enabled`. Its schema may change between minor versions, so the lock file is committed.

**Secrets.** Terraform creates each secret with a placeholder and ignores later changes to the value. An operator sets the real value once with `ALTER SECRET`. This is what keeps credentials out of state.

**Snowflake login.** dlt uses the OAuth token that SPCS places in the container (`authenticator = "oauth"`). There is no Snowflake password, and this path needs no external access integration.

**State.** Local by default, with a commented remote backend example. Deploying from GitHub adds an encrypted copy on a branch; see below. Each environment has its own Terraform workspace, `.tfvars` file, name prefix and pipeline folder, so enabling a pipeline in dev does not enable it in prod. Terraform stops if the workspace and the `environment` variable disagree. (Our call, until the operator is known.)

## Image

- Python 3.14 slim, non-root user, dependencies locked with uv: `dlt[snowflake,s3,az]`, `pandas`.
- `.dockerignore` is an allow-list, so a local `.dlt/secrets.toml` cannot be copied in.
- A GitHub Actions workflow tests the runner and builds for `linux/amd64`. Pull requests stop there. Pushes to `main` that touch the runner, and manual runs from `main`, also push to Snowflake, tagged with the commit SHA. Nobody needs Docker locally.
- The workflow logs in with GitHub's short-lived OIDC token, so no Snowflake key is stored in GitHub. Terraform creates its service user, which trusts only this repository's `snowflake-image-<environment>` GitHub environment, and a role that can only use the image repository.
- The repository is public. Pipeline files and workflow logs are therefore public too, including any host and bucket names in them.
- The tag is a Terraform variable with no default, and `latest` is rejected.

## Deployment from GitHub

Optional, and off by default. `deploy.yml` plans after a merge to `main`, waits for approval and applies the saved plan. Pull requests never reach it; they have their own workflow, described below.

- **Login.** With `github_deploy = true`, Terraform creates one service user that trusts the `snowflake-terraform-<environment>` GitHub environment. Both jobs use it, so a required reviewer approves twice: before the plan and before the apply. The user holds the admin role in both jobs. A plan-only user with fewer rights was not attempted.
- **State.** The `terraform-state` branch holds one Fernet-encrypted file per environment, because the repository is public. `scripts/tfstate.py` pulls and pushes it, never forces, and refuses a state with another environment's name, another lineage or an older serial, or one that did not start from the stored state. It retries a push once if only another environment changed in between. Terraform still sees an ordinary local file.
- **Exact plan.** The plan travels between jobs as an encrypted artifact. Terraform rejects it if the state has changed since.
- **Failure.** The state is pushed after a failed apply too. If that push fails, the encrypted state is kept as an artifact. `ci-terraform.sh` passes a cancel signal to Terraform and waits, and stops an apply after 50 minutes, so the stored state is not a snapshot of a running apply.
- **Pull requests.** `terraform-plan.yml` plans a pull request against dev and never applies or stores state. It uses the same GitHub environment and admin user, so a reviewer approves every plan and the environment must accept `refs/pull/*/merge`. Test and prod accept only `main`. The workflow and its scripts come from the pull request, which leaves the approval as the only real protection. Forks and Dependabot are skipped.
- **Limits.** There is no lock against a local apply, and losing the key means losing the stored state. A shared backend with locking would remove both limits and should replace the branch once there is somewhere to host it.

The OIDC login, the approval steps, plans on pull requests and cancelling an apply on GitHub are unproven until the first live run.

## First deployment

1. `terraform apply` with every pipeline `enabled: false`.
2. Run the GitHub Actions workflow to build and push the image, then set `image_tag` to the tag it reports and apply.
3. Set secret values.
4. Run each task once with `EXECUTE TASK` and check the result.
5. Set `enabled: true` and apply again.

## Failure handling

The runner exits non-zero on any extract or load error. The build must confirm that this marks the task run as failed; if it does not, the task must check the job status and raise an error. Alerting is left for later. Container logs come from `SYSTEM$GET_SERVICE_LOGS` until the next run drops the service.

## Testing

- Runner: unit tests for config parsing, secret substitution and source construction, plus CSV and API runs into local DuckDB.
- Terraform: `fmt`, `validate` and `terraform test` with a mocked provider, covering naming, invalid config and disabled pipelines.
- Pull request comment: `terraform.yml`, `terraform-plan.yml` and `image.yml` call `pr-comment.yml`, which keeps one comment with the results of all three. Jobs that write it queue, so none overwrites or loses another's rows. That job alone may write to pull requests, and it checks out no code. From a plan it accepts three integers and nothing else; a small script, tested with pytest, takes them from Terraform's JSON output.
- State script: pytest against local Git repositories, including a concurrent push.
- End to end: one API pipeline in a real Snowflake account, run by someone with access. The account must allow external access integrations, which should be checked first on a trial account.

## Adding Oracle later

Oracle would be a new `type: oracle` using dlt's `sql_database` source and the `oracledb` driver. It needs a change to the runner and a new image; the Terraform for tasks, secrets and egress is reused.

Settle these first:

- Can Snowflake reach the database? If it is private, Snowflake's outbound private connectivity requires Business Critical edition or higher, plus a separately configured endpoint. The alternative is running dlt closer to the database, outside this design.
- Does the database require Oracle's native network encryption? The driver's thin mode does not support it, so the image would need the Oracle client.

## Left to the builder

File layout, module boundaries, exact resource names, and validation messages.
