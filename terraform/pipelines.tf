locals {
  # A relative pipelines_path is resolved against this configuration's folder,
  # including with terraform -chdir.
  pipelines_path = coalesce(var.pipelines_path, "${path.module}/../pipelines/${var.environment}")

  # File name => top-level keys, or null when the file is not a YAML mapping.
  # merge() is what rejects lists and scalars, and the JSON round trip rejects .inf.
  # Keys without a value count as absent.
  pipeline_files = {
    for file in fileset(local.pipelines_path, "*.yaml") : file => try({
      for key, value in merge(jsondecode(jsonencode(yamldecode(file("${local.pipelines_path}/${file}"))))) : key => value if value != null
    }, null)
  }

  # Terraform converts types silently, so types are read from the JSON form.
  pipeline_types = {
    for file, doc in local.pipeline_files : file => {
      for key, value in doc : key => lookup(
        { "\"" = "string", "[" = "list", "{" = "mapping", t = "boolean", f = "boolean" },
        substr(jsonencode(value), 0, 1),
        "number",
      )
    } if doc != null
  }

  pipeline_key_types = {
    type            = "string"
    schedule        = "string"
    dataset         = "string"
    egress          = "list"
    source          = "mapping"
    secrets         = "list"
    enabled         = "boolean"
    timeout_minutes = "number"
  }
  pipeline_required_keys = ["type", "schedule", "dataset", "egress", "source"]

  # Matches a host as a JSON string; also used for var.extra_egress_hosts.
  egress_host_pattern = "^\"(\\*\\.)?[0-9A-Za-z.-]+(:[0-9]+)?\"$"

  # Problems per file. The value checks use try(..., false) because a missing key
  # or a wrong type is already reported by the lists before them.
  pipeline_file_errors = {
    for file, doc in local.pipeline_files : file => concat(
      # Secret objects are named <PIPELINE>__<SECRET>. Without a double or
      # trailing underscore in the pipeline name, no two pairs share a name.
      can(regex("^[a-z][a-z0-9]*(_[a-z0-9]+)*\\.yaml$", file)) ? [] : [
        "the file name must start with a lower-case letter and contain only lower-case letters, digits and single underscores between them"
      ],
      doc != null ? [] : ["must be valid YAML with a mapping at the top level, and without .inf or .nan"],
      [
        for key in local.pipeline_required_keys : "'${key}' is missing"
        if doc != null && !can(local.pipeline_types[file][key])
      ],
      [for key in try(keys(doc), []) : "unknown key '${key}'" if !contains(keys(local.pipeline_key_types), key)],
      [
        for key, type in local.pipeline_key_types : "'${key}' must be a ${type}, not a ${local.pipeline_types[file][key]}"
        if try(local.pipeline_types[file][key] != type, false)
      ],
      [
        for message, failed in {
          "'type' must be csv, api or custom" = try(
            local.pipeline_types[file].type == "string" && !contains(["csv", "api", "custom"], doc.type), false
          )
          "'schedule' must be five cron fields and a time zone, such as 0 2 * * * UTC" = try(
            local.pipeline_types[file].schedule == "string" && !can(regex("^([0-9A-Za-z*/,#-]+ +){5}[A-Za-z][0-9A-Za-z_/+-]*$", doc.schedule)), false
          )
          "'dataset' must not be empty" = try(
            local.pipeline_types[file].dataset == "string" && trimspace(doc.dataset) == "", false
          )
          # Only if the data goes into the admin database too. dlt normalizes names, so
          # dlt-dev and dltDev are also DLT_DEV.
          "'dataset' must not be the platform schema ${local.platform_schema}" = try(
            local.database == local.admin_database && replace(lower(doc.dataset), "/[^a-z0-9]/", "") == replace(lower(local.platform_schema), "_", ""), false
          )
          # dlt would find the existing schema, where the loader role can't create tables.
          "'dataset' must not be PUBLIC, which the loader role does not own" = try(lower(trimspace(doc.dataset)) == "public", false)
          # Snowflake's STATEMENT_TIMEOUT_IN_SECONDS is 2 days by default, and the lower of the two limits wins.
          "'timeout_minutes' must be a whole number from 1 to 2880 (2 days)" = try(
            local.pipeline_types[file].timeout_minutes == "number" && (doc.timeout_minutes < 1 || doc.timeout_minutes > 2880 || doc.timeout_minutes != floor(doc.timeout_minutes)), false
          )
          "'egress' must be a non-empty list of hosts such as api.example.com:443 or *.example.com, without https://, and ports up to 65535" = try(
            local.pipeline_types[file].egress == "list" && (length(doc.egress) == 0 || !alltrue([
              for host in doc.egress : can(regex(local.egress_host_pattern, jsonencode(host))) && try(tonumber(split(":", host)[1]), 0) <= 65535
            ])), false
          )
          "'secrets' must be a list of names made of lower-case letters, digits and underscores" = try(
            local.pipeline_types[file].secrets == "list" && !alltrue([for name in doc.secrets : can(regex("^\"[a-z0-9_]+\"$", jsonencode(name)))]), false
          )
          # yamldecode turns an unquoted date into a full timestamp, which then
          # differs from the text in the file.
          "dates and times must be quoted, otherwise Terraform rewrites them" = try(
            !alltrue([
              for timestamp in regexall("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}(?:\\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})", jsonencode(doc)) :
              strcontains(file("${local.pipelines_path}/${file}"), timestamp)
            ]), false
          )
          "must not contain two dollar signs in a row, which would end the SQL string early" = strcontains(jsonencode(doc), "$$")
        } : message if failed
      ],
    )
  }

  # An empty folder is more likely a mistyped path, and would destroy every
  # pipeline object together with its secret values.
  pipeline_folder_errors = (
    length(fileset(local.pipelines_path, "*.{yaml,yml}")) > 0 || fileexists("${local.pipelines_path}/.gitkeep") ? [] : [
      "no *.yaml files in ${local.pipelines_path}; if that is intended, add an empty .gitkeep file to the folder"
    ]
  )
  pipeline_errors = concat(
    local.pipeline_folder_errors,
    [for file in fileset(local.pipelines_path, "*.yml") : "${file}: rename it to ${trimsuffix(file, ".yml")}.yaml"],
    flatten([for file, errors in local.pipeline_file_errors : [for error in errors : "${file}: ${error}"]]),
  )

  # Only valid files get this far, so nothing below can fail on bad input.
  pipelines = {
    for file, doc in local.pipeline_files : trimsuffix(file, ".yaml") => {
      type            = doc.type
      enabled         = try(doc.enabled, false)
      schedule        = doc.schedule
      dataset         = doc.dataset
      timeout_minutes = try(doc.timeout_minutes, 60)
      egress          = doc.egress
      secrets         = distinct(try(doc.secrets, []))
      source          = doc.source
      task            = "DLT_${upper(trimsuffix(file, ".yaml"))}"
      integration     = "${var.name_prefix}_DLT_${upper(trimsuffix(file, ".yaml"))}_EAI"
    } if length(local.pipeline_file_errors[file]) == 0
  }

  # Secret object name => pipeline.
  pipeline_secrets = merge([
    for name, pipeline in local.pipelines : { for secret in pipeline.secrets : "${upper(name)}__${upper(secret)}" => name }
  ]...)

  pipeline_specs = {
    for name, pipeline in local.pipelines : name => yamlencode({
      spec = {
        containers = [merge(
          {
            name  = "runner"
            image = local.image_path
            env = {
              PIPELINE_CONFIG = jsonencode({
                name    = name
                type    = pipeline.type
                dataset = pipeline.dataset
                source  = pipeline.source
                secrets = pipeline.secrets
              })
              DESTINATION__SNOWFLAKE__CREDENTIALS__AUTHENTICATOR = "oauth"
              DESTINATION__SNOWFLAKE__CREDENTIALS__DATABASE      = local.database
              DESTINATION__SNOWFLAKE__CREDENTIALS__WAREHOUSE     = local.warehouse
              # dlt's telemetry host is not in the egress list.
              RUNTIME__DLTHUB_TELEMETRY = "false"
            }
          },
          length(pipeline.secrets) == 0 ? {} : {
            secrets = [for secret in pipeline.secrets : {
              snowflakeSecret = { objectName = "${local.admin_database}.${local.platform_schema}.${upper(name)}__${upper(secret)}" }
              secretKeyRef    = "secret_string"
              envVarName      = "SECRET_${upper(secret)}"
            }]
          },
        )]
      }
    })
  }
}

# Stops the plan with one readable line per problem.
resource "terraform_data" "validate_pipelines" {
  lifecycle {
    precondition {
      condition     = length(local.pipeline_errors) == 0
      error_message = "Invalid pipeline configuration in ${local.pipelines_path}:\n${join("\n", local.pipeline_errors)}"
    }
  }
}

resource "snowflake_network_rule" "pipeline" {
  for_each = local.pipelines

  database = snowflake_schema.platform.database
  schema   = snowflake_schema.platform.name
  name     = "${each.value.task}_EGRESS"
  mode     = "EGRESS"
  type     = "HOST_PORT"

  # A set, so duplicates disappear. Extra hosts are sensitive and hide the whole
  # list in plans. Indexing, unlike a conditional, leaves it visible without them.
  value_list = [
    each.value.egress,
    concat(each.value.egress, var.extra_egress_hosts),
  ][nonsensitive(length(var.extra_egress_hosts)) == 0 ? 0 : 1]

  depends_on = [terraform_data.validate_pipelines]
}

resource "snowflake_external_access_integration" "pipeline" {
  for_each = local.pipelines

  name                  = each.value.integration
  enabled               = true
  allowed_network_rules = [snowflake_network_rule.pipeline[each.key].fully_qualified_name]
}

resource "snowflake_grant_privileges_to_account_role" "pipeline_integration" {
  for_each = local.pipelines

  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "INTEGRATION"
    object_name = snowflake_external_access_integration.pipeline[each.key].name
  }
}

# An operator sets the real value with ALTER SECRET, which keeps it out of state.
# The runner refuses to start while the placeholder is still there.
resource "snowflake_secret_with_generic_string" "pipeline" {
  for_each = local.pipeline_secrets

  database      = snowflake_schema.platform.database
  schema        = snowflake_schema.platform.name
  name          = each.key
  secret_string = "REPLACE_ME"

  lifecycle {
    ignore_changes = [secret_string]
  }

  depends_on = [terraform_data.validate_pipelines]
}

resource "snowflake_grant_privileges_to_account_role" "pipeline_secret" {
  for_each = local.pipeline_secrets

  account_role_name = snowflake_account_role.loader.name
  privileges        = ["READ"]

  on_schema_object {
    object_type = "SECRET"
    object_name = snowflake_secret_with_generic_string.pipeline[each.key].fully_qualified_name
  }
}

# Created as the loader role: a job service runs as the role that owns its task.
resource "snowflake_task" "pipeline" {
  provider = snowflake.loader
  for_each = local.pipelines

  database             = snowflake_schema.platform.database
  schema               = snowflake_schema.platform.name
  name                 = each.value.task
  warehouse            = local.warehouse
  started              = each.value.enabled
  user_task_timeout_ms = each.value.timeout_minutes * 60 * 1000

  schedule {
    using_cron = each.value.schedule
  }

  # format() because "$$" directly before an interpolation is HCL's escape.
  sql_statement = format(
    chomp(<<-EOT
      BEGIN
        DROP SERVICE IF EXISTS %[1]s;
        EXECUTE JOB SERVICE
          IN COMPUTE POOL %[2]s
          NAME = %[1]s
          EXTERNAL_ACCESS_INTEGRATIONS = (%[3]s)
          QUERY_WAREHOUSE = %[4]s
          FROM SPECIFICATION $$%[5]s$$;
      END;
    EOT
    ),
    "${local.admin_database}.${local.platform_schema}.${each.value.task}_JOB",
    local.compute_pool,
    each.value.integration,
    local.warehouse,
    local.pipeline_specs[each.key],
  )

  # The loader role needs every grant before it can create or start a task.
  depends_on = [
    terraform_data.validate_pipelines,
    snowflake_grant_account_role.loader_to_admin,
    snowflake_grant_privileges_to_account_role.loader_database,
    snowflake_grant_privileges_to_account_role.loader_schema,
    snowflake_grant_privileges_to_account_role.loader_repository,
    snowflake_grant_privileges_to_account_role.loader_warehouse,
    snowflake_grant_privileges_to_account_role.loader_pool,
    snowflake_grant_privileges_to_account_role.loader_execute_task,
    snowflake_grant_privileges_to_account_role.pipeline_integration,
    snowflake_grant_privileges_to_account_role.pipeline_secret,
  ]
}

output "task_names" {
  description = "Pipeline name to full task name, as used by EXECUTE TASK."
  value       = { for name, pipeline in local.pipelines : name => "${local.admin_database}.${local.platform_schema}.${pipeline.task}" }
}
