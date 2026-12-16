mock_provider "snowflake" {
  mock_resource "snowflake_schema" {
    defaults = {
      fully_qualified_name = "\"DEV_DLT\".\"DLT_PLATFORM\""
    }
  }

  mock_resource "snowflake_image_repository" {
    defaults = {
      fully_qualified_name = "\"DEV_DLT\".\"DLT_PLATFORM\".\"IMAGES\""
      show_output          = [{ repository_url = "example.com/images" }]
    }
  }
}

mock_provider "snowflake" {
  alias = "loader"
}

variables {
  organization_name = "example-org"
  account_name      = "example-acct"
  user              = "example_user"
  environment       = "default"
  name_prefix       = "DEV"
  image_tag         = "abc1234"
  pipelines_path    = "tests/fixtures/valid"
}

run "valid_pair" {
  command = plan

  assert {
    condition = output.task_names == {
      orders_csv  = "DEV_DLT.DLT_PLATFORM.DLT_ORDERS_CSV"
      tickets_api = "DEV_DLT.DLT_PLATFORM.DLT_TICKETS_API"
    }
    error_message = "task names"
  }
  assert {
    condition     = length(snowflake_task.pipeline) == 2 && snowflake_task.pipeline["orders_csv"].name == "DLT_ORDERS_CSV" && snowflake_task.pipeline["orders_csv"].warehouse == "DEV_DLT_WH"
    error_message = "two tasks, run on the platform warehouse"
  }
  assert {
    condition     = snowflake_task.pipeline["orders_csv"].started == false && snowflake_task.pipeline["tickets_api"].started == true
    error_message = "started must follow enabled"
  }
  assert {
    condition     = snowflake_task.pipeline["orders_csv"].user_task_timeout_ms == 3600000 && snowflake_task.pipeline["tickets_api"].user_task_timeout_ms == 900000
    error_message = "timeout"
  }
  assert {
    condition     = snowflake_task.pipeline["tickets_api"].schedule[0].using_cron == "*/30 * * * * Europe/London"
    error_message = "schedule"
  }

  # The SQL around the specification, which is replaced by SPEC here.
  assert {
    condition = replace(snowflake_task.pipeline["orders_csv"].sql_statement, split("$$", snowflake_task.pipeline["orders_csv"].sql_statement)[1], "SPEC") == chomp(<<-EOT
      BEGIN
        DROP SERVICE IF EXISTS DEV_DLT.DLT_PLATFORM.DLT_ORDERS_CSV_JOB;
        EXECUTE JOB SERVICE
          IN COMPUTE POOL DEV_DLT_POOL
          NAME = DEV_DLT.DLT_PLATFORM.DLT_ORDERS_CSV_JOB
          EXTERNAL_ACCESS_INTEGRATIONS = (DEV_DLT_ORDERS_CSV_EAI)
          QUERY_WAREHOUSE = DEV_DLT_WH
          FROM SPECIFICATION $$SPEC$$;
      END;
    EOT
    )
    error_message = "SQL around the specification"
  }
  assert {
    condition     = strcontains(snowflake_task.pipeline["tickets_api"].sql_statement, "EXTERNAL_ACCESS_INTEGRATIONS = (DEV_DLT_TICKETS_API_EAI)")
    error_message = "each job uses its own integration"
  }

  # The whole decoded specification, apart from PIPELINE_CONFIG. Exact equality
  # also proves that nothing from the other pipeline is present.
  assert {
    condition = jsonencode(yamldecode(split("$$", snowflake_task.pipeline["orders_csv"].sql_statement)[1])) == jsonencode({
      spec = {
        containers = [{
          name  = "runner"
          image = "/dev_dlt/dlt_platform/images/dlt-runner:abc1234"
          env = {
            DESTINATION__SNOWFLAKE__CREDENTIALS__AUTHENTICATOR = "oauth"
            DESTINATION__SNOWFLAKE__CREDENTIALS__DATABASE      = "DEV_DLT"
            DESTINATION__SNOWFLAKE__CREDENTIALS__WAREHOUSE     = "DEV_DLT_WH"
            RUNTIME__DLTHUB_TELEMETRY                          = "false"
            PIPELINE_CONFIG = jsonencode({
              name    = "orders_csv"
              type    = "csv"
              dataset = "orders"
              secrets = ["aws_access_key_id", "aws_secret_access_key"]
              source = {
                bucket_url = "s3://orders-bucket/data"
                files      = [{ table = "orders", glob = "orders/*.csv", write_disposition = "append" }]
              }
            })
          }
          secrets = [
            {
              snowflakeSecret = { objectName = "DEV_DLT.DLT_PLATFORM.ORDERS_CSV__AWS_ACCESS_KEY_ID" }
              secretKeyRef    = "secret_string"
              envVarName      = "SECRET_AWS_ACCESS_KEY_ID"
            },
            {
              snowflakeSecret = { objectName = "DEV_DLT.DLT_PLATFORM.ORDERS_CSV__AWS_SECRET_ACCESS_KEY" }
              secretKeyRef    = "secret_string"
              envVarName      = "SECRET_AWS_SECRET_ACCESS_KEY"
            },
          ]
        }]
      }
    })
    error_message = "orders_csv specification"
  }
  assert {
    condition = yamldecode(split("$$", snowflake_task.pipeline["tickets_api"].sql_statement)[1]).spec.containers[0].secrets == [{
      snowflakeSecret = { objectName = "DEV_DLT.DLT_PLATFORM.TICKETS_API__ACCESS_TOKEN" }
      secretKeyRef    = "secret_string"
      envVarName      = "SECRET_ACCESS_TOKEN"
    }]
    error_message = "tickets_api secrets"
  }
  assert {
    condition     = !strcontains(lower(snowflake_task.pipeline["tickets_api"].sql_statement), "orders") && !strcontains(lower(snowflake_task.pipeline["orders_csv"].sql_statement), "tickets")
    error_message = "a job must not mention the other pipeline"
  }
  # "$${" is HCL's escape for a literal "${".
  assert {
    condition     = jsondecode(yamldecode(split("$$", snowflake_task.pipeline["tickets_api"].sql_statement)[1]).spec.containers[0].env.PIPELINE_CONFIG).source.client.auth.token == "$${access_token}"
    error_message = "secret references must reach the container literally"
  }
  assert {
    condition     = jsondecode(yamldecode(split("$$", snowflake_task.pipeline["tickets_api"].sql_statement)[1]).spec.containers[0].env.PIPELINE_CONFIG).source.client.headers.X-Note == "it's \"quoted\" \\ <é>"
    error_message = "special characters must survive the quoting"
  }

  assert {
    condition     = toset(keys(snowflake_secret_with_generic_string.pipeline)) == toset(["ORDERS_CSV__AWS_ACCESS_KEY_ID", "ORDERS_CSV__AWS_SECRET_ACCESS_KEY", "TICKETS_API__ACCESS_TOKEN"])
    error_message = "one secret per listed name"
  }
  assert {
    condition     = alltrue([for name, s in snowflake_secret_with_generic_string.pipeline : s.name == name && s.schema == "DLT_PLATFORM" && nonsensitive(s.secret_string) == "REPLACE_ME"])
    error_message = "secrets must hold the placeholder"
  }
  assert {
    condition     = snowflake_network_rule.pipeline["tickets_api"].name == "DLT_TICKETS_API_EGRESS" && snowflake_network_rule.pipeline["tickets_api"].mode == "EGRESS" && snowflake_network_rule.pipeline["tickets_api"].type == "HOST_PORT"
    error_message = "network rule"
  }
  assert {
    condition     = snowflake_network_rule.pipeline["tickets_api"].value_list == toset(["api.example.com:443", "auth.example.com:443"]) && snowflake_network_rule.pipeline["orders_csv"].value_list == toset(["orders-bucket.example.com:443"])
    error_message = "each rule lists only its own hosts"
  }
}

# Applies against the mock to check references between computed names.
run "wiring" {
  override_resource {
    target = snowflake_network_rule.pipeline["orders_csv"]
    values = { fully_qualified_name = "DEV_DLT.DLT_PLATFORM.RULE_ORDERS" }
  }
  override_resource {
    target = snowflake_network_rule.pipeline["tickets_api"]
    values = { fully_qualified_name = "DEV_DLT.DLT_PLATFORM.RULE_TICKETS" }
  }
  override_resource {
    target = snowflake_secret_with_generic_string.pipeline["TICKETS_API__ACCESS_TOKEN"]
    values = { fully_qualified_name = "DEV_DLT.DLT_PLATFORM.SECRET_TICKETS" }
  }

  assert {
    condition     = snowflake_external_access_integration.pipeline["orders_csv"].allowed_network_rules == toset(["DEV_DLT.DLT_PLATFORM.RULE_ORDERS"]) && snowflake_external_access_integration.pipeline["tickets_api"].allowed_network_rules == toset(["DEV_DLT.DLT_PLATFORM.RULE_TICKETS"])
    error_message = "each integration allows only its own rule"
  }
  assert {
    condition     = snowflake_external_access_integration.pipeline["orders_csv"].name == "DEV_DLT_ORDERS_CSV_EAI" && snowflake_external_access_integration.pipeline["orders_csv"].enabled
    error_message = "integration name"
  }
  assert {
    condition = alltrue([for name, g in snowflake_grant_privileges_to_account_role.pipeline_integration :
      g.account_role_name == "DEV_DLT_LOADER" && g.privileges == toset(["USAGE"]) &&
      g.on_account_object[0].object_type == "INTEGRATION" && g.on_account_object[0].object_name == "DEV_DLT_${upper(name)}_EAI"
    ]) && length(snowflake_grant_privileges_to_account_role.pipeline_integration) == 2
    error_message = "USAGE on each integration"
  }
  assert {
    condition = alltrue([for g in snowflake_grant_privileges_to_account_role.pipeline_secret :
      g.account_role_name == "DEV_DLT_LOADER" && g.privileges == toset(["READ"]) && g.on_schema_object[0].object_type == "SECRET"
    ]) && length(snowflake_grant_privileges_to_account_role.pipeline_secret) == 3
    error_message = "READ on each secret"
  }
  assert {
    condition     = snowflake_grant_privileges_to_account_role.pipeline_secret["TICKETS_API__ACCESS_TOKEN"].on_schema_object[0].object_name == "DEV_DLT.DLT_PLATFORM.SECRET_TICKETS"
    error_message = "each grant is on its own secret"
  }
}

run "defaults" {
  command = plan

  variables {
    pipelines_path = "tests/fixtures/minimal"
  }

  assert {
    condition     = snowflake_task.pipeline["hello_custom"].started == false && snowflake_task.pipeline["hello_custom"].user_task_timeout_ms == 3600000
    error_message = "disabled with a 60-minute timeout by default"
  }
  assert {
    condition     = length(snowflake_secret_with_generic_string.pipeline) == 0 && !can(yamldecode(split("$$", snowflake_task.pipeline["hello_custom"].sql_statement)[1]).spec.containers[0].secrets)
    error_message = "no secrets by default"
  }
  assert {
    condition     = jsondecode(yamldecode(split("$$", snowflake_task.pipeline["hello_custom"].sql_statement)[1]).spec.containers[0].env.PIPELINE_CONFIG).secrets == []
    error_message = "the runner requires a secrets list, even when empty"
  }
}

run "missing_folder_means_no_pipelines" {
  command = plan

  variables {
    pipelines_path = null
  }

  assert {
    condition     = length(output.task_names) == 0 && length(snowflake_task.pipeline) == 0 && local.pipelines_path == "./../pipelines/default"
    error_message = "no folder, no pipelines"
  }
}

# The asserts below also run when the expected failure happens, so each run
# proves both the failure and its message.
run "bad_name" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/bad_name"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = length(local.pipeline_errors) == 1 && startswith(local.pipeline_errors[0], "Bad-Name.yaml: the file name must ")
    error_message = join("\n", local.pipeline_errors)
  }
}

# "a__b" with secret "c" would share a name with "a" and "b__c", and "a_" with
# "b" would share one with "a" and "_b".
run "ambiguous_name" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/ambiguous_name"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = length(local.pipeline_errors) == 2 && startswith(local.pipeline_errors[0], "a_.yaml: the file name must ") && startswith(local.pipeline_errors[1], "a__b.yaml: the file name must ")
    error_message = join("\n", local.pipeline_errors)
  }
}

run "unknown_type" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/unknown_type"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: 'type' must be csv, api or custom"
    error_message = join("\n", local.pipeline_errors)
  }
}

run "missing_schedule" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/missing_schedule"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: 'schedule' is missing"
    error_message = join("\n", local.pipeline_errors)
  }
}

run "missing_keys" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/missing_keys"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == join("\n", [for k in ["type", "schedule", "dataset", "egress", "source"] : "p.yaml: '${k}' is missing"])
    error_message = join("\n", local.pipeline_errors)
  }
}

run "empty_egress" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/empty_egress"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: 'egress' must be a non-empty list of hosts such as api.example.com:443, without https://"
    error_message = join("\n", local.pipeline_errors)
  }
}

run "dollar_quotes" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/dollar_quotes"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: must not contain two dollar signs in a row, which would end the SQL string early"
    error_message = join("\n", local.pipeline_errors)
  }
}

run "platform_dataset" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/platform_dataset"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == join("\n", [for f in ["p", "q"] : "${f}.yaml: 'dataset' must not be the platform schema DLT_PLATFORM"])
    error_message = join("\n", local.pipeline_errors)
  }
}

run "wrong_types" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/wrong_types"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition = toset(local.pipeline_errors) == toset([
      "p.yaml: 'type' must be a string, not a list",
      "p.yaml: 'enabled' must be a boolean, not a string",
      "p.yaml: 'schedule' must be a string, not a number",
      "p.yaml: 'dataset' must be a string, not a number",
      "p.yaml: 'timeout_minutes' must be a number, not a string",
      "p.yaml: 'egress' must be a list, not a string",
      "p.yaml: 'secrets' must be a list, not a string",
      "p.yaml: 'source' must be a mapping, not a list",
    ])
    error_message = join("\n", local.pipeline_errors)
  }
}

run "bad_values" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/bad_values"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition = toset(local.pipeline_errors) == toset(flatten([for f in ["p", "q"] : [
      "${f}.yaml: 'schedule' must be five cron fields and a time zone, such as 0 2 * * * UTC",
      "${f}.yaml: 'dataset' must not be empty",
      "${f}.yaml: 'timeout_minutes' must be a whole number of at least 1",
      "${f}.yaml: 'egress' must be a non-empty list of hosts such as api.example.com:443, without https://",
      "${f}.yaml: 'secrets' must be a list of names made of lower-case letters, digits and underscores",
    ]]))
    error_message = join("\n", local.pipeline_errors)
  }
}

run "bad_yaml" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/bad_yaml"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: must be valid YAML with a mapping at the top level"
    error_message = join("\n", local.pipeline_errors)
  }
}

run "not_a_mapping" {
  command = plan
  variables {
    pipelines_path = "tests/fixtures/not_a_mapping"
  }
  expect_failures = [terraform_data.validate_pipelines]
  assert {
    condition     = join("\n", local.pipeline_errors) == "p.yaml: must be valid YAML with a mapping at the top level"
    error_message = join("\n", local.pipeline_errors)
  }
}
