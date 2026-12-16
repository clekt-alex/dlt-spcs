terraform {
  required_version = ">= 1.14"

  required_providers {
    snowflake = {
      source  = "snowflakedb/snowflake"
      version = "~> 2.25"
    }
  }

  # State is local by default. For a shared remote backend, uncomment and adapt
  # (one workspace per environment, so keep the key prefix per environment):
  #
  # backend "s3" {
  #   bucket       = "example-terraform-state"
  #   key          = "dlt-snowflake/terraform.tfstate"
  #   region       = "eu-west-1"
  #   use_lockfile = true
  # }
}
