variable "environment" {
  type = string
  description = "Separate HCP workspace environment."
  validation {
    condition = contains(["dev", "production"], var.environment)
    error_message = "Use dev or production."
  }
}
variable "aws_region" {
  type = string
  nullable = false
  description = "Explicitly approve the costed region and regional RDS CA."
  validation {
    condition = var.aws_region == "eu-north-1"
    error_message = "Use eu-north-1 (Stockholm)."
  }
}
variable "vpc_cidr" {
  type = string
  default = "10.42.0.0/16"
  description = "A /16 IPv4 VPC with three public and two private /24 subnets."
  validation {
    condition = can(cidrnetmask(var.vpc_cidr)) && try(tonumber(split("/", var.vpc_cidr)[1]) == 16, false)
    error_message = "Provide a reviewed IPv4 /16 CIDR."
  }
}
variable "deploy_application" {
  type = bool
  default = false
  nullable = false
  description = "Create API compute and the ALB. DNS is external."
}
variable "backend_desired_count" {
  type = number
  default = 0
  description = "Bootstrap at zero; request one task and enable the CDN API origin once ECS and external DNS are ready."
  validation {
    condition = contains([0, 1], var.backend_desired_count) && (var.deploy_application || var.backend_desired_count == 0)
    error_message = "Use 0 or 1; keep zero while deploy_application is false."
  }
}
variable "backend_max_instances" {
  type = number
  default = 1
  description = "Upper ASG capacity; two is an explicitly approved temporary rolling budget."
  validation {
    condition = contains([1, 2], var.backend_max_instances)
    error_message = "Allow one host normally or two for a reviewed rolling deployment."
  }
}
variable "backend_image" {
  type = string
  default = null
  description = "Reviewed digest in this environment's backend ECR repository; CI supplies the digest."
  validation {
    condition = var.backend_image == null ? !var.deploy_application : (can(regex("@sha256:[a-f0-9]{64}$", var.backend_image)) && startswith(var.backend_image, "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.aws_region}.amazonaws.com/${local.name}-backend@sha256:"))
    error_message = "Use an immutable digest from the selected account/region/environment backend ECR repository."
  }
}
variable "ml_image" {
  type = string
  default = null
  description = "Reviewed digest in this environment's ML ECR repository; CI supplies the digest."
  validation {
    condition = var.ml_image == null ? !var.deploy_application : (can(regex("@sha256:[a-f0-9]{64}$", var.ml_image)) && startswith(var.ml_image, "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.aws_region}.amazonaws.com/${local.name}-ml@sha256:"))
    error_message = "Use an immutable digest from the selected account/region/environment ML ECR repository."
  }
}
variable "ecs_ami_id" {
  type = string
  default = null
  description = "Approved AL2023 ECS-optimized x86_64 AMI; replacement/refresh needs review."
  validation {
    condition = var.ecs_ami_id == null ? !var.deploy_application : can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.ecs_ami_id))
    error_message = "An approved ECS AMI is required for the application. Syntax does not verify its contents."
  }
}
variable "origin_hostname" {
  type = string
  default = null
  description = "External DNS hostname covered by the ALB origin certificate."
  validation {
    condition = var.origin_hostname == null ? !var.deploy_application : (length(var.origin_hostname) <= 253 && can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.origin_hostname)))
    error_message = "Provide a valid approved lowercase DNS hostname without scheme/path/trailing dot."
  }
}
variable "frontend_domain" {
  type = object({
    hostname           = string
    iam_certificate_id = string
  })
  default = null
  description = "Optional CloudFront viewer hostname and an existing IAM server certificate ID."
  validation {
    condition = var.frontend_domain == null ? true : (
      try(length(var.frontend_domain.hostname) <= 253, false) &&
      can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,63}$", var.frontend_domain.hostname)) &&
      var.frontend_domain.hostname != var.origin_hostname &&
      can(regex("^[A-Z0-9]+$", var.frontend_domain.iam_certificate_id))
    )
    error_message = "Provide a lowercase frontend hostname distinct from the ALB origin and an IAM certificate ID."
  }
}
variable "origin_certificate_arn" {
  type = string
  default = null
  description = "Issued ALB ACM certificate ARN with correct DNS SAN/account/region."
  validation {
    condition = var.origin_certificate_arn == null ? !var.deploy_application : (
      can(regex("^arn:aws:acm:${var.aws_region}:[0-9]{12}:certificate/[0-9a-f-]+$", var.origin_certificate_arn)) &&
      try(split(":", var.origin_certificate_arn)[4] == data.aws_caller_identity.current.account_id, false)
    )
    error_message = "Provide an ACM certificate ARN in the selected account and region; issuance/SAN need review."
  }
}
variable "origin_verification_header" {
  type = string
  default = null
  sensitive = true
  description = "Generate a fresh random URL-safe origin value; never print or commit it."
  validation {
    condition = var.origin_verification_header == null ? !var.deploy_application : can(regex("^[A-Za-z0-9_-]{32,128}$", var.origin_verification_header))
    error_message = "Use 32-128 random URL-safe letters/digits/underscore/hyphen, without wildcards or whitespace."
  }
}
variable "runtime_secret_arns" {
  type = map(string)
  default = {}
  description = "SSM ARN references for the RDS reader DB_USER, DB_PASS and the shared ML_SERVICE_TOKEN, never secret values."
  validation {
    condition = (!var.deploy_application || alltrue([for key in ["DB_USER", "DB_PASS", "ML_SERVICE_TOKEN"] : contains(keys(var.runtime_secret_arns), key)])) && alltrue([for key, arn in var.runtime_secret_arns : contains(["DB_USER", "DB_PASS", "ML_SERVICE_TOKEN"], key) && startswith(arn, "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/") && can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/[A-Za-z0-9_./-]+$", arn))])
    error_message = "Only DB_USER/DB_PASS/ML_SERVICE_TOKEN SSM parameter ARNs in the selected account/region are accepted."
  }
}
variable "permissions_boundary_arn" {
  type = string
  default = null
  description = "Existing reviewed IAM boundary for application roles; does not change HCP authentication."
  validation {
    condition = var.permissions_boundary_arn == null ? !var.deploy_application : (startswith(var.permissions_boundary_arn, "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/") && try(length(split("policy/", var.permissions_boundary_arn)[1]) > 0, false))
    error_message = "Application IAM roles require an existing reviewed boundary in the selected account."
  }
}
