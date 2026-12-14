variable "api_enabled" {
  description = "Publish the /api/* CloudFront route to the ALB origin. Enable only once the origin exists."
  type        = bool
}

variable "name" {
  description = "Name prefix for buckets, CloudFront objects and functions."
  type        = string
}

variable "origin_hostname" {
  description = "Hostname of the ALB origin used by the /api/* route."
  type        = string
}

variable "viewer_domain" {
  description = "Optional CloudFront viewer hostname with its us-east-1 ACM certificate ARN; null keeps the default CloudFront certificate."
  type = object({
    hostname        = string
    certificate_arn = string
  })
}

