output "arn" {
  description = "Certificate ARN. When wait_for_validation is true it resolves only after ACM has issued the certificate."
  value       = try(aws_acm_certificate_validation.this[0].certificate_arn, aws_acm_certificate.this.arn)
}

output "validation_records" {
  description = "DNS records to create, keyed by record name. The apex and its wildcard share one record."
  value = { for name, same in {
    for o in aws_acm_certificate.this.domain_validation_options :
    o.resource_record_name => { type = o.resource_record_type, value = o.resource_record_value }...
  } : name => same[0] }
}
