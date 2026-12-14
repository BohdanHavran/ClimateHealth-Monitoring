variable "name" {
  description = "Name prefix for every network resource."
  type        = string
}

variable "vpc_cidr" {
  description = "IPv4 /16 CIDR of the VPC; public and private /24 subnets are carved from it."
  type        = string
}
