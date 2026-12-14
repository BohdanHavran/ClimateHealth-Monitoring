"""Container entry point: uvicorn over TLS when a certificate is configured.

In AWS, Terraform issues the pair and passes it as ML_TLS_CERT_PEM and ML_TLS_KEY_PEM;
the key is written to an owner-only file in this container's temporary directory.
Without them, ML_TLS_DIR makes the container issue its own certificate at every start
and put only that certificate in the shared volume the Backend reads (CI smoke test).
"""

import os
import ssl
import sys
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

HOST_NAME = "ml"  # the ECS link alias the Backend verifies
PORT = 8001
CA_NAME = "ca.crt"


def write_tls_pair(ca_dir, key_dir):
    """Write ca_dir/ca.crt and a private key_dir/server.key; return both paths."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST_NAME)])
    now = datetime.now(timezone.utc)
    # shortcut: renewed only by a restart; add timed renewal if a task can outlive 825 days.
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=825))
        # "localhost" serves only the container's own health check.
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(HOST_NAME), x509.DNSName("localhost")]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path = Path(key_dir) / "server.key"
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as key_file:
        key_file.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    cert_path = Path(ca_dir) / CA_NAME
    pending = cert_path.with_suffix(".tmp")
    pending.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    os.replace(pending, cert_path)  # the Backend never sees a partial file
    return cert_path, key_path


def write_provided_pair(cert_pem, key_pem, directory):
    """Write a certificate and key issued by Terraform; the key file is owner-only."""
    cert_path, key_path = Path(directory) / "server.crt", Path(directory) / "server.key"
    for path, text, mode in ((cert_path, cert_pem, 0o644), (key_path, key_pem, 0o600)):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
    return cert_path, key_path


def check(tls_dir, port=PORT, ca_pem=None):
    """Raise unless /health/live answers; with TLS the certificate is verified."""
    if ca_pem:
        context = ssl.create_default_context(cadata=ca_pem)
        url = f"https://localhost:{port}/health/live"
    elif tls_dir:
        context = ssl.create_default_context(cafile=str(Path(tls_dir) / CA_NAME))
        url = f"https://localhost:{port}/health/live"
    else:
        context, url = None, f"http://127.0.0.1:{port}/health/live"
    with urllib.request.urlopen(url, context=context, timeout=3):
        pass


def main(arguments):
    tls_dir = os.getenv("ML_TLS_DIR")
    cert_pem, key_pem = os.getenv("ML_TLS_CERT_PEM"), os.getenv("ML_TLS_KEY_PEM")
    provided = bool(cert_pem and key_pem)
    if arguments == ["--check"]:
        check(tls_dir, ca_pem=os.getenv("ML_TLS_CA_PEM") if provided else None)
        return
    options = {}
    if provided:
        cert_path, key_path = write_provided_pair(cert_pem, key_pem, tempfile.mkdtemp())
        options = {"ssl_certfile": str(cert_path), "ssl_keyfile": str(key_path)}
    elif tls_dir:
        cert_path, key_path = write_tls_pair(tls_dir, tempfile.mkdtemp())
        options = {"ssl_certfile": str(cert_path), "ssl_keyfile": str(key_path)}
    uvicorn.run("ml_service.app:app", host="0.0.0.0", port=PORT, **options)


if __name__ == "__main__":
    main(sys.argv[1:])
