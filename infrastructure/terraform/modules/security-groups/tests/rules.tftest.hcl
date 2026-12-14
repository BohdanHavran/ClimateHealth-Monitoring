# Offline check of the rule logic: duplicates collapse, egress to a group adds its ingress, missing peers are skipped.
mock_provider "aws" {}

run "rules" {
  command = plan

  variables {
    name     = "t"
    vpc_id   = "vpc-1"
    existing = { alb = "sg-a", hosts = "sg-h", database = "sg-d" }
    create   = ["ml"]
    rules = [
      { group = "hosts", direction = "egress", port = 443, cidr = "0.0.0.0/0" },
      { group = "hosts", direction = "egress", port = 443, cidr = "0.0.0.0/0", description = "same rule from a bridge service" },
      { group = "hosts", direction = "egress", port = 3306, security_group = "database" },
      { group = "hosts", direction = "egress", port = 8001, security_group = "ml" },
      { group = "hosts", direction = "egress", port = 9, security_group = "missing-x" },
    ]
  }

  assert {
    condition     = length(aws_vpc_security_group_egress_rule.this) == 3
    error_message = "Expected 443, 3306 and 8001 egress once each, without the missing peer."
  }
  assert {
    condition     = toset(keys(aws_vpc_security_group_ingress_rule.this)) == toset(["database|ingress|tcp|3306-3306|hosts", "ml|ingress|tcp|8001-8001|hosts"])
    error_message = "Egress to database and ml must add their ingress from hosts."
  }
}
