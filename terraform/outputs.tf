output "image_repository_url" {
  description = "Registry URL of the image repository, used by docker login and push."
  value       = snowflake_image_repository.images.show_output[0].repository_url
}

output "ci_user" {
  description = "Service user for the GitHub Action, or null when github_repository is not set."
  value       = one(snowflake_service_user.ci[*].name)
}

output "deploy_user" {
  description = "Service user that runs Terraform from GitHub, or null when github_deploy is false."
  value       = one(snowflake_service_user.deploy[*].name)
}
