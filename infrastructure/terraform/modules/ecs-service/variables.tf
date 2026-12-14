variable "name" {
  type        = string
  description = "Name of the service. It is also the task family, the container name and the prefix of the execution role."
}

variable "cluster_arn" {
  type        = string
  description = "ARN of the cluster that runs the service."
}

variable "capacity_provider_strategy" {
  type = list(object({
    capacity_provider = string
    weight            = number
    base              = number
  }))
  description = "Where the tasks run: capacity providers with weight (share of tasks) and base (tasks placed there first). Fargate and EC2 providers cannot be mixed."
}

variable "fargate" {
  type        = bool
  default     = false
  description = "Run on Fargate: awsvpc only, task-level CPU and memory, a public IP for image pulls without NAT, /tmp on ephemeral storage instead of tmpfs."
}

variable "region" {
  type        = string
  description = "AWS region of the log group."
}

variable "image" {
  type        = string
  description = "Container image reference, pinned by digest or by a commit-SHA tag of an immutable repository."
  validation {
    condition     = can(regex("(@sha256:[a-f0-9]{64}|:[a-f0-9]{40})$", var.image))
    error_message = "Pin the image: repository@sha256:<64 hex characters> or repository:<40-hex commit SHA>."
  }
}

variable "container_port" {
  type        = number
  description = "Port the container listens on."
}

variable "host_port" {
  type        = number
  default     = null
  description = "Fixed host port in bridge mode; null lets Docker choose one. Ignored by awsvpc."
}

variable "protocol" {
  type        = string
  default     = "tcp"
  description = "Transport protocol of the port mapping."
  validation {
    condition     = contains(["tcp", "udp"], var.protocol)
    error_message = "Use tcp or udp."
  }
}

variable "app_protocol" {
  type        = string
  default     = null
  description = "Application protocol of the port mapping: http, http2 or grpc. Null leaves it unset."
  validation {
    condition     = var.app_protocol == null || contains(["http", "http2", "grpc"], coalesce(var.app_protocol, "http"))
    error_message = "Use http, http2, grpc or null."
  }
}

variable "network_mode" {
  type        = string
  default     = "bridge"
  description = "bridge uses the host address and egress; awsvpc gives the task its own private network interface."
  validation {
    condition     = contains(["bridge", "awsvpc"], var.network_mode)
    error_message = "Use bridge or awsvpc."
  }
}

variable "subnet_ids" {
  type        = list(string)
  default     = []
  description = "Subnets of the task network interface. Required for awsvpc."
}

variable "security_group_ids" {
  type        = list(string)
  default     = []
  description = "Security groups of the task network interface. Required for awsvpc."
}

variable "cpu" {
  type        = number
  description = "CPU units reserved for the container."
  validation {
    condition     = var.cpu > 0
    error_message = "Reserve at least one CPU unit."
  }
}

variable "memory" {
  type        = number
  description = "Hard memory limit of the container in MiB."
  validation {
    condition     = var.memory >= 6
    error_message = "ECS needs at least 6 MiB."
  }
}

variable "command" {
  type        = list(string)
  default     = null
  description = "Overrides the image command. Null keeps the image default."
}

variable "environment" {
  type        = map(string)
  default     = {}
  description = "Plain environment variables. Never put secrets here."
}

variable "secrets" {
  type        = map(string)
  default     = {}
  description = "SSM parameter ARNs or Secrets Manager ARNs (with an optional :json-key:: suffix) injected as environment variables, keyed by variable name."
}

variable "stop_timeout" {
  type        = number
  default     = 30
  description = "Seconds ECS waits after SIGTERM before it kills the container."
}

variable "readonly_root_filesystem" {
  type        = bool
  default     = true
  description = "Mount the root filesystem read-only. /tmp stays writable through tmpfs."
}

variable "tmp_size_mib" {
  type        = number
  default     = 64
  description = "Size of the in-memory /tmp mount; it counts against host memory."
}

variable "health_check" {
  type = object({
    command      = list(string)
    interval     = optional(number, 30)
    timeout      = optional(number, 5)
    retries      = optional(number, 3)
    start_period = optional(number, 30)
  })
  default     = null
  description = "Container health check, run inside the container. Null disables it."
}

variable "log_group_name" {
  type        = string
  description = "CloudWatch log group of the container."
}

variable "log_group_arn" {
  type        = string
  description = "ARN of that log group, granted to the execution role."
}

variable "repository_arns" {
  type        = list(string)
  description = "ECR repositories the execution role may pull from."
}


variable "desired_count" {
  type        = number
  default     = 1
  description = "Desired number of tasks. 0 keeps the service idle."
  validation {
    condition     = var.desired_count >= 0
    error_message = "Use zero or more tasks."
  }
}

variable "deployment_minimum_healthy_percent" {
  type        = number
  default     = 0
  description = "Healthy tasks kept during a deployment. 0 stops the old task first (a short outage, no spare host needed)."
}

variable "deployment_maximum_percent" {
  type        = number
  default     = 100
  description = "Upper bound of running tasks during a deployment. 200 needs capacity for two tasks."
}

variable "health_check_grace_period_seconds" {
  type        = number
  default     = null
  description = "Seconds the load balancer ignores failing checks after a task starts. Only valid with load_balancer."
}

variable "load_balancer" {
  type = object({
    listener_arn         = string
    vpc_id               = string
    host                 = string
    priority             = number
    health_check_path    = optional(string, "/")
    matcher              = optional(string, "200")
    interval             = optional(number, 30)
    timeout              = optional(number, 5)
    healthy_threshold    = optional(number, 2)
    unhealthy_threshold  = optional(number, 2)
    deregistration_delay = optional(number, 30)
  })
  default     = null
  description = "Put the service behind the HTTPS listener: a target group and a rule that forwards requests for host. Null keeps the service private."
}

variable "discovery" {
  type = object({
    namespace_id = string
    name         = optional(string)
    dns_ttl      = optional(number, 10)
  })
  default     = null
  description = "Cloud Map namespace that gets a name for the service (A records, awsvpc only). name defaults to the service name. Null skips registration."
}

variable "autoscaling" {
  type = object({
    min_capacity       = number
    max_capacity       = number
    cpu_target         = optional(number)
    memory_target      = optional(number)
    scale_out_cooldown = optional(number, 60)
    scale_in_cooldown  = optional(number, 300)
  })
  default     = null
  description = "Target-tracking autoscaling on average CPU and/or memory percent. Null keeps desired_count fixed."
  validation {
    condition     = var.autoscaling == null || try(var.autoscaling.cpu_target != null || var.autoscaling.memory_target != null, false)
    error_message = "Give cpu_target, memory_target or both."
  }
}

variable "wait_for_steady_state" {
  type        = bool
  default     = true
  description = "Wait until the deployment is stable before the apply finishes."
}

variable "force_new_deployment" {
  type        = bool
  default     = false
  description = "Start a new deployment on every apply, even without changes (restarts the tasks)."
}
