# A private CA and one server certificate for traffic inside the VPC. The CA key never leaves state.
# shortcut: the keys live in Terraform state (encrypted S3); move to AWS Private CA if more services need TLS.
resource "tls_private_key" "ca" {
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_self_signed_cert" "ca" {
  private_key_pem       = tls_private_key.ca.private_key_pem
  is_ca_certificate     = true
  validity_period_hours = var.ca_validity_hours
  early_renewal_hours   = var.early_renewal_hours
  allowed_uses          = ["cert_signing", "crl_signing"]

  subject {
    common_name = "${var.name} private CA"
  }
}

resource "tls_private_key" "server" {
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_cert_request" "server" {
  private_key_pem = tls_private_key.server.private_key_pem
  dns_names       = var.dns_names

  subject {
    common_name = var.dns_names[0]
  }
}

resource "tls_locally_signed_cert" "server" {
  cert_request_pem      = tls_cert_request.server.cert_request_pem
  ca_private_key_pem    = tls_private_key.ca.private_key_pem
  ca_cert_pem           = tls_self_signed_cert.ca.cert_pem
  validity_period_hours = var.server_validity_hours
  early_renewal_hours   = var.early_renewal_hours
  allowed_uses          = ["digital_signature", "server_auth"]
}

# Only the key is secret. Containers read it through the task execution role; the certificates are public.
resource "aws_ssm_parameter" "server_key" {
  name  = "/${var.name}/tls/server-key"
  type  = "SecureString"
  value = tls_private_key.server.private_key_pem
}
