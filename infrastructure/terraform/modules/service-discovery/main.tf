# Private DNS namespace (Cloud Map). It creates a private hosted zone that only this VPC resolves.
resource "aws_service_discovery_private_dns_namespace" "this" {
  name = var.name
  vpc  = var.vpc_id
}
