output "name" {
  description = "Name of the cluster."
  value       = aws_ecs_cluster.this.name
}

output "arn" {
  description = "ARN of the cluster."
  value       = aws_ecs_cluster.this.arn
}

output "capacity_providers" {
  description = "Capacity provider name by capacity key (FARGATE, FARGATE_SPOT, EC2, EC2_SPOT). Resolves only after they are attached to the cluster."
  value       = merge({ for p in var.fargate_providers : p => p }, { for k, cp in aws_ecs_capacity_provider.host : k => cp.name })
  depends_on  = [aws_ecs_cluster_capacity_providers.this]
}

output "asg_names" {
  description = "Autoscaling group name by host group."
  value       = { for k, g in aws_autoscaling_group.host : k => g.name }
}

output "log_group_name" {
  description = "CloudWatch log group shared by the services of the cluster."
  value       = aws_cloudwatch_log_group.this.name
}

output "log_group_arn" {
  description = "ARN of that log group."
  value       = aws_cloudwatch_log_group.this.arn
}
