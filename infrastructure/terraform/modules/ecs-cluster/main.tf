# ECS cluster and its capacity: Fargate, Fargate Spot and up to two EC2 host groups (on-demand, Spot).
# It knows nothing about services; see modules/ecs-service. The cluster and its log group are free and persistent;
# EC2 hosts exist only for the groups in var.host_groups.
locals {
  deploy_hosts = length(var.host_groups) > 0
}
resource "aws_ecs_cluster" "this" {
  name = var.name

  setting {
    name  = "containerInsights"
    value = var.container_insights ? "enabled" : "disabled"
  }
}

# Logs of every service in the cluster; kept when the hosts are switched off.
resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name}"
  retention_in_days = var.log_retention_days
  lifecycle { prevent_destroy = true }
}

resource "aws_iam_role" "host" {
  count = local.deploy_hosts ? 1 : 0
  name  = "${var.name}-host"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "agent" {
  count      = local.deploy_hosts ? 1 : 0
  role       = aws_iam_role.host[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role"
}

resource "aws_iam_role_policy_attachment" "ssm" {
  count      = local.deploy_hosts ? 1 : 0
  role       = aws_iam_role.host[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "host" {
  count      = local.deploy_hosts ? 1 : 0
  role       = aws_iam_role.host[0].name
  depends_on = [aws_iam_role_policy_attachment.agent, aws_iam_role_policy_attachment.ssm]
}

resource "aws_launch_template" "host" {
  count         = local.deploy_hosts ? 1 : 0
  name_prefix   = "${var.name}-"
  image_id      = var.ami_id
  instance_type = var.instance_type

  iam_instance_profile { arn = aws_iam_instance_profile.host[0].arn }
  monitoring { enabled = false }

  user_data = base64encode(<<-EOF
    #!/bin/bash
    mkdir -p /etc/ecs
    printf 'ECS_CLUSTER=${aws_ecs_cluster.this.name}\nECS_RESERVED_MEMORY=${var.reserved_memory_mib}\nECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE=true\n' >> /etc/ecs/ecs.config
  EOF
  )

  metadata_options {
    http_tokens                 = "required"
    http_endpoint               = "enabled"
    http_put_response_hop_limit = 1
  }

  credit_specification { cpu_credits = "standard" }

  network_interfaces {
    device_index                = 0
    delete_on_termination       = true
    associate_public_ip_address = true
    security_groups             = [var.security_group]
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = var.root_volume_size_gb
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  tag_specifications {
    resource_type = "instance"
    tags          = var.tags
  }
  tag_specifications {
    resource_type = "volume"
    tags          = var.tags
  }
}

# One autoscaling group per host group; the capacity provider of each scales it to the pending tasks.
resource "aws_autoscaling_group" "host" {
  for_each                  = var.host_groups
  name                      = "${var.name}-${lower(replace(each.key, "_", "-"))}"
  vpc_zone_identifier       = var.subnet_ids
  desired_capacity          = each.value.min
  min_size                  = each.value.min
  max_size                  = each.value.max
  health_check_grace_period = 60
  health_check_type         = "EC2"
  termination_policies      = ["OldestInstance"]

  availability_zone_distribution {
    capacity_distribution_strategy = "balanced-best-effort"
  }

  mixed_instances_policy {
    instances_distribution {
      on_demand_base_capacity                  = 0
      on_demand_percentage_above_base_capacity = each.value.spot ? 0 : 100
      spot_allocation_strategy                 = "price-capacity-optimized"
    }

    launch_template {
      launch_template_specification {
        launch_template_id = aws_launch_template.host[0].id
        version            = aws_launch_template.host[0].latest_version
      }
    }
  }

  dynamic "tag" {
    for_each = var.tags
    content {
      key                 = tag.key
      value               = tag.value
      propagate_at_launch = true
    }
  }

  tag {
    key                 = "AmazonECSManaged"
    value               = "true"
    propagate_at_launch = true
  }

  # The capacity provider owns the desired capacity after creation.
  lifecycle { ignore_changes = [desired_capacity] }
}

resource "aws_ecs_capacity_provider" "host" {
  for_each = var.host_groups
  name     = aws_autoscaling_group.host[each.key].name

  auto_scaling_group_provider {
    auto_scaling_group_arn         = aws_autoscaling_group.host[each.key].arn
    managed_termination_protection = "DISABLED"
    managed_draining               = "ENABLED"

    managed_scaling {
      status                    = "ENABLED"
      target_capacity           = 100
      minimum_scaling_step_size = 1
      maximum_scaling_step_size = 1
    }
  }
}

# FARGATE and FARGATE_SPOT are AWS-owned providers: attaching them is free, tasks are billed per second.
resource "aws_ecs_cluster_capacity_providers" "this" {
  count              = length(var.host_groups) + length(var.fargate_providers) > 0 ? 1 : 0
  cluster_name       = aws_ecs_cluster.this.name
  capacity_providers = concat(var.fargate_providers, [for cp in aws_ecs_capacity_provider.host : cp.name])
}
