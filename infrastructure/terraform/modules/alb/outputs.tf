output "listener_arn" {
  description = "ARN of the HTTPS listener; services attach their rules to it."
  value       = aws_lb_listener.https.arn
}

output "dns" {
  description = "DNS name of the load balancer."
  value       = aws_lb.this.dns_name
}

output "zone_id" {
  description = "Route 53 zone ID of the load balancer."
  value       = aws_lb.this.zone_id
}
