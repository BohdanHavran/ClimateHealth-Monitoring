output "arns" {
  description = "Repository ARNs keyed by repository name."
  value       = { for k, v in aws_ecr_repository.ecr : k => v.arn }
}

output "urls" {
  description = "Repository URLs keyed by repository name."
  value       = { for k, v in aws_ecr_repository.ecr : k => v.repository_url }
}
