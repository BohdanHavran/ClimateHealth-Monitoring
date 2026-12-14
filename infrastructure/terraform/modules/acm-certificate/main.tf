# Public ACM certificate validated through DNS. The zone is hosted outside AWS, so the module
# exposes the records to create by hand (see the validation_records output) instead of managing them.
resource "aws_acm_certificate" "this" {
  domain_name               = var.domain_name
  subject_alternative_names = var.subject_alternative_names
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_acm_certificate_validation" "this" {
  count           = var.wait_for_validation ? 1 : 0
  certificate_arn = aws_acm_certificate.this.arn

  timeouts {
    create = var.validation_timeout
  }
}
