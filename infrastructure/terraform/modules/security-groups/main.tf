# Security groups of the services and every rule between them, from one list of rules.
locals {
  ids   = merge(var.existing, { for k, sg in aws_security_group.this : k => sg.id })
  names = setunion(keys(var.existing), var.create)

  # Egress to another group implies the same traffic as ingress on that group.
  mirrored = [for r in var.rules : merge(r, { group = r.security_group, security_group = r.group, direction = "ingress" })
  if r.direction == "egress" && r.security_group != null]

  usable = [for r in concat(var.rules, local.mirrored) : r
  if contains(local.names, r.group) && (r.security_group == null || contains(local.names, coalesce(r.security_group, "-")))]

  # Identical rules (a bridge service and the hosts share one group) collapse into one.
  grouped = { for r in local.usable : join("|", [
    r.group, r.direction, r.protocol, r.protocol == "-1" ? "all" : "${r.port}-${coalesce(r.to_port, r.port)}",
    coalesce(r.cidr, r.prefix_list, r.security_group),
  ]) => r... }
  rules = { for key, same in local.grouped : key => same[0] }
}

resource "aws_security_group" "this" {
  for_each    = var.create
  name_prefix = "${var.name}-${each.key}-"
  vpc_id      = var.vpc_id
  lifecycle { create_before_destroy = true }
}

data "aws_ec2_managed_prefix_list" "this" {
  for_each = toset([for r in values(local.rules) : r.prefix_list if r.prefix_list != null])
  name     = each.key
}

resource "aws_vpc_security_group_ingress_rule" "this" {
  for_each                     = { for k, r in local.rules : k => r if r.direction == "ingress" }
  security_group_id            = local.ids[each.value.group]
  description                  = each.value.description
  ip_protocol                  = each.value.protocol
  from_port                    = each.value.protocol == "-1" ? null : each.value.port
  to_port                      = each.value.protocol == "-1" ? null : coalesce(each.value.to_port, each.value.port)
  cidr_ipv4                    = each.value.cidr
  prefix_list_id               = each.value.prefix_list == null ? null : data.aws_ec2_managed_prefix_list.this[each.value.prefix_list].id
  referenced_security_group_id = each.value.security_group == null ? null : local.ids[each.value.security_group]
}

resource "aws_vpc_security_group_egress_rule" "this" {
  for_each                     = { for k, r in local.rules : k => r if r.direction == "egress" }
  security_group_id            = local.ids[each.value.group]
  description                  = each.value.description
  ip_protocol                  = each.value.protocol
  from_port                    = each.value.protocol == "-1" ? null : each.value.port
  to_port                      = each.value.protocol == "-1" ? null : coalesce(each.value.to_port, each.value.port)
  cidr_ipv4                    = each.value.cidr
  prefix_list_id               = each.value.prefix_list == null ? null : data.aws_ec2_managed_prefix_list.this[each.value.prefix_list].id
  referenced_security_group_id = each.value.security_group == null ? null : local.ids[each.value.security_group]
}
