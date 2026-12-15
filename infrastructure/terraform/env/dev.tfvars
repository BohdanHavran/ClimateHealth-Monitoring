# Values of the dev environment. Secrets never go here.
environment     = "dev"
aws_region      = "eu-north-1"
origin_hostname = "api.climatehealth.dynv6.net"
# Certificate created by the CloudFront console in us-east-1 (*.climatehealth.dynv6.net); ACM renews it while the validation CNAME stays in dynv6.
frontend_domain = {
  hostname        = "www.climatehealth.dynv6.net"
  certificate_arn = "arn:aws:acm:us-east-1:271825827351:certificate/bae078d9-1e6a-4ad2-b05e-ff44f057d23d"
}

# ECS cluster: where tasks run, the EC2 hosts and their security group.
cluster = {
  container_insights = false # paid metrics
  log_retention_days = 7

  # Capacity of services without their own `capacity`. Keys: FARGATE, FARGATE_SPOT, EC2 (on-demand hosts), EC2_SPOT (Spot hosts).
  # weight is the share of tasks, base the tasks placed on that provider first (one provider only).
  # AWS does not mix Fargate and EC2 in one strategy: e.g. { FARGATE = { base = 1 }, FARGATE_SPOT = { weight = 3 } }.
  default_capacity = {
    EC2_SPOT = { weight = 1, base = 0 }
  }

  # EC2 hosts, created only for EC2/EC2_SPOT capacity that an enabled service uses.
  ec2 = {
    # ECS-optimized Amazon Linux 2023 x86_64, from /aws/service/ecs/optimized-ami/amazon-linux-2023/recommended/image_id (read 2026-12-13).
    ami_id              = "ami-0c455ceb92c7546f7"
    instance_type       = "t3.small"
    reserved_memory_mib = 256                  # kept for the OS; tasks share the rest
    root_volume_size_gb = 30                   # the ECS-optimized AL2023 AMI snapshot is 30 GB; smaller is rejected
    on_demand           = { min = 0, max = 1 } # ASG behind EC2; max 2 only for a reviewed rolling deployment
    spot                = { min = 0, max = 1 } # ASG behind EC2_SPOT
  }

  # Hosts group, shared by bridge-mode services. Hosts pull images and talk to ECS and SSM over HTTPS.
  security_group = {
    ingress = []
    egress = [
      { port = 443, cidr = "0.0.0.0/0", description = "ECR, ECS, SSM, CloudWatch" },
    ]
  }
}

# Load balancer; created only while an external service is enabled. Routes come from services[*].alb_target_group,
# and the ALB-to-service rule is added for every external service.
alb = {
  ssl_policy          = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  idle_timeout        = 60
  deletion_protection = false

  security_group = {
    ingress = [
      { port = 443, prefix_list = "com.amazonaws.global.cloudfront.origin-facing", description = "CloudFront only" },
    ]
    egress = []
  }
}

# Every ECS service of the environment; the key is the service name. Add a block to add a service.
# type = "external": behind the ALB; alb_target_group.dns_name is the host the listener rule matches.
# type = "internal": no ALB; reached inside the VPC as <key>.<env namespace>.
# capacity: where tasks run (cluster.default_capacity when omitted). On EC2 an external service uses the host network
# (bridge, needs host_port); on Fargate every service gets its own interface and a public IP (no NAT in this VPC).
# security_group: rules of the service's group. A security_group peer (alb, hosts, database, a service key) is written
# once, as egress of the caller; the callee gets the ingress. Rules to a disabled service are skipped.
# image: <account>.dkr.ecr.<region>.amazonaws.com/climatehealth-dev-<key>@sha256:<digest> or :<commit SHA> (the repositories are IMMUTABLE).
services = {
  backend = {
    type    = "external"
    enabled = true
    # tag 2d4c0f88b4311ec4c83e592bf1077bbd2aa6a6dd
    image = "271825827351.dkr.ecr.eu-north-1.amazonaws.com/climatehealth-dev-backend:f199f99134fbce89c3e28488341bf46fc15c030a"

    cpu           = 256
    memory        = 1024
    desired_count = 1

    container_port = 8000
    host_port      = 8080
    app_protocol   = "http"
    command        = ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--worker-class", "gthread", "--threads", "4", "--keep-alive", "65", "--timeout", "30", "--graceful-timeout", "25", "--access-logfile", "-", "climat:app"]
    stop_timeout   = 60
    tmp_size_mib   = 128

    environment = {
      DB_HOST                 = "{db_host}"
      DB_NAME                 = "climate_db"
      DATABASE_WRITES_ENABLED = "false"
      CLIMATE_ENV             = "aws"
      DB_TLS_MODE             = "verify_identity"
      DB_TLS_CA_FILE          = "/app/infrastructure/certificates/rds-{region}-bundle.crt"
      ML_SERVICE_URL          = "https://{ml_host}:8001"
      ML_SERVICE_ALLOWED_HOST = "{ml_host}"
    }
    secrets     = ["DB_USER", "DB_PASS", "ML_SERVICE_TOKEN"]
    private_tls = "client"

    health_check = {
      command      = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live',timeout=3)"]
      start_period = 60
    }
    health_check_grace_period = 90
    min_healthy_percent       = 0
    max_percent               = 100
    force_new_deployment      = false # true restarts the tasks on every apply

    # capacity = { FARGATE = { base = 1 }, FARGATE_SPOT = { weight = 1 } } # run on Fargate instead of cluster.default_capacity
    security_group = {
      egress = [
        { port = 443, cidr = "0.0.0.0/0", description = "Weather APIs" },
        { port = 3306, security_group = "database", description = "MySQL" },
        { port = 8001, security_group = "ml", description = "ML service over TLS" },
      ]
    }

    alb_target_group = {
      dns_name            = "api" # rule matches Host api.<domain>; CloudFront sends origin_hostname as Host
      priority            = 10
      health_check_path   = "/health/ready"
      matcher             = "200"
      interval            = 30
      timeout             = 5
      healthy_threshold   = 2
      unhealthy_threshold = 2
    }

    autoscaling = null
  }

  ml = {
    type    = "internal"
    enabled = true
    image   = "271825827351.dkr.ecr.eu-north-1.amazonaws.com/climatehealth-dev-ml:f199f99134fbce89c3e28488341bf46fc15c030a"

    cpu           = 256
    memory        = 512
    desired_count = 1

    container_port = 8001
    secrets        = ["ML_SERVICE_TOKEN"]
    private_tls    = "server"

    health_check = {
      command = ["CMD", "python", "-m", "ml_service.serve", "--check"]
    }

    # Reached only by the backend (its egress rule adds the ingress here). On Fargate add egress 443 for ECR and SSM.
    security_group = {
      egress = []
    }

    autoscaling = null
  }
}
