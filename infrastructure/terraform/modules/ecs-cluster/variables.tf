variable "name" {
  type        = string
  description = "Name of the cluster; also the prefix of the host role, launch template, autoscaling group and capacity provider."
}

variable "host_groups" {
  type = map(object({
    spot = bool
    min  = number
    max  = number
  }))
  default     = {}
  description = "EC2 host groups keyed by capacity name (EC2, EC2_SPOT): Spot or on-demand, and the ASG size. Empty creates no hosts."
  validation {
    condition     = alltrue([for g in values(var.host_groups) : g.min >= 0 && g.min <= g.max && g.max >= 1])
    error_message = "Each host group needs 0 <= min <= max and max >= 1."
  }
}

variable "fargate_providers" {
  type        = list(string)
  default     = []
  description = "AWS Fargate providers to attach: FARGATE, FARGATE_SPOT or both."
  validation {
    condition     = alltrue([for p in var.fargate_providers : contains(["FARGATE", "FARGATE_SPOT"], p)])
    error_message = "Use FARGATE or FARGATE_SPOT."
  }
}

variable "log_retention_days" {
  type        = number
  default     = 7
  description = "Days CloudWatch keeps the logs of all services in the cluster."
  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.log_retention_days)
    error_message = "CloudWatch accepts only fixed retention values, for example 7, 14, 30 or 90."
  }
}

variable "ami_id" {
  type        = string
  default     = null
  description = "ECS-optimized AL2023 x86_64 AMI of the hosts. Required when host_groups is not empty."
  validation {
    condition     = var.ami_id == null ? length(var.host_groups) == 0 : can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.ami_id))
    error_message = "Use an AMI ID such as ami-0123456789abcdef0 when hosts are deployed."
  }
}

variable "instance_type" {
  type        = string
  default     = "t3.small"
  description = "EC2 instance type of the hosts."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Subnets of the autoscaling group."
}

variable "security_group" {
  type        = string
  description = "Security group of the host network interface."
}

variable "reserved_memory_mib" {
  type        = number
  default     = 256
  description = "Memory the ECS agent keeps for the operating system; tasks may use the remainder."
}

variable "root_volume_size_gb" {
  type        = number
  default     = 30
  description = "Size of the encrypted gp3 root volume of every host; at least the AMI snapshot (30 GB for ECS-optimized AL2023)."
  validation {
    condition     = var.root_volume_size_gb >= 30
    error_message = "The ECS-optimized AL2023 AMI snapshot is 30 GB; use 30 or more."
  }
}


variable "container_insights" {
  type        = bool
  default     = false
  description = "Turn on CloudWatch Container Insights (extra metrics, billed per metric)."
}

variable "tags" {
  type        = map(string)
  default     = {}
  description = "Tags applied to hosts, their volumes and the autoscaling group."
}
