output "namespace_id" {
  description = "ID of the namespace, passed to services that register in it."
  value       = aws_service_discovery_private_dns_namespace.this.id
}

output "name" {
  description = "DNS name of the namespace."
  value       = aws_service_discovery_private_dns_namespace.this.name
}
