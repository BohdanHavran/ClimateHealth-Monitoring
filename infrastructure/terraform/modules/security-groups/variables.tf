variable "name" {
  type        = string
  description = "Prefix of the security groups this module creates."
}

variable "vpc_id" {
  type        = string
  description = "VPC of the created security groups."
}

variable "existing" {
  type        = map(string)
  default     = {}
  description = "Security groups created elsewhere that rules may use, by name (for example alb, hosts, database)."
}

variable "create" {
  type        = set(string)
  default     = []
  description = "Names of the security groups to create, one per awsvpc service."
}

variable "rules" {
  type = list(object({
    group          = string
    direction      = string
    protocol       = optional(string, "tcp")
    port           = optional(number)
    to_port        = optional(number)
    cidr           = optional(string)
    prefix_list    = optional(string)
    security_group = optional(string)
    description    = optional(string)
  }))
  default     = []
  description = <<-EOT
    Rules by group name. Each has one peer: cidr, prefix_list (managed prefix list name) or security_group (a group name).
    A security_group peer is written once, as egress of the caller; the callee gets the matching ingress.
    Rules whose group or peer does not exist (for example a disabled service) are skipped.
  EOT
  validation {
    condition     = alltrue([for r in var.rules : contains(["ingress", "egress"], r.direction) && length(compact([r.cidr, r.prefix_list, r.security_group])) == 1 && (r.protocol == "-1" || r.port != null)])
    error_message = "Each rule needs direction ingress or egress, exactly one of cidr, prefix_list or security_group, and a port unless protocol is -1."
  }
}
