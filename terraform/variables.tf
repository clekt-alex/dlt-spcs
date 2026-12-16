variable "organization_name" {
  type        = string
  description = "Snowflake organization name (the part before the dash in the account identifier)."
}

variable "account_name" {
  type        = string
  description = "Snowflake account name within the organization."
}

variable "user" {
  type        = string
  description = "Snowflake user that runs Terraform. Authentication secrets come from SNOWFLAKE_* environment variables."
}

variable "environment" {
  type        = string
  description = "Environment name. Must equal the Terraform workspace and names the pipelines folder."

  validation {
    condition     = can(regex("^[a-z][a-z0-9_-]*$", var.environment))
    error_message = "environment must start with a lower-case letter and contain only lower-case letters, digits, hyphens and underscores."
  }
}

variable "name_prefix" {
  type        = string
  description = "Prefix for every object name, for example DEV gives DEV_DLT, DEV_DLT_WH and so on."

  validation {
    condition     = can(regex("^[A-Z][A-Z0-9_]*$", var.name_prefix))
    error_message = "name_prefix must be upper case: letters, digits and underscores, starting with a letter."
  }
}

variable "image_tag" {
  type        = string
  default     = null
  description = "Tag of the dlt-runner image. Unset, the tasks use the tag named after the environment, which every push from main moves. Set a commit SHA to pin an image."

  validation {
    condition     = var.image_tag == null || (can(regex("^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$", var.image_tag)) && var.image_tag != "latest")
    error_message = "image_tag must be a valid image tag and must not be \"latest\"."
  }
}

variable "github_repository" {
  type        = string
  default     = null
  description = "GitHub repository allowed to push images through OIDC, as it appears in the token subject: owner@<id>/name@<id> when the repository uses immutable subjects (the default for those created after July 15, 2026), otherwise owner/name. To find it, run gh api repos/<owner>/<name>/actions/oidc/customization/sub and take sub_claim_prefix without the leading repo:. When null, no CI user is created."

  validation {
    condition     = var.github_repository == null || can(regex("^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+|[A-Za-z0-9_.-]+@[0-9]+/[A-Za-z0-9_.-]+@[0-9]+)$", var.github_repository))
    error_message = "github_repository must look like owner/name, or owner@<id>/name@<id> with both numeric IDs when the repository uses immutable subjects. Use sub_claim_prefix from: gh api repos/<owner>/<name>/actions/oidc/customization/sub, without the leading repo:."
  }
}

variable "github_deploy" {
  type        = bool
  default     = false
  description = "Create a service user with admin_role that GitHub Actions uses to run Terraform. Needs github_repository."

  validation {
    condition     = !var.github_deploy || var.github_repository != null
    error_message = "github_deploy needs github_repository."
  }
}

variable "admin_role" {
  type        = string
  default     = "ACCOUNTADMIN"
  description = "Role used for account-level objects: compute pool, integrations and the EXECUTE TASK grant."
}

variable "create_database" {
  type        = bool
  default     = true
  description = "Create the database for the loaded data, <name_prefix>_DLT. When false, set database_name to an existing one."
}

variable "database_name" {
  type        = string
  default     = null
  description = "Existing database for the loaded data, when create_database is false."

  validation {
    condition     = var.create_database || var.database_name != null
    error_message = "database_name is required when create_database is false."
  }
}

variable "admin_database_name" {
  type        = string
  default     = "ADMIN_DB"
  description = "Database that holds the platform schema: tasks, secrets, network rules and the image repository."

  validation {
    condition     = can(regex("^[A-Z][A-Z0-9_]*$", var.admin_database_name))
    error_message = "admin_database_name must be upper case: letters, digits and underscores, starting with a letter."
  }
}

variable "create_admin_database" {
  type        = bool
  default     = true
  description = "Create admin_database_name. With two environments in one account, set this to false in all but one of them."
}

variable "platform_schema" {
  type        = string
  default     = "DLT"
  description = "Schema in the admin database for this environment's platform objects. Use DLT with one environment per account, and DLT_<ENVIRONMENT> when environments share one."

  validation {
    condition     = can(regex("^[A-Z][A-Z0-9_]*$", var.platform_schema))
    error_message = "platform_schema must be upper case: letters, digits and underscores, starting with a letter."
  }
}

variable "create_warehouse" {
  type        = bool
  default     = true
  description = "Create the warehouse. When false, set warehouse_name to an existing one."
}

variable "warehouse_name" {
  type        = string
  default     = null
  description = "Existing warehouse to use when create_warehouse is false."

  validation {
    condition     = var.create_warehouse || var.warehouse_name != null
    error_message = "warehouse_name is required when create_warehouse is false."
  }
}

variable "max_nodes" {
  type        = number
  default     = 1
  description = "Maximum nodes of the compute pool."

  validation {
    condition     = var.max_nodes >= 1 && var.max_nodes == floor(var.max_nodes)
    error_message = "max_nodes must be a whole number of at least 1."
  }
}

variable "reader_roles" {
  type        = list(string)
  default     = []
  description = "Existing roles that get read access to the database, including future schemas, tables and views."
}

variable "extra_egress_hosts" {
  type        = list(string)
  default     = []
  nullable    = false
  sensitive   = true # plan logs can be public
  description = "Hosts that every pipeline may reach, added to the egress list in its file. Meant for hosts that should not be in a public pipeline file, such as Snowflake's internal stage host."

  validation {
    condition = alltrue([
      for host in var.extra_egress_hosts : can(regex(local.egress_host_pattern, jsonencode(host))) && try(tonumber(split(":", host)[1]), 0) <= 65535
    ])
    error_message = "extra_egress_hosts must be a list of hosts such as api.example.com:443 or *.example.com, without https://, and ports up to 65535."
  }
}

variable "pipelines_path" {
  type        = string
  default     = null
  description = "Folder with the pipeline files. When null, ../pipelines/<environment>."
}
