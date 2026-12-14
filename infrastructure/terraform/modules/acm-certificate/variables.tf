variable "domain_name" {
  type        = string
  description = "Primary certificate name, for example example.net."
  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.domain_name))
    error_message = "Use a lowercase DNS name without scheme, path or trailing dot."
  }
}

variable "subject_alternative_names" {
  type        = list(string)
  default     = []
  description = "Extra names on the same certificate, for example [\"*.example.net\"]."
}

variable "wait_for_validation" {
  type        = bool
  default     = false
  description = "Block until ACM issues the certificate. Enable only after the DNS validation records exist."
}

variable "validation_timeout" {
  type        = string
  default     = "30m"
  description = "How long to wait for issuance when wait_for_validation is true."
}
