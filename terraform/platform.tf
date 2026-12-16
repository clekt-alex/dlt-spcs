locals {
  # The loaded data, one schema per dataset.
  database = var.create_database ? snowflake_database.main[0].name : var.database_name
  # The tasks, secrets, network rules and image repository, in one schema of the admin database.
  admin_database  = var.create_admin_database ? snowflake_database.admin[0].name : var.admin_database_name
  platform_schema = var.platform_schema

  warehouse    = var.create_warehouse ? snowflake_warehouse.main[0].name : var.warehouse_name
  loader_role  = "${var.name_prefix}_DLT_LOADER"
  compute_pool = "${var.name_prefix}_DLT_POOL"

  image_repository = "IMAGES"
  ci_name          = "${var.name_prefix}_DLT_CI"
  deploy_user      = "${var.name_prefix}_DLT_DEPLOY" # deploy.yml builds the same name

  # The image workflow pushes every image from main under its commit SHA and under the
  # environment's name, so the tasks pick up each push unless image_tag pins a SHA.
  image_tag = coalesce(var.image_tag, var.environment)

  # Path used in the service specification, lower case except for the tag.
  image_path = "/${lower(local.admin_database)}/${lower(local.platform_schema)}/${lower(local.image_repository)}/dlt-runner:${local.image_tag}"
}

# The database holds loaded data, so Terraform refuses to destroy it. Don't change
# name_prefix after the first deployment: it renames the database in place, but
# secrets and image repositories are recreated, which loses secret values and images.
# To tear down an environment on purpose, remove prevent_destroy first.
resource "snowflake_database" "main" {
  count = var.create_database ? 1 : 0

  name = "${var.name_prefix}_DLT"

  lifecycle {
    prevent_destroy = true
  }
}

# Shared by everything an account runs, not only by dlt, so Terraform refuses to destroy
# it. With two environments in one account, only one of them creates it: set
# create_admin_database = false in the other.
resource "snowflake_database" "admin" {
  count = var.create_admin_database ? 1 : 0

  name = var.admin_database_name

  lifecycle {
    prevent_destroy = true
  }
}

resource "snowflake_warehouse" "main" {
  count = var.create_warehouse ? 1 : 0

  name                = "${var.name_prefix}_DLT_WH"
  warehouse_size      = "XSMALL"
  auto_suspend        = 60
  auto_resume         = "true"
  initially_suspended = true
}

# The loader role owns the services and tasks, so the container logs in as it.
resource "snowflake_account_role" "loader" {
  name = local.loader_role

  lifecycle {
    precondition {
      condition     = terraform.workspace == var.environment
      error_message = "Workspace \"${terraform.workspace}\" does not match environment \"${var.environment}\". Run: terraform workspace select ${var.environment}"
    }
  }
}

# Lets the admin login use the loader role (needed by the snowflake.loader alias).
resource "snowflake_grant_account_role" "loader_to_admin" {
  role_name        = snowflake_account_role.loader.name
  parent_role_name = var.admin_role
}

resource "snowflake_schema" "platform" {
  database = local.admin_database
  name     = local.platform_schema
}

resource "snowflake_image_repository" "images" {
  database = snowflake_schema.platform.database
  schema   = snowflake_schema.platform.name
  name     = local.image_repository
}

resource "snowflake_compute_pool" "main" {
  name                = local.compute_pool
  instance_family     = "CPU_X64_XS"
  min_nodes           = 1
  max_nodes           = var.max_nodes
  auto_suspend_secs   = 60
  auto_resume         = "true"
  initially_suspended = "true"
}

# Grants to the loader role.
resource "snowflake_grant_privileges_to_account_role" "loader_database" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE", "CREATE SCHEMA"]

  on_account_object {
    object_type = "DATABASE"
    object_name = local.database
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_admin_database" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "DATABASE"
    object_name = local.admin_database
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_schema" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE", "CREATE SERVICE", "CREATE TASK"]

  on_schema {
    schema_name = snowflake_schema.platform.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_repository" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["READ"]

  on_schema_object {
    object_type = "IMAGE REPOSITORY"
    object_name = snowflake_image_repository.images.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_warehouse" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "WAREHOUSE"
    object_name = local.warehouse
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_pool" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["USAGE", "MONITOR"]

  on_account_object {
    object_type = "COMPUTE POOL"
    object_name = snowflake_compute_pool.main.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_execute_task" {
  account_role_name = snowflake_account_role.loader.name
  privileges        = ["EXECUTE TASK"]
  on_account        = true
}

# Read access for existing roles. dlt creates the target schemas, so grants on
# future objects are what make later loads readable.
resource "snowflake_grant_privileges_to_account_role" "reader_database" {
  for_each = toset(var.reader_roles)

  account_role_name = each.key
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "DATABASE"
    object_name = local.database
  }
}

resource "snowflake_grant_privileges_to_account_role" "reader_future_schemas" {
  for_each = toset(var.reader_roles)

  account_role_name = each.key
  privileges        = ["USAGE"]

  on_schema {
    future_schemas_in_database = local.database
  }
}

resource "snowflake_grant_privileges_to_account_role" "reader_future_tables" {
  for_each = toset(var.reader_roles)

  account_role_name = each.key
  privileges        = ["SELECT"]

  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_database        = local.database
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "reader_future_views" {
  for_each = toset(var.reader_roles)

  account_role_name = each.key
  privileges        = ["SELECT"]

  on_schema_object {
    future {
      object_type_plural = "VIEWS"
      in_database        = local.database
    }
  }
}

# CI access: GitHub's OIDC token only, no password or key. The role can push
# images and nothing else. The audience list is left unset so Snowflake's
# default applies, which is what the GitHub Action's token audience matches.
resource "snowflake_account_role" "ci" {
  count = var.github_repository == null ? 0 : 1

  name = local.ci_name
}

resource "snowflake_service_user" "ci" {
  count = var.github_repository == null ? 0 : 1

  name         = local.ci_name
  default_role = snowflake_account_role.ci[0].name

  default_workload_identity {
    oidc {
      issuer  = "https://token.actions.githubusercontent.com"
      subject = "repo:${var.github_repository}:environment:snowflake-image-${var.environment}"
    }
  }
}

resource "snowflake_grant_account_role" "ci_to_user" {
  count = var.github_repository == null ? 0 : 1

  role_name = snowflake_account_role.ci[0].name
  user_name = snowflake_service_user.ci[0].name
}

resource "snowflake_grant_privileges_to_account_role" "ci_database" {
  count = var.github_repository == null ? 0 : 1

  account_role_name = snowflake_account_role.ci[0].name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "DATABASE"
    object_name = local.admin_database
  }
}

resource "snowflake_grant_privileges_to_account_role" "ci_schema" {
  count = var.github_repository == null ? 0 : 1

  account_role_name = snowflake_account_role.ci[0].name
  privileges        = ["USAGE"]

  on_schema {
    schema_name = snowflake_schema.platform.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "ci_repository" {
  count = var.github_repository == null ? 0 : 1

  account_role_name = snowflake_account_role.ci[0].name
  privileges        = ["READ", "WRITE"]

  on_schema_object {
    object_type = "IMAGE REPOSITORY"
    object_name = snowflake_image_repository.images.fully_qualified_name
  }
}

# Runs Terraform from GitHub, in deploy.yml and terraform-plan.yml. It holds
# admin_role, so whoever can run a job in this GitHub environment has that role.
resource "snowflake_service_user" "deploy" {
  count = var.github_deploy ? 1 : 0

  name         = local.deploy_user
  default_role = var.admin_role

  default_workload_identity {
    oidc {
      issuer  = "https://token.actions.githubusercontent.com"
      subject = "repo:${var.github_repository}:environment:snowflake-terraform-${var.environment}"
    }
  }
}

resource "snowflake_grant_account_role" "admin_to_deploy" {
  count = var.github_deploy ? 1 : 0

  role_name = var.admin_role
  user_name = snowflake_service_user.deploy[0].name
}
