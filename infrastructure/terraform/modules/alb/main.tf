# Adapted from owner modules/alb/main.tf; see VARIANT_B_REUSE.md.
# Only the balancer and its HTTPS listener: each API service adds its own target group and rule.
resource "aws_lb" "this" {
  name_prefix                = "ch-"
  load_balancer_type         = "application"
  security_groups            = [var.security_group]
  subnets                    = var.subnet_ids
  internal                   = false
  desync_mitigation_mode     = "strictest"
  drop_invalid_header_fields = true
  idle_timeout               = var.idle_timeout
  enable_deletion_protection = var.deletion_protection
}
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  protocol          = "HTTPS"
  port              = 443
  ssl_policy        = var.ssl_policy
  certificate_arn   = var.certificate_arn

  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "No route for this host"
      status_code  = "403"
    }
  }
}
