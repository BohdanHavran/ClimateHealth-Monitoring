locals {
  name = "climatehealth-${var.environment}"
  tags = { Project = "ClimateHealth", Environment = var.environment, ManagedBy = "Terraform" }

  # api.example.net -> example.net: one certificate covers the apex and every subdomain.
  origin_labels = var.origin_hostname == null ? [] : split(".", var.origin_hostname)
  base_domain   = length(local.origin_labels) < 3 ? null : join(".", slice(local.origin_labels, 1, length(local.origin_labels)))

  # Private names inside the VPC, never published to public DNS.
  discovery_domain = "${local.name}.internal"
  ml_host          = "ml.${local.discovery_domain}"

  # A service exists when its block in var.services has enabled = true; shared parts follow from them.
  active         = { for key, s in var.services : key => s if s.enabled }
  api_active     = anytrue([for s in values(local.active) : s.type == "external"])
  api_running    = anytrue([for s in values(local.active) : s.type == "external" && s.desired_count > 0])
  tls_server     = anytrue([for s in values(local.active) : s.private_tls == "server"])
  uses_discovery = anytrue([for s in values(local.active) : s.type == "internal"])
  uses_ml_token  = anytrue([for s in values(local.active) : contains(s.secrets, "ML_SERVICE_TOKEN")])

  # Where each service runs. Fargate always uses awsvpc; on EC2 an external service shares the host address
  # (its egress works without NAT) and an internal one gets its own interface.
  capacity     = { for key, s in local.active : key => coalesce(s.capacity, var.cluster.default_capacity) }
  fargate      = { for key, c in local.capacity : key => alltrue([for p in keys(c) : startswith(p, "FARGATE")]) }
  network_mode = { for key, s in local.active : key => local.fargate[key] || s.type == "internal" ? "awsvpc" : "bridge" }
  used         = toset(flatten([for c in values(local.capacity) : keys(c)]))
  host_groups = { for key, g in { EC2 = var.cluster.ec2.on_demand, EC2_SPOT = var.cluster.ec2.spot } :
  key => { spot = key == "EC2_SPOT", min = g.min, max = g.max } if contains(local.used, key) }

  # Security groups: alb, hosts (EC2 hosts and every bridge service), database, and one per awsvpc service.
  sg_of = merge(
    { alb = "alb", hosts = "hosts", database = "database" },
    { for key, mode in local.network_mode : key => mode == "awsvpc" ? key : "hosts" },
  )
  sg_rules = [for r in concat(
    [for r in var.alb.security_group.ingress : merge(r, { group = "alb", direction = "ingress" })],
    [for r in var.alb.security_group.egress : merge(r, { group = "alb", direction = "egress" })],
    [for r in var.cluster.security_group.ingress : merge(r, { group = "hosts", direction = "ingress" })],
    [for r in var.cluster.security_group.egress : merge(r, { group = "hosts", direction = "egress" })],
    flatten([for key, s in local.active : concat(
      [for r in s.security_group.ingress : merge(r, { group = local.sg_of[key], direction = "ingress" })],
      [for r in s.security_group.egress : merge(r, { group = local.sg_of[key], direction = "egress" })],
    )]),
    # The ALB reaches each external service on its target port: the host port in bridge, the container port in awsvpc.
    [for key, s in local.active : {
      group = "alb", direction = "egress", protocol = "tcp", to_port = null, cidr = null, prefix_list = null,
      port  = local.network_mode[key] == "awsvpc" ? s.container_port : s.host_port, security_group = key, description = "ALB to ${key}"
    } if s.type == "external"],
    # A peer that names a disabled service maps to a missing group, and the rule is skipped.
  ) : merge(r, { security_group = r.security_group == null ? null : lookup(local.sg_of, r.security_group, "missing-${r.security_group}") })]

  # var.services is the static description of every service (env/*.tfvars). Here the parts that exist
  # only after apply are added: database host, TLS material, secret and ECR ARNs, target group, DNS.
  # Tokens {db_host}, {region} and {ml_host} may appear in environment values.
  # RDS keeps the master login in Secrets Manager; ECS reads single JSON keys from it as <arn>:<key>::.
  # ML_SERVICE_TOKEN is the SSM parameter below, shared by the ML service and its caller.
  secret_refs = merge(
    {
      DB_USER = "${module.database.master_secret_arn}:username::"
      DB_PASS = "${module.database.master_secret_arn}:password::"
    },
    local.uses_ml_token ? { ML_SERVICE_TOKEN = aws_ssm_parameter.ml_token[0].arn } : {},
  )

  services = { for key, s in local.active : key => {
    name = "${local.name}-${key}"
    environment = merge(
      { for k, v in s.environment : k => replace(replace(replace(v, "{db_host}", module.database.host), "{region}", var.aws_region), "{ml_host}", local.ml_host) },
      s.private_tls == null ? {} : { ML_TLS_CA_PEM = try(module.ml_tls[0].ca_cert_pem, "") },
      s.private_tls == "server" ? { ML_TLS_CERT_PEM = try(module.ml_tls[0].server_cert_pem, "") } : {},
    )
    secrets = merge(
      { for n in s.secrets : n => local.secret_refs[n] },
      s.private_tls == "server" ? { ML_TLS_KEY_PEM = try(module.ml_tls[0].server_key_parameter_arn, "") } : {},
    )
    repository_arn     = module.ecr.arns["${local.name}-${coalesce(s.repository, key)}"]
    subnet_ids         = local.network_mode[key] == "awsvpc" ? module.networking.public_subnet_ids : []
    security_group_ids = local.network_mode[key] == "awsvpc" ? [module.security.ids[key]] : []
    capacity_provider_strategy = [for p, c in local.capacity[key] : {
      capacity_provider = try(module.cluster.capacity_providers[p], p), weight = c.weight, base = c.base
    }]
    # external: target group + listener rule for <dns_name>.<domain>; DNS itself lives outside AWS.
    load_balancer = s.type != "external" ? null : merge(s.alb_target_group, {
      listener_arn = try(module.alb[0].listener_arn, "")
      vpc_id       = module.networking.vpc_id
      host         = "${s.alb_target_group.dns_name}.${local.base_domain}"
    })
    discovery = s.type != "internal" ? null : { namespace_id = try(module.discovery[0].namespace_id, ""), name = key }
  } }
}

# DNS lives outside AWS: add the validation_records output to the zone by hand.
# Issuance blocks only the ALB, so the rest of the stack applies without it.
module "certificate" {
  # Keyed by the domain itself, so the address reads module.certificate["example.net"].
  for_each                  = local.base_domain == null ? toset([]) : toset([local.base_domain])
  source                    = "./modules/acm-certificate"
  domain_name               = each.key
  subject_alternative_names = ["*.${each.key}"]
  wait_for_validation       = local.api_active
}

module "networking" {
  source   = "./modules/networking"
  name     = local.name
  vpc_cidr = var.vpc_cidr
}
module "ecr" {
  source    = "./modules/ecr"
  ecr_names = ["${local.name}-backend", "${local.name}-ml"]
}
module "database" {
  source            = "./modules/mysql"
  name              = local.name
  subnet_ids        = module.networking.private_subnet_ids
  security_group    = module.networking.mysql_sg
  availability_zone = module.networking.availability_zone
}
module "frontend" {
  source = "./modules/frontend"
  name   = local.name
  # Publish the API route after the zero-task bootstrap has supplied the ALB DNS name.
  api_enabled     = local.api_running
  origin_hostname = var.origin_hostname
  viewer_domain   = var.frontend_domain
}
module "alb" {
  count               = local.api_active ? 1 : 0
  source              = "./modules/alb"
  subnet_ids          = module.networking.public_subnet_ids
  security_group      = module.networking.alb_sg
  certificate_arn     = module.certificate[local.base_domain].arn
  ssl_policy          = var.alb.ssl_policy
  idle_timeout        = var.alb.idle_timeout
  deletion_protection = var.alb.deletion_protection
}

# Every security group rule of the environment, from env/*.tfvars. Services get their group IDs from here,
# so their tasks start after the rules exist.
module "security" {
  source   = "./modules/security-groups"
  name     = local.name
  vpc_id   = module.networking.vpc_id
  existing = { alb = module.networking.alb_sg, hosts = module.networking.hosts_sg, database = module.networking.mysql_sg }
  create   = toset([for key, mode in local.network_mode : key if mode == "awsvpc"])
  rules    = local.sg_rules
}

# The ECS cluster and each service are separate modules: a new image changes one service only,
# and a host change touches only the cluster. The cluster and its logs always exist;
# EC2 hosts appear only for EC2/EC2_SPOT capacity that an enabled service uses.
module "cluster" {
  source              = "./modules/ecs-cluster"
  name                = local.name
  host_groups         = local.host_groups
  fargate_providers   = [for p in ["FARGATE", "FARGATE_SPOT"] : p if contains(local.used, p)]
  ami_id              = var.cluster.ec2.ami_id
  instance_type       = var.cluster.ec2.instance_type
  reserved_memory_mib = var.cluster.ec2.reserved_memory_mib
  root_volume_size_gb = var.cluster.ec2.root_volume_size_gb
  container_insights  = var.cluster.container_insights
  log_retention_days  = var.cluster.log_retention_days
  subnet_ids          = module.networking.public_subnet_ids
  security_group      = module.networking.hosts_sg
  tags                = local.tags
}

# Private DNS inside the VPC: the backend reaches the ML service as ml.<namespace>.
module "discovery" {
  count  = local.uses_discovery ? 1 : 0
  source = "./modules/service-discovery"
  name   = local.discovery_domain
  vpc_id = module.networking.vpc_id
}

# Certificate for that name. "localhost" lets the ML container check its own health endpoint.
# The token is generated by AWS and written write-only, so it is in neither the plan nor the state.
ephemeral "aws_secretsmanager_random_password" "ml_token" {
  count               = local.uses_ml_token ? 1 : 0
  password_length     = 48
  exclude_punctuation = true
}

resource "aws_ssm_parameter" "ml_token" {
  count            = local.uses_ml_token ? 1 : 0
  name             = "/${local.name}/ML_SERVICE_TOKEN"
  type             = "SecureString"
  value_wo         = ephemeral.aws_secretsmanager_random_password.ml_token[0].random_password
  value_wo_version = 1 # raise to rotate the token, then redeploy both services
}

module "ml_tls" {
  count     = local.tls_server ? 1 : 0
  source    = "./modules/private-tls"
  name      = local.name
  dns_names = [local.ml_host, "localhost"]
}

# One call creates every service in var.services; the map key is the service name.
module "service" {
  for_each                           = local.active
  source                             = "./modules/ecs-service"
  name                               = local.services[each.key].name
  cluster_arn                        = module.cluster.arn
  capacity_provider_strategy         = local.services[each.key].capacity_provider_strategy
  fargate                            = local.fargate[each.key]
  region                             = var.aws_region
  image                              = each.value.image
  network_mode                       = local.network_mode[each.key]
  subnet_ids                         = local.services[each.key].subnet_ids
  security_group_ids                 = local.services[each.key].security_group_ids
  container_port                     = each.value.container_port
  host_port                          = each.value.host_port
  app_protocol                       = each.value.app_protocol
  cpu                                = each.value.cpu
  memory                             = each.value.memory
  command                            = each.value.command
  stop_timeout                       = each.value.stop_timeout
  tmp_size_mib                       = each.value.tmp_size_mib
  health_check                       = each.value.health_check
  environment                        = local.services[each.key].environment
  secrets                            = local.services[each.key].secrets
  log_group_name                     = module.cluster.log_group_name
  log_group_arn                      = module.cluster.log_group_arn
  repository_arns                    = [local.services[each.key].repository_arn]
  desired_count                      = each.value.desired_count
  deployment_minimum_healthy_percent = each.value.min_healthy_percent
  deployment_maximum_percent         = each.value.max_percent
  health_check_grace_period_seconds  = each.value.health_check_grace_period
  load_balancer                      = local.services[each.key].load_balancer
  discovery                          = local.services[each.key].discovery
  autoscaling                        = each.value.autoscaling
  force_new_deployment               = each.value.force_new_deployment
}
