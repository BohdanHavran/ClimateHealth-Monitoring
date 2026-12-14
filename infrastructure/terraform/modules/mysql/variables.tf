variable "name" {
  description = "Identifier of the database instance and prefix of its final snapshot."
  type        = string
}

variable "subnet_ids" {
  description = "Private subnets of the DB subnet group."
  type        = list(string)
}

variable "security_group" {
  description = "Security group attached to the database."
  type        = string
}

variable "availability_zone" {
  description = "Availability zone of the single-AZ instance."
  type        = string
}
