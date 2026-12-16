# Authentication secrets (password, private key, token and so on) are read by
# the provider from SNOWFLAKE_* environment variables. Never add them here.
provider "snowflake" {
  organization_name = var.organization_name
  account_name      = var.account_name
  user              = var.user
  role              = var.admin_role

  # Preview resource: snowflake_external_access_integration (used per pipeline).
  preview_features_enabled = ["snowflake_external_access_integration_resource"]
}

# Creates the tasks, so the container runs as the loader role. The provider
# connects as soon as it is configured, so nothing may use this alias until the
# loader role exists and is granted to the user. First deployment:
#   terraform apply -target=snowflake_grant_account_role.loader_to_admin
provider "snowflake" {
  alias             = "loader"
  organization_name = var.organization_name
  account_name      = var.account_name
  user              = var.user
  role              = local.loader_role

  preview_features_enabled = ["snowflake_external_access_integration_resource"]
}
