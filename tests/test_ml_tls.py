"""Real loopback TLS with a freshly issued pair; synthetic token, no network or database."""

import os
import socket
import ssl
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch

import uvicorn

from climate_health.ml_client import MLClient, ca_file_from_pem
from ml_service.app import app
from ml_service.serve import check, write_provided_pair, write_tls_pair
from test_weather_forecast import history

TOKEN = "synthetic-test-only"


class MLServiceTLSTests(unittest.TestCase):
    def setUp(self):
        certificates, keys, other = (tempfile.TemporaryDirectory() for _ in range(3))
        for directory in (certificates, keys, other):
            self.addCleanup(directory.cleanup)
        self.ca_dir, self.other = certificates.name, other.name
        self.ca, key = write_tls_pair(certificates.name, keys.name)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_level="critical", ssl_certfile=str(self.ca), ssl_keyfile=str(key)
            )
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()

        self.addCleanup(stop)
        deadline = monotonic() + 10
        while not server.started and monotonic() < deadline:
            sleep(0.05)
        self.assertTrue(server.started)
        env = patch.dict(os.environ, {"ML_SERVICE_TOKEN": TOKEN, "CLIMATE_ENV": "aws"})
        env.start()
        self.addCleanup(env.stop)

    def forecast(self, ca_file):
        client = MLClient(
            f"https://localhost:{self.port}", TOKEN, allowed_host="localhost", ca_file=str(ca_file)
        )
        return client.forecast({"lat": 49.84, "lon": 24.03, "history": history()})

    def test_backend_client_forecasts_over_the_issued_certificate(self):
        result, reason = self.forecast(self.ca)
        self.assertIsNone(reason)
        self.assertEqual(result["target_date"], "2026-01-09")
        check(self.ca_dir, self.port)

    def test_certificate_names_the_ecs_link_alias(self):
        context = ssl.create_default_context(cafile=str(self.ca))
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname="ml") as secured:
                self.assertEqual(secured.getpeercert()["subject"], ((("commonName", "ml"),),))
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
            with self.assertRaises(ssl.SSLCertVerificationError):
                context.wrap_socket(raw, server_hostname="other")

    def test_certificate_from_another_start_is_rejected(self):
        stale, _ = write_tls_pair(self.other, self.other)
        self.assertEqual(self.forecast(stale), (None, "service_tls_failed"))

    def test_private_key_never_reaches_the_shared_directory(self):
        self.assertEqual([p.name for p in Path(self.ca_dir).iterdir()], ["ca.crt"])
        self.assertNotIn(b"PRIVATE KEY", self.ca.read_bytes())

    def test_certificate_issued_by_terraform_is_written_and_trusted_from_pem(self):
        cert_text = self.ca.read_text()
        with tempfile.TemporaryDirectory() as directory:
            cert_path, key_path = write_provided_pair(cert_text, "KEY-PEM", directory)
            self.assertEqual(cert_path.read_text(), cert_text)
            self.assertEqual(key_path.read_text(), "KEY-PEM")
            if os.name == "posix":
                self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)
        with patch.dict(os.environ, {"ML_TLS_CA_PEM": cert_text}):
            client = MLClient(f"https://localhost:{self.port}", TOKEN, allowed_host="localhost")
            # A client per request must not leave a new file in the small /tmp each time.
            self.assertEqual(MLClient().ca_file, client.ca_file)
        self.addCleanup(ca_file_from_pem.cache_clear)
        self.addCleanup(os.remove, client.ca_file)
        result, reason = client.forecast({"lat": 49.84, "lon": 24.03, "history": history()})
        self.assertIsNone(reason)
        self.assertEqual(result["target_date"], "2026-01-09")
        check(None, self.port, ca_pem=cert_text)


if __name__ == "__main__":
    unittest.main()
