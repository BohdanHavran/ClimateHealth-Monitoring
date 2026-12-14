"""Offline source contracts; these tests do not execute Terraform or contact AWS."""
import json
from pathlib import Path
import re
import secrets
import unittest

from scripts.audit_terraform import blocks, build

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'infrastructure/terraform'


def squash(text):
    """Collapse runs of blanks for field extraction (`terraform fmt` aligns '=')."""
    return re.sub(r'[ \t]+', ' ', text)


def unspaced(text):
    """Drop all whitespace so contracts survive any `terraform fmt` layout."""
    return re.sub(r'\s+', '', text)


class TerraformVariantBTests(unittest.TestCase):
    def assertIn(self, member, container, msg=None):
        if isinstance(member, str) and isinstance(container, str):
            member, container = unspaced(member), unspaced(container)
        super().assertIn(member, container, msg)

    def assertNotIn(self, member, container, msg=None):
        if isinstance(member, str) and isinstance(container, str):
            member, container = unspaced(member), unspaced(container)
        super().assertNotIn(member, container, msg)

    @classmethod
    def setUpClass(cls):
        cls.graph = build(BASE)
        cls.variables = {b['labels'][0]: b for b in cls.graph['blocks'] if b['kind']=='variable' and b['scope']=='root'}

    def test_hostname_regex_is_correctly_hcl_escaped(self):
        body=self.variables['origin_hostname']['body']
        match=re.search(r'regex\(("(?:\\.|[^"\\])*"),\s*var\.origin_hostname',body)
        pattern=json.loads(match[1])
        self.assertTrue(bool(re.fullmatch(pattern, 'api.example.invalid')))
        self.assertFalse(bool(re.fullmatch(pattern, 'api\\example.invalid')))

    def test_environment_and_region_are_constrained(self):
        self.assertIn('contains(["dev", "production"], var.environment)', self.variables['environment']['body'])
        self.assertIn('var.aws_region == "eu-north-1"', self.variables['aws_region']['body'])
        self.assertNotIn('name_suffix', self.variables)

    def test_one_small_root_without_speculative_ai_or_creation_flags(self):
        self.assertEqual(len(self.variables), 8)
        self.assertEqual({name for name,b in self.variables.items() if 'default' not in b['attrs']}, {'environment','aws_region'})
        self.assertFalse(any(n.endswith('_provisioned') or n.endswith('_reviewed') for n in self.variables))
        self.assertFalse({'owner','aws_account_id','ai','database_mode','mysql_ami_id'} & self.variables.keys())
        all_tf='\n'.join(p.read_text(encoding='utf8') for p in BASE.rglob('*.tf'))
        self.assertNotIn('moved {', all_tf)
        self.assertNotIn('aws_ec2_instance_state', all_tf)
        self.assertNotIn('resource "aws_instance"', all_tf)
        self.assertNotIn('terraform_remote_state', all_tf)
        self.assertNotIn('review_gate', all_tf)

    def test_data_and_logs_are_not_destroyed_by_application_gate(self):
        root=blocks(BASE/'main.tf',BASE)
        for name in ['networking','ecr','frontend','database','cluster']:
            call=next(b for b in root if b['kind']=='module' and b['labels']==[name])
            self.assertNotIn('count',call['attrs'])
        log=next(b for b in blocks(BASE/'modules/ecs-cluster/main.tf',BASE) if b['kind']=='resource' and b['labels']==['aws_cloudwatch_log_group','this'])
        self.assertNotIn('count', log['attrs'])
        self.assertIn('prevent_destroy = true',log['body'])
        db=(BASE/'modules/mysql/main.tf').read_text()
        for setting in ['prevent_destroy = true','deletion_protection = true','skip_final_snapshot = false','backup_retention_period = 1','value = "1"']:
            self.assertIn(setting,db)

    def test_bootstrap_and_hcp_task_ownership_contract(self):
        self.assertIn('spot = optional(object({ min = optional(number, 0), max = optional(number, 1) }), {})',squash(self.variables['cluster']['body']))
        self.assertIn('contains([1, 2], g.max)',self.variables['cluster']['body'])
        self.assertEqual(self.variables['cluster']['attrs']['default'],'{}')
        self.assertEqual(self.variables['services']['attrs']['default'],'{}')
        cluster=(BASE/'modules/ecs-cluster/main.tf').read_text()
        for setting in ['instance_type = var.instance_type','ECS_RESERVED_MEMORY=${var.reserved_memory_mib}','ignore_changes = [desired_capacity]','managed_draining = "ENABLED"']:
            self.assertIn(setting,cluster)
        self.assertIn('default = "t3.small"',(BASE/'modules/ecs-cluster/variables.tf').read_text())
        service=(BASE/'modules/ecs-service/main.tf').read_text()
        self.assertIn('wait_for_steady_state = var.wait_for_steady_state',service)
        self.assertIn('task_definition = aws_ecs_task_definition.this.arn',service)
        self.assertNotIn('ignore_changes = [task_definition]',service)
        self.assertNotIn('task_role_arn',service)

    def test_services_are_created_by_one_module_call(self):
        root=squash((BASE/'main.tf').read_text(encoding='utf8'))
        self.assertEqual(root.count('source = "./modules/ecs-service"'),1)
        self.assertIn('module "service" { for_each = local.active',root)
        self.assertNotIn('deploy_application',root)

    def services(self):
        """Source text of each service block in env/dev.tfvars, keyed by service name."""
        text=squash((BASE/'env/dev.tfvars').read_text(encoding='utf8'))
        body=text.split('services = {')[1]
        start=body.index('ml = {')
        return {'backend':body[:start],'ml':body[start:]}

    def test_ml_is_a_private_awsvpc_service_with_its_own_security_group(self):
        ml=self.services()['ml']
        for setting in ['type = "internal"','memory = 512','cpu = 256','"-m", "ml_service.serve", "--check"',
                        'private_tls = "server"','secrets = ["ML_SERVICE_TOKEN"]']:
            self.assertIn(setting,ml)
        self.assertNotIn('alb_target_group',ml)
        root=squash((BASE/'main.tf').read_text(encoding='utf8'))
        self.assertIn('network_mode = { for key, s in local.active : key => local.fargate[key] || s.type == "internal" ? "awsvpc" : "bridge" }',root)
        self.assertIn('security_group_ids = local.network_mode[key] == "awsvpc" ? [module.security.ids[key]] : []',root)
        self.assertIn('discovery = s.type != "internal" ? null : { namespace_id = try(module.discovery[0].namespace_id, ""), name = key }',root)
        self.assertIn('{ port = 8001, security_group = "ml", description = "ML service over TLS" }',self.services()['backend'])
        self.assertIn('egress = []',ml)

    def test_backend_reaches_ml_over_tls_by_private_dns_name(self):
        backend=self.services()['backend']
        for setting in ['type = "external"','force_new_deployment = false','host_port = 8080','container_port = 8000','memory = 1024',
                        'ML_SERVICE_URL = "https://{ml_host}:8001"','ML_SERVICE_ALLOWED_HOST = "{ml_host}"',
                        'private_tls = "client"','dns_name = "api"','health_check_path = "/health/ready"']:
            self.assertIn(setting,backend)
        root=squash((BASE/'main.tf').read_text(encoding='utf8'))
        self.assertIn('ml_host = "ml.${local.discovery_domain}"',root)
        self.assertIn('ML_TLS_CA_PEM = try(module.ml_tls[0].ca_cert_pem, "")',root)

    def test_one_token_parameter_and_no_database_secrets_in_ml(self):
        found=self.services()
        self.assertIn('secrets = ["ML_SERVICE_TOKEN"]',found['ml'])
        self.assertNotIn('DB_',found['ml'])
        self.assertIn('secrets = ["DB_USER", "DB_PASS", "ML_SERVICE_TOKEN"]',found['backend'])
        self.assertIn('DB_PASS = "${module.database.master_secret_arn}:password::"',squash((BASE/'main.tf').read_text(encoding='utf8')))
        root=squash((BASE/'main.tf').read_text(encoding='utf8'))
        # Terraform owns the token, and keeps its value out of plan and state.
        self.assertIn('ML_SERVICE_TOKEN = aws_ssm_parameter.ml_token[0].arn',root)
        self.assertIn('ephemeral "aws_secretsmanager_random_password" "ml_token"',root)
        self.assertIn('value_wo = ephemeral.aws_secretsmanager_random_password.ml_token[0].random_password',root)
        self.assertNotIn('runtime_secret_arns',root+(BASE/'variable.tf').read_text(encoding='utf8'))

    def test_task_memory_fits_beside_the_reserved_host_memory(self):
        total=sum(int(re.search(r'\bmemory = (\d+)',text)[1]) for text in self.services().values())
        reserved=int(re.search(r'default\s*=\s*(\d+)',(BASE/'modules/ecs-cluster/variables.tf').read_text().split('reserved_memory_mib')[1])[1])
        self.assertEqual(total,1536)
        # 2048 MiB nominal; the instance reports less, so this is a floor check, not proof of placement.
        self.assertLessEqual(total+reserved,1792)

    def test_images_are_immutable_repositories_readable_by_execution_role(self):
        root=re.sub(r' +',' ',(BASE/'main.tf').read_text(encoding='utf8'))  # terraform fmt aligns '='
        self.assertIn('ecr_names = ["${local.name}-backend", "${local.name}-ml"]',root)
        self.assertIn('repository_arn = module.ecr.arns["${local.name}-${coalesce(s.repository, key)}"]',root)
        self.assertIn('Resource = var.repository_arns',(BASE/'modules/ecs-service/main.tf').read_text())
        body=self.variables['services']['body']
        self.assertIn('s.image == null ? !s.enabled',body)
        self.assertIn('"^(@sha256:[a-f0-9]{64}|:[a-f0-9]{40})$"',body)
        self.assertIn('amazonaws.com/${local.name}-${coalesce(s.repository, key)}")',body)
        self.assertIn('image_tag_mutability = "IMMUTABLE"',(BASE/'modules/ecr/main.tf').read_text(encoding='utf8'))

    def test_strict_origin_and_private_network_contracts(self):
        alb=(BASE/'modules/alb/main.tf').read_text()
        service=(BASE/'modules/ecs-service/main.tf').read_text()
        network=(BASE/'modules/networking/main.tf').read_text()
        self.assertIn('status_code  = "403"',alb)
        self.assertNotIn('aws_lb_target_group',alb)
        for setting in ['matcher             = var.load_balancer.matcher','target_type          = local.awsvpc ? "ip" : "instance"',
                        'host_header { values = [var.load_balancer.host] }']:
            self.assertIn(setting,service)
        tfvars=squash((BASE/'env/dev.tfvars').read_text(encoding='utf8'))
        alb_block=tfvars.split('alb = {')[1].split('services = {')[0]
        self.assertIn('{ port = 443, prefix_list = "com.amazonaws.global.cloudfront.origin-facing", description = "CloudFront only" }',alb_block)
        self.assertIn('egress = []',alb_block)
        self.assertIn('{ port = 3306, security_group = "database", description = "MySQL" }',self.services()['backend'])
        rules=(BASE/'modules/security-groups/main.tf').read_text()
        self.assertIn('if r.direction == "egress" && r.security_group != null]',rules)
        self.assertNotIn('ingress_rule',network)
        self.assertNotIn('22',tfvars.replace('2026-12-13',''))
        self.assertNotIn('aws_nat_gateway',network)
        self.assertIn('cidrsubnet(var.vpc_cidr, 8, 10 + count.index)',network)

    def test_release_draft_cannot_compete_with_hcp(self):
        draft=(ROOT/'infrastructure/ci/application-release.yml.example').read_text()
        self.assertIn('if: ${{ false }}',draft)
        self.assertNotIn('aws ecs update-service',draft)
        self.assertNotIn('aws ecs register-task-definition',draft)
        self.assertNotIn('terraform apply',draft)
        self.assertIn('RELEASE_IMAGE',draft)
