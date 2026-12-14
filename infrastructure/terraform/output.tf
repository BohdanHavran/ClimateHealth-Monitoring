output "vpc_id" { value = module.networking.vpc_id }
output "cloudfront_domain" { value = module.frontend.domain }
output "cloudfront_distribution_id" { value = module.frontend.distribution_id }
output "frontend_bucket" { value = module.frontend.bucket }
output "artifact_bucket" { value = module.frontend.artifact_bucket }
output "ecr_urls" { value = module.ecr.urls }
output "database_endpoint" { value = module.database.host }
output "alb_dns" { value = try(module.alb[0].dns, null) }
output "ecs_cluster" { value = module.cluster.name }
output "services" { value = { for key, s in module.service : key => s.name } }
output "asg_names" { value = module.cluster.asg_names }
output "task_definition_arns" { value = { for key, s in module.service : key => s.task_definition_arn } }
output "capacity_providers" { value = module.cluster.capacity_providers }
output "security_groups" { value = module.security.ids }
output "acm_validation_records" { value = try(module.certificate[local.base_domain].validation_records, {}) }
