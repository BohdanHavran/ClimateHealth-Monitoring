output "ca_cert_pem" {
  description = "Public CA certificate. Clients use it to verify the server."
  value       = tls_self_signed_cert.ca.cert_pem
}

output "server_cert_pem" {
  description = "Public server certificate presented by the service."
  value       = tls_locally_signed_cert.server.cert_pem
}

output "server_key_parameter_arn" {
  description = "ARN of the SSM SecureString parameter that holds the server private key."
  value       = aws_ssm_parameter.server_key.arn
}
