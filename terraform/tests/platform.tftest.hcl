mock_provider "snowflake" {
  # Mocked computed values: the provider normally fills these in.
  mock_resource "snowflake_schema" {
    defaults = {
      fully_qualified_name = "\"ADMIN_DB\".\"DLT\""
    }
  }

  mock_resource "snowflake_image_repository" {
    defaults = {
      fully_qualified_name = "\"ADMIN_DB\".\"DLT\".\"IMAGES\""
      show_output          = [{ repository_url = "example-org-example-acct.registry.snowflakecomputing.com/dev_dlt/dlt_platform/images" }]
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
  pipelines_path    = "tests/fixtures" # no pipelines, marked by .gitkeep
}

run "default_names" {
  command = plan

  assert {
    condition     = local.database == "DEV_DLT" && snowflake_database.main[0].name == "DEV_DLT"
    error_message = "database name"
  }
  assert {
    condition     = local.warehouse == "DEV_DLT_WH" && local.loader_role == "DEV_DLT_LOADER" && local.compute_pool == "DEV_DLT_POOL"
    error_message = "warehouse, role or pool name"
  }
  assert {
    condition     = local.platform_schema == "DLT" && snowflake_image_repository.images.name == "IMAGES"
    error_message = "schema or repository name"
  }
  assert {
    condition     = snowflake_database.admin[0].name == "ADMIN_DB" && snowflake_schema.platform.database == "ADMIN_DB"
    error_message = "the platform schema must be in the admin database"
  }
  assert {
    condition     = snowflake_grant_privileges_to_account_role.loader_admin_database.on_account_object[0].object_name == "ADMIN_DB" && snowflake_grant_privileges_to_account_role.loader_admin_database.privileges == toset(["USAGE"])
    error_message = "the loader may only use the admin database"
  }
  assert {
    condition     = snowflake_grant_privileges_to_account_role.loader_database.on_account_object[0].object_name == "DEV_DLT"
    error_message = "the loader creates its schemas in the data database"
  }
  assert {
    condition     = local.image_path == "/admin_db/dlt/images/dlt-runner:abc1234"
    error_message = "image path: ${local.image_path}"
  }
  assert {
    condition     = length(snowflake_service_user.ci) == 0 && output.ci_user == null
    error_message = "no CI user without github_repository"
  }
}

run "existing_database_is_used" {
  command = plan

  variables {
    create_database = false
    database_name   = "SHARED_DB"
  }

  assert {
    condition     = length(snowflake_database.main) == 0 && local.database == "SHARED_DB"
    error_message = "existing database not used"
  }
  assert {
    condition     = snowflake_schema.platform.database == "ADMIN_DB" && local.image_path == "/admin_db/dlt/images/dlt-runner:abc1234"
    error_message = "the platform schema stays in the admin database"
  }
  assert {
    condition     = local.loader_role == "DEV_DLT_LOADER"
    error_message = "other names still follow the prefix"
  }
}

run "existing_database_needs_a_name" {
  command = plan

  variables {
    create_database = false
  }

  expect_failures = [var.database_name]
}

run "existing_warehouse_is_used" {
  command = plan

  variables {
    create_warehouse = false
    warehouse_name   = "SHARED_WH"
  }

  assert {
    condition     = length(snowflake_warehouse.main) == 0 && local.warehouse == "SHARED_WH"
    error_message = "existing warehouse not used"
  }
}

run "existing_warehouse_needs_a_name" {
  command = plan

  variables {
    create_warehouse = false
  }

  expect_failures = [var.warehouse_name]
}

run "shared_account_uses_the_existing_admin_database" {
  command = plan

  variables {
    create_admin_database = false
    platform_schema       = "DLT_TEST"
  }

  assert {
    condition     = length(snowflake_database.admin) == 0 && snowflake_schema.platform.database == "ADMIN_DB" && snowflake_schema.platform.name == "DLT_TEST"
    error_message = "admin database must not be created"
  }
  assert {
    condition     = local.image_path == "/admin_db/dlt_test/images/dlt-runner:abc1234"
    error_message = "image path: ${local.image_path}"
  }
}

run "bad_platform_schema_is_rejected" {
  command = plan

  variables {
    platform_schema = "dlt-dev"
  }

  expect_failures = [var.platform_schema]
}

run "environment_tag_is_the_default" {
  command = plan

  variables {
    image_tag = null
  }

  assert {
    condition     = local.image_path == "/admin_db/dlt/images/dlt-runner:default"
    error_message = "image path: ${local.image_path}"
  }
}

run "latest_tag_is_rejected" {
  command = plan

  variables {
    image_tag = "latest"
  }

  expect_failures = [var.image_tag]
}

run "bad_prefix_is_rejected" {
  command = plan

  variables {
    name_prefix = "dev-1"
  }

  expect_failures = [var.name_prefix]
}

run "environment_must_match_workspace" {
  command = plan

  variables {
    environment = "prod"
  }

  expect_failures = [snowflake_account_role.loader]
}

run "reader_roles_get_reader_grants" {
  command = plan

  variables {
    reader_roles = ["ANALYST", "BI"]
  }

  assert {
    condition     = length(snowflake_grant_privileges_to_account_role.reader_database) == 2 && length(snowflake_grant_privileges_to_account_role.reader_future_schemas) == 2
    error_message = "each reader role needs USAGE on the database and future schemas"
  }
  assert {
    condition     = length(snowflake_grant_privileges_to_account_role.reader_future_tables) == 2 && length(snowflake_grant_privileges_to_account_role.reader_future_views) == 2
    error_message = "each reader role needs SELECT on future tables and views"
  }
  assert {
    condition     = snowflake_grant_privileges_to_account_role.reader_future_tables["BI"].privileges == toset(["SELECT"])
    error_message = "reader privileges on tables"
  }
}

run "ci_user_trusts_one_github_environment" {
  command = plan

  variables {
    github_repository = "o/r"
  }

  assert {
    condition     = snowflake_service_user.ci[0].name == "DEV_DLT_CI" && snowflake_service_user.ci[0].default_role == "DEV_DLT_CI"
    error_message = "CI user and role names"
  }
  assert {
    condition     = snowflake_service_user.ci[0].default_workload_identity[0].oidc[0].subject == "repo:o/r:environment:snowflake-image-default"
    error_message = "OIDC subject"
  }
  assert {
    condition     = snowflake_service_user.ci[0].default_workload_identity[0].oidc[0].issuer == "https://token.actions.githubusercontent.com"
    error_message = "OIDC issuer"
  }
  assert {
    condition     = snowflake_grant_privileges_to_account_role.ci_repository[0].privileges == toset(["READ", "WRITE"])
    error_message = "CI repository privileges"
  }
}

# GitHub's immutable subjects carry the owner and repository IDs.
run "ci_user_trusts_an_immutable_subject" {
  command = plan

  variables {
    github_repository = "example-owner@1234567/example-repo@7654321"
  }

  assert {
    condition     = snowflake_service_user.ci[0].default_workload_identity[0].oidc[0].subject == "repo:example-owner@1234567/example-repo@7654321:environment:snowflake-image-default"
    error_message = "OIDC subject with IDs"
  }
}

run "only_owner_id_is_rejected" {
  command = plan

  variables {
    github_repository = "example-owner@1234567/example-repo"
  }

  expect_failures = [var.github_repository]
}

run "only_repository_id_is_rejected" {
  command = plan

  variables {
    github_repository = "example-owner/example-repo@7654321"
  }

  expect_failures = [var.github_repository]
}

run "non_numeric_owner_id_is_rejected" {
  command = plan

  variables {
    github_repository = "example-owner@abc/example-repo@7654321"
  }

  expect_failures = [var.github_repository]
}

run "non_numeric_repository_id_is_rejected" {
  command = plan

  variables {
    github_repository = "example-owner@1234567/example-repo@abc"
  }

  expect_failures = [var.github_repository]
}

run "deploy_user_is_off_by_default" {
  command = plan

  variables {
    github_repository = "o/r"
  }

  assert {
    condition     = length(snowflake_service_user.deploy) == 0 && length(snowflake_grant_account_role.admin_to_deploy) == 0 && output.deploy_user == null
    error_message = "no deploy user without github_deploy"
  }
}

run "deploy_user_trusts_the_terraform_environment" {
  command = plan

  variables {
    github_repository = "example-owner@1234567/example-repo@7654321"
    github_deploy     = true
    admin_role        = "PLATFORM_ADMIN"
  }

  assert {
    condition     = length(snowflake_service_user.deploy) == 1 && snowflake_service_user.deploy[0].name == "DEV_DLT_DEPLOY" && output.deploy_user == "DEV_DLT_DEPLOY"
    error_message = "deploy user name; deploy.yml derives the same name from name_prefix"
  }
  assert {
    condition     = snowflake_service_user.deploy[0].default_workload_identity[0].oidc[0].subject == "repo:example-owner@1234567/example-repo@7654321:environment:snowflake-terraform-default"
    error_message = "OIDC subject"
  }
  assert {
    condition     = snowflake_service_user.deploy[0].default_workload_identity[0].oidc[0].issuer == "https://token.actions.githubusercontent.com"
    error_message = "OIDC issuer"
  }
  assert {
    condition     = snowflake_service_user.deploy[0].default_role == "PLATFORM_ADMIN" && snowflake_grant_account_role.admin_to_deploy[0].role_name == "PLATFORM_ADMIN" && snowflake_grant_account_role.admin_to_deploy[0].user_name == "DEV_DLT_DEPLOY"
    error_message = "the deploy user needs admin_role"
  }
  assert {
    condition     = snowflake_service_user.ci[0].default_workload_identity[0].oidc[0].subject == "repo:example-owner@1234567/example-repo@7654321:environment:snowflake-image-default"
    error_message = "the image user keeps its own environment"
  }
}

run "deploy_user_needs_a_repository" {
  command = plan

  variables {
    github_deploy = true
  }

  expect_failures = [var.github_deploy]
}

# Applies against the mock to check the outputs.
run "outputs" {
  variables {
    github_repository = "o/r"
  }

  assert {
    condition     = output.image_repository_url == "example-org-example-acct.registry.snowflakecomputing.com/dev_dlt/dlt_platform/images"
    error_message = "image_repository_url"
  }
  assert {
    condition     = output.ci_user == "DEV_DLT_CI"
    error_message = "ci_user"
  }
}
