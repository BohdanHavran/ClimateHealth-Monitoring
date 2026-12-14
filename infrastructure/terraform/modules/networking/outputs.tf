output "vpc_id" {
  description = "ID of the VPC."
  value       = aws_vpc.this.id
}

output "public_subnet_ids" {
  description = "Public subnet IDs, one per availability zone. Available once the internet route exists."
  value       = aws_subnet.public[*].id
  depends_on  = [aws_route.internet, aws_route_table_association.public]
}

output "private_subnet_ids" {
  description = "Private subnet IDs without internet routes. Available once the S3 endpoint exists."
  value       = aws_subnet.private[*].id
  depends_on  = [aws_route_table_association.private, aws_vpc_endpoint.s3]
}

output "availability_zone" {
  description = "First availability zone in use; the single-AZ database is placed here."
  value       = local.zones[0]
}

output "alb_sg" {
  description = "Security group of the load balancer."
  value       = aws_security_group.alb.id
}

output "hosts_sg" {
  description = "Security group of the EC2 hosts and of every bridge-mode service."
  value       = aws_security_group.backend.id
}

output "mysql_sg" {
  description = "Security group of the database."
  value       = aws_security_group.mysql.id
}
