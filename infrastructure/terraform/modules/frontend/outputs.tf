output "domain" {
  description = "Domain name of the CloudFront distribution."
  value       = try(aws_cloudfront_distribution.this.domain_name, null)
}

output "distribution_id" {
  description = "ID of the CloudFront distribution."
  value       = try(aws_cloudfront_distribution.this.id, null)
}

output "bucket" {
  description = "Name of the frontend bucket."
  value       = try(aws_s3_bucket.frontend.id, null)
}

output "artifact_bucket" {
  description = "Name of the artifact bucket."
  value       = try(aws_s3_bucket.artifacts.id, null)
}

output "artifact_bucket_arn" {
  description = "ARN of the artifact bucket."
  value       = try(aws_s3_bucket.artifacts.arn, null)
}
