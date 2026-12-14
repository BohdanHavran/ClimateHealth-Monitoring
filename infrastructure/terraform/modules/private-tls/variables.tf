variable "name" {
  type        = string
  description = "Prefix of the CA subject and of the SSM parameter path that holds the server key."
}

variable "dns_names" {
  type        = list(string)
  description = "Names the server certificate is valid for. The first one becomes the subject."
  validation {
    condition     = length(var.dns_names) > 0
    error_message = "Give at least one DNS name."
  }
}

variable "ca_validity_hours" {
  type        = number
  default     = 43800
  description = "Validity of the CA certificate (default 5 years)."
}

variable "server_validity_hours" {
  type        = number
  default     = 8760
  description = "Validity of the server certificate (default 1 year)."
}

variable "early_renewal_hours" {
  type        = number
  default     = 720
  description = "Terraform issues a new certificate on the next apply once less than this many hours remain."
}
