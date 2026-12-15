"""Offline security regressions; no DB, AWS or medical observations."""
import os
import re
import ssl
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path

import pymysql
import requests
from climate_health.tls import mysql_tls_options, DatabaseTLSConfigurationError
from climate_health.ml_client import MLClient
from test_ml_http import fixture

ROOT = Path(__file__).resolve().parents[1]


class DeploymentReadinessTests(unittest.TestCase):
    def test_local_mysql_explicitly_disables_tls_without_changing_server(self):
        self.assertEqual(mysql_tls_options('localhost', {}), {'ssl_disabled': True})

    def test_aws_and_rds_hostname_enforce_identity(self):
        for host, env in [('db.internal', {'CLIMATE_ENV': 'aws'}), ('db.rds.amazonaws.com', {})]:
            ctx = mysql_tls_options(host, env)['ssl']
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)
            self.assertGreater(ctx.cert_store_stats()['x509_ca'], 0)

    def test_aws_cannot_downgrade_or_use_missing_ca(self):
        for env in [{'DB_TLS_MODE': 'disabled'}, {'DB_TLS_MODE': 'required'}, {'DB_TLS_CA_FILE': 'missing-test-ca.crt'}]:
            with self.assertRaises(DatabaseTLSConfigurationError):
                mysql_tls_options('db.internal', dict(env, CLIMATE_ENV='aws'))

    def test_pymysql_rejects_plaintext_server_before_sending_authentication(self):
        connection = pymysql.Connection(host='db.internal', user='synthetic-user', defer_connect=True,
                                       **mysql_tls_options('db.internal', {'CLIMATE_ENV': 'aws'}))
        connection.server_version = '8.4.0'
        connection.server_capabilities = 0
        with patch.object(connection, 'write_packet') as write:
            with self.assertRaises(pymysql.err.OperationalError) as error:
                connection._request_authentication()
            self.assertEqual(error.exception.args[0], 2026)
            write.assert_not_called()

    def test_mysql_readiness_sanitizes_tls_failure(self):
        import climat
        with patch('climat.get_db', side_effect=DatabaseTLSConfigurationError('synthetic sensitive path')):
            response = climat.app.test_client().get('/health/ready')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('sensitive', response.get_data(as_text=True))

    def test_mysql_wrapped_hostname_failure_is_classified(self):
        import climat
        from climate_health.tls import DatabaseTLSVerificationError
        error = pymysql.err.OperationalError(2003, 'synthetic connection error')
        error.original_exception = ssl.SSLCertVerificationError('synthetic hostname mismatch')
        with climat.app.app_context(), patch('climat.get_db_password', return_value='synthetic-test-only'), patch('climat.pymysql.connect', side_effect=error):
            with self.assertRaises(DatabaseTLSVerificationError):
                climat.get_db()

    def test_ml_https_identity_and_timeouts_are_explicit(self):
        transport = MagicMock(side_effect=requests.Timeout())
        with patch.dict(os.environ, {'CLIMATE_ENV': 'aws', 'ML_CONNECT_TIMEOUT': '2', 'ML_READ_TIMEOUT': '5'}):
            result = MLClient('https://ml.internal:8001', 'synthetic-test-only', transport,
                              allowed_host='ml.internal').predict(fixture())
        self.assertEqual(result['reason'], 'service_timeout')
        self.assertTrue(transport.call_args.kwargs['verify'])
        self.assertFalse(transport.call_args.kwargs['allow_redirects'])
        self.assertEqual(transport.call_args.kwargs['timeout'], (2, 5))

    def test_ml_tls_failure_is_not_prediction(self):
        client = MLClient('https://ml.internal:8001', 'synthetic-test-only',
                          MagicMock(side_effect=requests.exceptions.SSLError()), allowed_host='ml.internal')
        result = client.predict(fixture())
        self.assertEqual(result['reason'], 'service_tls_failed')
        self.assertIsNone(result['value'])

    def test_ml_rejects_unsafe_endpoint_without_network(self):
        for url in ['http://localhost:8001', 'https://wrong.internal', 'https://ml.internal/a',
                    'https://user@ml.internal', 'https://ml.internal\n', 'https://ml.internal:99999']:
            transport = MagicMock()
            with patch.dict(os.environ, {'CLIMATE_ENV': 'aws'}):
                result = MLClient(url, 'synthetic-test-only', transport, allowed_host='ml.internal').predict(fixture())
            self.assertEqual(result['reason'], 'service_configuration_invalid')
            transport.assert_not_called()

    def test_ml_rejects_unbounded_timeouts(self):
        for timeout in ['nan', 'inf', '0', '31', 'bad']:
            transport = MagicMock()
            with patch.dict(os.environ, {'ML_READ_TIMEOUT': timeout}):
                result = MLClient('http://localhost:8001', 'synthetic-test-only', transport).predict(fixture())
            self.assertEqual(result['reason'], 'service_configuration_invalid')
            transport.assert_not_called()

    def test_stateful_protection_is_independent_of_application_count(self):
        base = ROOT / 'infrastructure/terraform/modules'
        for name in ['frontend', 'ecr', 'mysql']:
            self.assertIn('prevent_destroy = true', (base/name/'main.tf').read_text())
        from scripts.audit_terraform import blocks
        root = ROOT/'infrastructure/terraform'
        parsed = blocks(root/'main.tf', root)
        cluster_blocks = blocks(base/'ecs-cluster/main.tf', root)
        log = next(b for b in cluster_blocks if b['kind']=='resource' and b['labels']==['aws_cloudwatch_log_group','this'])
        self.assertNotIn('count', log['attrs'])
        self.assertIn('prevent_destroy = true', log['body'])
        for module in ['database', 'frontend', 'ecr', 'cluster']:
            call = next(b for b in parsed if b['kind']=='module' and b['labels']==[module])
            self.assertNotIn('count', call['attrs'])
        self.assertFalse((base/'ai').exists())
        self.assertTrue(all('moved {' not in p.read_text() for p in root.rglob('*.tf')))

    def allowlist(self, path):
        lines = (ROOT/path).read_text(encoding='utf8').splitlines()
        return [line[1:] for line in lines if line.startswith('!')]

    def test_each_image_has_its_own_narrow_build_context(self):
        backend = self.allowlist('.dockerignore')
        # A re-included directory would re-include everything below it, state files too.
        self.assertFalse([p for p in backend if p.startswith('infrastructure/') and not p.endswith('.crt')])
        self.assertIn('**/__pycache__', (ROOT/'.dockerignore').read_text().splitlines())
        ml = self.allowlist('infrastructure/docker/ml.Dockerfile.dockerignore')
        self.assertTrue(all((ROOT/p).is_file() for p in ml), 'Only existing files, no directories or globs')
        self.assertIn('models/weather_mlp_v3.npz', ml)
        self.assertIn('models/weather_mlp_week_v1.npz', ml)
        self.assertIn('models/ari_mlp_v1.npz', ml)
        self.assertIn('models/ari_mlp_weather_v1.npz', ml)
        copied = [
            source.rstrip('/')
            for line in (ROOT/'infrastructure/docker/ml.Dockerfile').read_text().splitlines()
            if line.startswith('COPY ') for source in line.split()[1:-1]
        ]
        for source in copied:
            self.assertTrue(any(p == source or p.startswith(source + '/') for p in ml), source)
        # Every module the service imports must be in the context.
        for module in ['ml_contract.py', 'ml_service/app.py', 'ml_service/serve.py', 'ml_pipeline/weather_forecast.py',
                       'ml_pipeline/ari_forecast.py']:
            self.assertIn(module, ml)

    def test_images_are_scanned_before_publication_from_main_only(self):
        workflow = (ROOT/'.github/workflows/application-ci.yml').read_text(encoding='utf8')
        job = workflow.split('\n  images:\n')[1]
        self.assertNotIn('if: ${{ false }}', workflow)
        self.assertIn('needs: [changes, tests]', job)
        self.assertIn('--exit-code 1 --ignore-unfixed --severity HIGH,CRITICAL', job)
        self.assertRegex(job, r'aquasec/trivy:[0-9.]+@sha256:[a-f0-9]{64}')
        self.assertIn("github.ref == 'refs/heads/main' && github.event_name != 'pull_request'", job)
        self.assertLess(job.index('--severity HIGH,CRITICAL'), job.index('docker push'))
        self.assertLess(job.index('scripts/smoke_images.py'), job.index('docker push'))
        for step in job.split('      - name: ')[1:]:
            if 'configure-aws-credentials' in step or 'docker push' in step:
                self.assertIn("if: env.PUBLISH == 'true'", step)
        self.assertNotRegex(workflow, r'AWS_ACCESS_KEY|AWS_SECRET')

    def test_no_broad_alb_barrier_and_tls_copied_to_image(self):
        unspaced = lambda text: re.sub(r'\s+', '', text)  # terraform fmt decides the layout
        main = unspaced((ROOT/'infrastructure/terraform/main.tf').read_text())
        service = unspaced((ROOT/'infrastructure/terraform/modules/ecs-service/main.tf').read_text())
        self.assertNotIn(unspaced('depends_on = [module.alb]'), main)
        self.assertIn(unspaced('depends_on = [aws_lb_listener_rule.this]'), service)
        self.assertNotIn('origin_header', service)
        tfvars = unspaced((ROOT/'infrastructure/terraform/env/dev.tfvars').read_text())
        self.assertIn(unspaced('DB_TLS_MODE = "verify_identity"'), tfvars)
        self.assertIn('infrastructure/certificates/ ./infrastructure/certificates/', (ROOT/'Dockerfile').read_text())
        import ssl

        region = 'eu-north-1'
        bundle = f'infrastructure/certificates/rds-{region}-bundle.crt'
        self.assertIn('rds-{region}-bundle.crt', (ROOT/'infrastructure/terraform/env/dev.tfvars').read_text())
        self.assertIn(f'!{bundle}', (ROOT/'.dockerignore').read_text().splitlines())
        context = ssl.create_default_context(cafile=str(ROOT / bundle))
        self.assertTrue(context.get_ca_certs())
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
