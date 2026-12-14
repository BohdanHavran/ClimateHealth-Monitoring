variable "environment" {
  type        = string
  description = "Separate HCP workspace environment."
  validation {
    condition     = contains(["dev", "production"], var.environment)
    error_message = "Use dev or production."
  }
}
variable "aws_region" {
  type        = string
  nullable    = false
  description = "Explicitly approve the costed region and regional RDS CA."
  validation {
    condition     = var.aws_region == "eu-north-1"
    error_message = "Use eu-north-1 (Stockholm)."
  }
}
variable "vpc_cidr" {
  type        = string
  default     = "10.42.0.0/16"
  description = "A /16 IPv4 VPC with three public and two private /24 subnets."
  validation {
    condition     = can(cidrnetmask(var.vpc_cidr)) && try(tonumber(split("/", var.vpc_cidr)[1]) == 16, false)
    error_message = "Provide a reviewed IPv4 /16 CIDR."
  }
}
variable "cluster" {
  type = object({
    container_insights = optional(bool, false)
    log_retention_days = optional(number, 7)
    default_capacity   = optional(map(object({ weight = optional(number, 1), base = optional(number, 0) })), { EC2_SPOT = {} })
    ec2 = optional(object({
      ami_id              = optional(string)
      instance_type       = optional(string, "t3.small")
      reserved_memory_mib = optional(number, 256)
      root_volume_size_gb = optional(number, 30)
      on_demand           = optional(object({ min = optional(number, 0), max = optional(number, 1) }), {})
      spot                = optional(object({ min = optional(number, 0), max = optional(number, 1) }), {})
    }), {})
    security_group = optional(object({ ingress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []), egress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []) }), {})
  })
  default     = {}
  description = <<-EOT
    ECS cluster. default_capacity: capacity strategy of services without their own `capacity`, keyed by
    FARGATE, FARGATE_SPOT, EC2 (on-demand hosts) or EC2_SPOT (Spot hosts), each with weight (share of tasks) and base
    (tasks placed there first). ec2: the hosts, created only for EC2/EC2_SPOT used by an enabled service; ami_id is then required.
    security_group: rules of the hosts group, which bridge-mode services share.
  EOT
  validation {
    condition     = length(var.cluster.default_capacity) > 0 && alltrue([for k in keys(var.cluster.default_capacity) : contains(["FARGATE", "FARGATE_SPOT", "EC2", "EC2_SPOT"], k)]) && (alltrue([for k in keys(var.cluster.default_capacity) : startswith(k, "FARGATE")]) || alltrue([for k in keys(var.cluster.default_capacity) : startswith(k, "EC2")])) && anytrue([for c in values(var.cluster.default_capacity) : c.weight > 0]) && length([for c in values(var.cluster.default_capacity) : c if c.base > 0]) <= 1
    error_message = "Capacity uses FARGATE/FARGATE_SPOT or EC2/EC2_SPOT (AWS does not mix them in one strategy), at least one weight > 0 and base on at most one provider."
  }
  validation {
    condition     = (var.cluster.ec2.ami_id == null ? true : can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.cluster.ec2.ami_id))) && alltrue([for g in [var.cluster.ec2.on_demand, var.cluster.ec2.spot] : g.min >= 0 && g.min <= g.max && contains([1, 2], g.max)])
    error_message = "Use an AMI ID such as ami-0123456789abcdef0, and 0 <= min <= max with max 1, or 2 for a reviewed rolling deployment."
  }
  validation {
    condition     = alltrue([for r in concat(var.cluster.security_group.ingress, var.cluster.security_group.egress) : length(compact([r.cidr, r.prefix_list, r.security_group])) == 1 && (r.protocol == "-1" || r.port != null)]) && alltrue([for r in var.cluster.security_group.ingress : r.security_group == null])
    error_message = "Each rule needs exactly one of cidr, prefix_list or security_group and a port (unless protocol is -1). Write security_group rules as egress of the caller; the callee gets the ingress."
  }
}
variable "alb" {
  type = object({
    ssl_policy          = optional(string, "ELBSecurityPolicy-TLS13-1-2-2021-06")
    idle_timeout        = optional(number, 60)
    deletion_protection = optional(bool, false)
    security_group      = optional(object({ ingress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []), egress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []) }), {})
  })
  default     = {}
  description = "Load balancer; it exists only while an external service is enabled. Routes come from services[*].alb_target_group; the ALB-to-service rule is added for every external service."
  validation {
    condition     = alltrue([for r in concat(var.alb.security_group.ingress, var.alb.security_group.egress) : length(compact([r.cidr, r.prefix_list, r.security_group])) == 1 && (r.protocol == "-1" || r.port != null)]) && alltrue([for r in var.alb.security_group.ingress : r.security_group == null])
    error_message = "Each rule needs exactly one of cidr, prefix_list or security_group and a port (unless protocol is -1). Write security_group rules as egress of the caller; the callee gets the ingress."
  }
}
variable "services" {
  type = map(object({
    type                      = string
    enabled                   = optional(bool, true)
    image                     = optional(string)
    repository                = optional(string)
    cpu                       = number
    memory                    = number
    desired_count             = optional(number, 0)
    container_port            = number
    host_port                 = optional(number)
    app_protocol              = optional(string)
    command                   = optional(list(string))
    stop_timeout              = optional(number, 30)
    tmp_size_mib              = optional(number, 64)
    environment               = optional(map(string), {})
    secrets                   = optional(list(string), [])
    private_tls               = optional(string)
    health_check              = optional(object({ command = list(string), interval = optional(number, 30), timeout = optional(number, 5), retries = optional(number, 3), start_period = optional(number, 30) }))
    health_check_grace_period = optional(number)
    min_healthy_percent       = optional(number, 0)
    max_percent               = optional(number, 100)
    force_new_deployment      = optional(bool, false)
    capacity                  = optional(map(object({ weight = optional(number, 1), base = optional(number, 0) })))
    security_group            = optional(object({ ingress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []), egress = optional(list(object({ port = optional(number), to_port = optional(number), protocol = optional(string, "tcp"), cidr = optional(string), prefix_list = optional(string), security_group = optional(string), description = optional(string) })), []) }), {})
    alb_target_group = optional(object({
      dns_name             = string
      priority             = number
      health_check_path    = optional(string, "/")
      matcher              = optional(string, "200")
      interval             = optional(number, 30)
      timeout              = optional(number, 5)
      healthy_threshold    = optional(number, 2)
      unhealthy_threshold  = optional(number, 2)
      deregistration_delay = optional(number, 30)
    }))
    autoscaling = optional(object({
      min_capacity       = number
      max_capacity       = number
      cpu_target         = optional(number)
      memory_target      = optional(number)
      scale_out_cooldown = optional(number, 60)
      scale_in_cooldown  = optional(number, 300)
    }))
  }))
  default     = {}
  description = <<-EOT
    Every ECS service, keyed by name. The key is the service name, its ECR repository suffix (unless `repository` is set)
    and, for internal services, its private DNS name <key>.<environment namespace>.
    type: "external" is behind the ALB (needs alb_target_group); "internal" has no ALB and is reached only inside the VPC.
    capacity: where tasks run, as cluster.default_capacity (used when null). On Fargate every service uses awsvpc;
          on EC2 an external service uses bridge (host network, needs host_port) and an internal one awsvpc.
    security_group: rules of the service's group (its own in awsvpc, the hosts group in bridge). security_group peers name
          alb, hosts, database or another service key.
    alb_target_group.dns_name: the first label of the host name the listener rule matches, e.g. "api" for api.<domain>.
    enabled: false leaves the service out. image: digest from this environment's ECR repository.
    secrets: DB_USER, DB_PASS (RDS-managed secret) or names from runtime_secret_arns.
    private_tls: "server" or "client" for the Terraform-issued ML certificate.
    force_new_deployment: true restarts the service's tasks on every apply, even when nothing changed.
    environment values may use {db_host}, {region}, {ml_host}.
  EOT
  validation {
    condition = alltrue([for key, s in var.services :
      s.image == null ? !s.enabled : (can(regex("@sha256:[a-f0-9]{64}$", s.image)) && startswith(s.image, "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.aws_region}.amazonaws.com/${local.name}-${coalesce(s.repository, key)}@sha256:"))
    ])
    error_message = "Each image must be an immutable digest from this account, region and environment's ECR repository of that service."
  }
  validation {
    condition = alltrue([for s in values(var.services) :
      s.type == "external" ? s.alb_target_group != null : (s.type == "internal" && s.alb_target_group == null)
    ])
    error_message = "type is external (with alb_target_group) or internal (without alb_target_group)."
  }
  validation {
    condition     = alltrue([for key, s in var.services : !contains(["alb", "hosts", "database"], key) && (s.capacity == null ? true : length(s.capacity) > 0 && alltrue([for k in keys(s.capacity) : contains(["FARGATE", "FARGATE_SPOT", "EC2", "EC2_SPOT"], k)]) && (alltrue([for k in keys(s.capacity) : startswith(k, "FARGATE")]) || alltrue([for k in keys(s.capacity) : startswith(k, "EC2")])) && anytrue([for c in values(s.capacity) : c.weight > 0]) && length([for c in values(s.capacity) : c if c.base > 0]) <= 1)])
    error_message = "Service keys alb, hosts and database are reserved. Capacity uses FARGATE/FARGATE_SPOT or EC2/EC2_SPOT (AWS does not mix them in one strategy), at least one weight > 0 and base on at most one provider."
  }
  validation {
    condition     = alltrue([for s in values(var.services) : alltrue([for r in concat(s.security_group.ingress, s.security_group.egress) : length(compact([r.cidr, r.prefix_list, r.security_group])) == 1 && (r.protocol == "-1" || r.port != null)]) && alltrue([for r in s.security_group.ingress : r.security_group == null])])
    error_message = "Each rule needs exactly one of cidr, prefix_list or security_group and a port (unless protocol is -1). Write security_group rules as egress of the caller; the callee gets the ingress."
  }
  validation {
    condition     = alltrue([for s in values(var.services) : (s.desired_count == 0 || s.enabled) && (s.private_tls == null || contains(["server", "client"], coalesce(s.private_tls, "client")))])
    error_message = "Use private_tls server or client, and keep desired_count 0 while the service is disabled."
  }
}
variable "origin_hostname" {
  type        = string
  default     = null
  description = "External DNS hostname covered by the ALB origin certificate."
  validation {
    condition     = var.origin_hostname == null ? true : (length(var.origin_hostname) <= 253 && can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.origin_hostname)))
    error_message = "Provide a valid approved lowercase DNS hostname without scheme/path/trailing dot."
  }
}
variable "frontend_domain" {
  type = object({
    hostname        = string
    certificate_arn = string
  })
  default     = null
  description = "Optional CloudFront hostname and an issued ACM certificate in us-east-1 that covers it; the certificate lives outside Terraform."
  validation {
    condition = var.frontend_domain == null ? true : (
      can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.frontend_domain.hostname)) &&
      var.frontend_domain.hostname != var.origin_hostname &&
      can(regex("^arn:aws:acm:us-east-1:[0-9]{12}:certificate/[0-9a-f-]+$", var.frontend_domain.certificate_arn))
    )
    error_message = "Provide a lowercase frontend hostname distinct from the ALB origin and an ACM certificate ARN from us-east-1 (CloudFront accepts no other Region)."
  }
}
variable "runtime_secret_arns" {
  type        = map(string)
  default     = {}
  description = "SSM ARN of the shared ML_SERVICE_TOKEN, never secret values. DB_USER and DB_PASS come from the RDS-managed Secrets Manager secret."
  validation {
    condition     = alltrue([for key, arn in var.runtime_secret_arns : contains(["ML_SERVICE_TOKEN"], key) && startswith(arn, "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/") && can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/[A-Za-z0-9_./-]+$", arn))])
    error_message = "Only the ML_SERVICE_TOKEN SSM parameter ARN in the selected account/region are accepted."
  }
}
