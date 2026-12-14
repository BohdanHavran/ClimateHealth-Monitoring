variable "name" {
  type        = string
  description = "DNS name of the private namespace, for example project-dev.internal. Services register as <service>.<name>."
  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.name))
    error_message = "Use a lowercase DNS name such as project-dev.internal."
  }
}

variable "vpc_id" {
  type        = string
  description = "VPC whose resolver answers for the namespace."
}
