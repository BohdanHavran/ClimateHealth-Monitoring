output "ids" {
  description = "Security group ID by name, existing and created. Resolves once every rule exists, so tasks start with their network open."
  value       = local.ids
  depends_on  = [aws_vpc_security_group_ingress_rule.this, aws_vpc_security_group_egress_rule.this]
}
