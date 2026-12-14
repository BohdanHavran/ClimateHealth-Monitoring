variable "subnet_ids" {
  description = "Public subnets of the load balancer."
  type        = list(string)
}

variable "security_group" {
  description = "Security group of the load balancer."
  type        = string
}

variable "certificate_arn" {
  description = "Issued ACM certificate for the HTTPS listener."
  type        = string
}


variable "ssl_policy" {
  description = "TLS policy of the HTTPS listener."
  type        = string
  default     = "ELBSecurityPolicy-TLS13-1-2-2021-06"
}

variable "idle_timeout" {
  description = "Seconds an idle connection stays open."
  type        = number
  default     = 60
}

variable "deletion_protection" {
  description = "Refuse deletion of the load balancer until this is turned off."
  type        = bool
  default     = false
}
