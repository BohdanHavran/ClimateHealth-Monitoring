output "vpc_id" { value = module.networking.vpc_id }
output "cloudfront_domain" { value = module.frontend.domain }
output "cloudfront_distribution_id" { value = module.frontend.distribution_id }
output "frontend_bucket" { value = module.frontend.bucket }
output "artifact_bucket" { value = module.frontend.artifact_bucket }
output "ecr_urls" { value = module.ecr.urls }
output "database_endpoint" { value = module.database.host }
output "alb_dns" { value = try(module.alb[0].dns, null) }
output "ecs_cluster" { value = try(module.backend[0].cluster, null) }
output "ecs_service" { value = try(module.backend[0].service, null) }
output "backend_asg" { value = try(module.backend[0].asg_name, null) }
output "task_definition_arn" { value = try(module.backend[0].task_definition_arn, null) }
output "capacity_provider" { value = try(module.backend[0].capacity_provider, null) }
output "acm_validation_records" {
  value = [for o in try(aws_acm_certificate.origin[0].domain_validation_options, []) : { name = o.resource_record_name, type = o.resource_record_type, value = o.resource_record_value }]
}
