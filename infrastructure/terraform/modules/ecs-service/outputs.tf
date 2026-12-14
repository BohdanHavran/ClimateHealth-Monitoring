output "name" {
  description = "Name of the ECS service."
  value       = aws_ecs_service.this.name
}

output "task_definition_arn" {
  description = "ARN of the current task definition revision."
  value       = aws_ecs_task_definition.this.arn
}

output "execution_role_arn" {
  description = "ARN of the role ECS uses to pull the image, write logs and read secrets."
  value       = aws_iam_role.execution.arn
}

output "discovery_arn" {
  description = "ARN of the Cloud Map service, or null when the service is not registered."
  value       = one(aws_service_discovery_service.this[*].arn)
}

output "target_group_arn" {
  description = "ARN of the service target group, or null for a private service."
  value       = one(aws_lb_target_group.this[*].arn)
}
