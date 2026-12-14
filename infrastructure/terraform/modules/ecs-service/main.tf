# One ECS service with one container, its task definition and its execution role. The cluster is
# passed in, so a service is updated without touching the cluster or any other service.
locals {
  cluster_name = element(split("/", var.cluster_arn), 1)
  awsvpc       = var.network_mode == "awsvpc"

  # A secret is an SSM parameter ARN or a Secrets Manager ARN, optionally followed by :<json key>::.
  ssm_secrets     = [for arn in values(var.secrets) : arn if startswith(arn, "arn:aws:ssm:")]
  manager_secrets = distinct([for arn in values(var.secrets) : join(":", slice(split(":", arn), 0, 7)) if startswith(arn, "arn:aws:secretsmanager:")])

  port_mapping = merge(
    { containerPort = var.container_port, protocol = var.protocol },
    var.host_port == null || local.awsvpc ? {} : { hostPort = var.host_port },
    var.app_protocol == null ? {} : { appProtocol = var.app_protocol },
  )

  container = merge(
    {
      name                   = var.name
      image                  = var.image
      essential              = true
      cpu                    = var.cpu
      memory                 = var.memory
      stopTimeout            = var.stop_timeout
      readonlyRootFilesystem = var.readonly_root_filesystem
      portMappings           = [local.port_mapping]
      environment            = [for key, value in var.environment : { name = key, value = value }]
      secrets                = [for key, arn in var.secrets : { name = key, valueFrom = arn }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = var.log_group_name
          "awslogs-region"        = var.region
          "awslogs-stream-prefix" = var.name
        }
      }
    },
    # Fargate has no tmpfs; /tmp lives on the task's ephemeral storage there.
    var.fargate ? { mountPoints = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }] } : {},
    var.fargate ? {} : { linuxParameters = { tmpfs = [{ containerPath = "/tmp", size = var.tmp_size_mib, mountOptions = ["rw", "nosuid"] }] } },
    var.command == null ? {} : { command = var.command },
    var.health_check == null ? {} : {
      healthCheck = {
        command     = var.health_check.command
        interval    = var.health_check.interval
        timeout     = var.health_check.timeout
        retries     = var.health_check.retries
        startPeriod = var.health_check.start_period
      }
    },
  )
}

resource "aws_iam_role" "execution" {
  name = "${var.name}-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "execution" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
        { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"], Resource = var.repository_arns },
        { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${var.log_group_arn}:*" },
      ],
      length(local.ssm_secrets) == 0 ? [] : [{ Effect = "Allow", Action = "ssm:GetParameters", Resource = local.ssm_secrets }],
      length(local.manager_secrets) == 0 ? [] : [{ Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = local.manager_secrets }],
    )
  })
}

resource "aws_ecs_task_definition" "this" {
  family                   = var.name
  requires_compatibilities = [var.fargate ? "FARGATE" : "EC2"]
  network_mode             = var.network_mode
  cpu                      = var.fargate ? tostring(var.cpu) : null
  memory                   = var.fargate ? tostring(var.memory) : null
  execution_role_arn       = aws_iam_role.execution.arn
  container_definitions    = jsonencode([local.container])

  dynamic "volume" {
    for_each = var.fargate ? ["tmp"] : []
    content { name = volume.value }
  }

  lifecycle {
    precondition {
      condition     = !var.fargate || local.awsvpc
      error_message = "Fargate needs the awsvpc network mode."
    }
  }
}

# Behind the ALB: one target group per service and a rule matching its host name.
resource "aws_lb_target_group" "this" {
  count                = var.load_balancer == null ? 0 : 1
  name_prefix          = "svc-"
  port                 = local.awsvpc ? var.container_port : var.host_port
  protocol             = "HTTP"
  target_type          = local.awsvpc ? "ip" : "instance"
  vpc_id               = var.load_balancer.vpc_id
  deregistration_delay = var.load_balancer.deregistration_delay

  health_check {
    enabled             = true
    protocol            = "HTTP"
    path                = var.load_balancer.health_check_path
    matcher             = var.load_balancer.matcher
    interval            = var.load_balancer.interval
    timeout             = var.load_balancer.timeout
    healthy_threshold   = var.load_balancer.healthy_threshold
    unhealthy_threshold = var.load_balancer.unhealthy_threshold
  }

  lifecycle { create_before_destroy = true }
}

resource "aws_lb_listener_rule" "this" {
  count        = var.load_balancer == null ? 0 : 1
  listener_arn = var.load_balancer.listener_arn
  priority     = var.load_balancer.priority

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this[0].arn
  }

  condition {
    host_header { values = [var.load_balancer.host] }
  }
}

resource "aws_service_discovery_service" "this" {
  count = var.discovery == null ? 0 : 1
  name  = coalesce(var.discovery.name, var.name)

  dns_config {
    namespace_id   = var.discovery.namespace_id
    routing_policy = "MULTIVALUE"
    dns_records {
      type = "A"
      ttl  = var.discovery.dns_ttl
    }
  }

  # No health_check_custom_config: an empty block is never stored by AWS, so the provider plans a replacement
  # on every run, and the replacement fails while ECS has the ML task registered (terraform-provider-aws #35559).
  # ECS still registers and deregisters tasks as they start and stop.
}

resource "aws_ecs_service" "this" {
  name                               = var.name
  cluster                            = var.cluster_arn
  task_definition                    = aws_ecs_task_definition.this.arn
  desired_count                      = var.desired_count
  deployment_minimum_healthy_percent = var.deployment_minimum_healthy_percent
  deployment_maximum_percent         = var.deployment_maximum_percent
  health_check_grace_period_seconds  = var.health_check_grace_period_seconds
  enable_execute_command             = false
  wait_for_steady_state              = var.wait_for_steady_state

  # A new plantimestamp() on every plan is what makes ECS restart the tasks each apply.
  force_new_deployment = var.force_new_deployment
  triggers             = var.force_new_deployment ? { redeployment = plantimestamp() } : {}

  timeouts {
    create = "20m"
    update = "20m"
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  dynamic "capacity_provider_strategy" {
    for_each = var.capacity_provider_strategy
    content {
      capacity_provider = capacity_provider_strategy.value.capacity_provider
      weight            = capacity_provider_strategy.value.weight
      base              = capacity_provider_strategy.value.base
    }
  }

  dynamic "network_configuration" {
    for_each = local.awsvpc ? [1] : []
    content {
      subnets         = var.subnet_ids
      security_groups = var.security_group_ids
      # Fargate pulls images and secrets through the task's own interface; without NAT it needs a public IP.
      assign_public_ip = var.fargate
    }
  }

  dynamic "load_balancer" {
    for_each = aws_lb_target_group.this
    content {
      target_group_arn = load_balancer.value.arn
      container_name   = var.name
      container_port   = var.container_port
    }
  }

  dynamic "service_registries" {
    for_each = aws_service_discovery_service.this
    content {
      registry_arn = service_registries.value.arn
    }
  }

  # The target group joins the ALB only through the rule; register tasks after it exists.
  depends_on = [aws_lb_listener_rule.this]

  # shortcut: with autoscaling on, Terraform resets desired_count on the next apply; add ignore_changes then.
  lifecycle {
    precondition {
      condition     = !local.awsvpc || (length(var.subnet_ids) > 0 && length(var.security_group_ids) > 0)
      error_message = "awsvpc needs subnet_ids and security_group_ids."
    }
    precondition {
      condition     = var.load_balancer == null || local.awsvpc || var.host_port != null
      error_message = "A bridge service behind the load balancer needs a fixed host_port."
    }
    precondition {
      condition     = var.discovery == null || local.awsvpc
      error_message = "Cloud Map A records need the awsvpc network mode."
    }
  }
}

resource "aws_appautoscaling_target" "this" {
  count              = var.autoscaling == null ? 0 : 1
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${local.cluster_name}/${aws_ecs_service.this.name}"
  min_capacity       = var.autoscaling.min_capacity
  max_capacity       = var.autoscaling.max_capacity
}

resource "aws_appautoscaling_policy" "this" {
  for_each = var.autoscaling == null ? {} : {
    for metric, target in {
      cpu    = { type = "ECSServiceAverageCPUUtilization", value = var.autoscaling.cpu_target }
      memory = { type = "ECSServiceAverageMemoryUtilization", value = var.autoscaling.memory_target }
    } : metric => target if target.value != null
  }
  name               = "${var.name}-${each.key}"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.this[0].service_namespace
  scalable_dimension = aws_appautoscaling_target.this[0].scalable_dimension
  resource_id        = aws_appautoscaling_target.this[0].resource_id

  target_tracking_scaling_policy_configuration {
    target_value       = each.value.value
    scale_out_cooldown = var.autoscaling.scale_out_cooldown
    scale_in_cooldown  = var.autoscaling.scale_in_cooldown
    predefined_metric_specification {
      predefined_metric_type = each.value.type
    }
  }
}
