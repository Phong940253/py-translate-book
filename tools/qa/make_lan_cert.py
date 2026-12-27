"""Create a LAN certificate so a phone can install the offline PWA.

A service worker only runs on a secure origin. Without one, `http://<lan-ip>`
gets no worker at all: the phone can read while it is on the network and loses
the book the moment it is not. So the reader needs HTTPS on the LAN, which needs
a certificate the phone trusts.

This writes four files into `var/tls/` (git-ignored):

  lan-ca.crt     the CA to install on the phone (once)
  lan-ca.key     the CA's private key: never copy it to another device
  lan-cert.pem   the server certificate, signed by that CA
  lan-key.pem    its private key

The certificate names every LAN address of this machine, so it stays valid when
the router hands out a different one, and `localhost`/`127.0.0.1` for this
computer. Re-run it (`--force`) after the addresses change: the CA is reused, so
the phone keeps trusting it. A CA made before its key was kept, or one about to
expire, is replaced and has to be installed again; the script says so.

  python tools/qa/make_lan_cert.py            # create if missing
  python tools/qa/make_lan_cert.py --force    # reissue (addresses changed)
  python tools/qa/make_lan_cert.py --days 3650

Then serve with TLS:

  WEBUI_TLS=1 python -m webui.app
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import os
import socket
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_ROOT, "src"))

from pytb.paths import PROJECT_ROOT

OUT = os.path.join(PROJECT_ROOT, "var", "tls")


def lan_addresses() -> list[str]:
    """Every IPv4 address this machine answers on, plus loopback."""
    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if addr not in found:
                found.append(addr)
    except OSError:
        pass
    # A UDP "connect" to a public address asks the routing table which local
    # address would be used; nothing is sent.
    for probe in ("10.255.255.255", "192.168.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 9))
                addr = sock.getsockname()[0]
            if addr not in found:
                found.append(addr)
        except OSError:
            continue
    for addr in ("127.0.0.1",):
        if addr not in found:
            found.append(addr)
    return [a for a in found if ipaddress.ip_address(a) and not ipaddress.ip_address(a).is_link_local]


# A CA the phone has to reinstall every other year defeats "install it once".
CA_DAYS = 3650


def load_ca(ca_path: str, key_path: str, days: int):
    """``(ca, key)`` from an earlier run, or ``None`` when it cannot sign again."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    try:
        with open(ca_path, "rb") as fh:
            ca = x509.load_pem_x509_certificate(fh.read())
        with open(key_path, "rb") as fh:
            key = serialization.load_pem_private_key(fh.read(), password=None)
    except (OSError, ValueError):
        return None
    left = ca.not_valid_after_utc - dt.datetime.now(dt.timezone.utc)
    if ca.public_key() != key.public_key() or left < dt.timedelta(days=min(days, 30)):
        return None
    return ca, key


def make_ca():
    """A new self-signed ``(ca, key)``."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "py-translate-book LAN CA"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "py-translate-book"),
    ])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(digital_signature=False, content_commitment=False,
                          key_encipherment=False, data_encipherment=False,
                          key_agreement=False, key_cert_sign=True, crl_sign=True,
                          encipher_only=False, decipher_only=False),
            critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
                       critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    return ca, ca_key


def san_entry(name: str):
    """An address or a host name as a certificate entry."""
    from cryptography import x509

    try:
        return x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        return x509.DNSName(name)


def build(names: list[str], days: int, ca, ca_key):
    """``(server certificate, its key)`` for ``names``, signed by the CA."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = dt.datetime.now(dt.timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    san = [x509.DNSName("localhost")] + [san_entry(name) for name in names]
    server = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "py-translate-book"),
        ]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(min(now + dt.timedelta(days=min(days, 825)), ca.not_valid_after_utc))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                       critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return server, key


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--days", type=int, default=825)
    ap.add_argument("--host", action="append", default=[],
                    help="extra IP or name the certificate must cover")
    args = ap.parse_args()

    ca_path = os.path.join(OUT, "lan-ca.crt")
    cert_path = os.path.join(OUT, "lan-cert.pem")
    key_path = os.path.join(OUT, "lan-key.pem")
    ca_key_path = os.path.join(OUT, "lan-ca.key")
    if not args.force and all(os.path.isfile(p) for p in (ca_path, cert_path, key_path)):
        print(f"already there: {OUT} (use --force to reissue)")
        print_help()
        return 0

    names = lan_addresses() + [h for h in args.host if h]
    from cryptography.hazmat.primitives import serialization

    kept = load_ca(ca_path, ca_key_path, args.days)
    had_ca = os.path.isfile(ca_path)
    ca, ca_key = kept or make_ca()
    server, key = build(names, args.days, ca, ca_key)
    os.makedirs(OUT, exist_ok=True)
    if kept is None:
        with open(ca_key_path, "wb") as fh:
            fh.write(ca_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()))
        os.chmod(ca_key_path, 0o600)
        with open(ca_path, "wb") as fh:
            fh.write(ca.public_bytes(serialization.Encoding.PEM))
        if had_ca:
            print("NOTE: this is a new CA, install lan-ca.crt on the phone again")
    with open(cert_path, "wb") as fh:
        fh.write(server.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as fh:
        fh.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
    print(f"certificate covers: {', '.join(sorted(set(names)))}")
    print("wrote:", ca_path, cert_path, key_path, sep="\n  ")
    print_help()
    return 0


def print_help() -> None:
    print("""
Next:
  1. serve with TLS (opt-in, plain HTTP stays the default):
       WEBUI_TLS=1 python -m webui.app
  2. on the phone, install the CA once:
       transfer var/tls/lan-ca.crt, then
       Settings -> Security -> Encryption & credentials -> Install a certificate
       -> CA certificate -> (Android 14 hides this behind "Install certificate")
     Chrome warns once; accept it and check the padlock is not crossed out.
  3. open https://<lan-ip>:5000 in Chrome, menu -> "Add to Home screen"
  4. in the library, "Tải về offline" the books to read on the phone.
""")


if __name__ == "__main__":
    raise SystemExit(main())
