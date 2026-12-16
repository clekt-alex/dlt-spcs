# Stands in for an operator's ALTER SECRET: leaves a real value in the state.
terraform {
  required_providers {
    snowflake = {
      source = "snowflakedb/snowflake"
    }
  }
}

resource "snowflake_secret_with_generic_string" "pipeline" {
  for_each = toset(["TICKETS_API__ACCESS_TOKEN"])

  database      = "DEV_DLT"
  schema        = "DLT_PLATFORM"
  name          = each.key
  secret_string = "set-by-operator"
}
