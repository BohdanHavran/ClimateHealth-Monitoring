# One ACM certificate for the apex and all subdomains of the zone that holds origin_hostname
# (api.example.net -> example.net + *.example.net). DNS lives outside AWS: add the record from
# the acm_validation_records output by hand. Validation only blocks the application layer.
locals {
  origin_labels = var.origin_hostname == null ? [] : split(".", var.origin_hostname)
  base_domain   = length(local.origin_labels) < 3 ? null : join(".", slice(local.origin_labels, 1, length(local.origin_labels)))
}

resource "aws_acm_certificate" "origin" {
  count                     = local.base_domain == null ? 0 : 1
  domain_name               = local.base_domain
  subject_alternative_names = ["*.${local.base_domain}"]
  validation_method         = "DNS"
  lifecycle { create_before_destroy = true }
}

resource "aws_acm_certificate_validation" "origin" {
  count           = var.deploy_application ? 1 : 0
  certificate_arn = aws_acm_certificate.origin[0].arn
  timeouts { create = "30m" }
}
