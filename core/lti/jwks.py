"""Persistent RSA signing identity for the LTI *tool* (Mentorix Studio).

This JWKS is for Canvas to verify tool-originated JWTs (e.g. Deep Linking).
It is distinct from Canvas' own JWKS used to verify inbound LTI launches.
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def _private_key_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    return (
        Path(
            os.environ.get("LTI_PRIVATE_KEY_PATH")
            or root / "data" / "lti" / "tool_private_key.pem"
        )
        .expanduser()
        .resolve()
    )


def _private_key():
    # flock prevents concurrent workers from generating different keys.
    # Key is created only once and never silently replaced on a normal restart.
    import fcntl

    path = _private_key_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = path.with_name(path.name + ".lock")
    with open(lock, "a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if not path.exists():
            key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
            raw = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            fd, temp = tempfile.mkstemp(prefix=".lti-key-", dir=path.parent)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as writer:
                    writer.write(raw)
                    writer.flush()
                    os.fsync(writer.fileno())
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("LTI private key must be a regular file")
        if path.stat().st_mode & 0o077:
            raise RuntimeError("LTI private key permissions must be 0600")
        raw = path.read_bytes()
        key = serialization.load_pem_private_key(raw, password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise RuntimeError("LTI private key must be RSA >= 2048 bits")
        return key


def _b64(number: int) -> str:
    return (
        base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big"))
        .rstrip(b"=")
        .decode("ascii")
    )


def public_jwk() -> dict:
    public_numbers = _private_key().public_key().public_numbers()
    n, e = _b64(public_numbers.n), _b64(public_numbers.e)
    kid = (
        base64.urlsafe_b64encode(hashlib.sha256(f"{n}.{e}".encode()).digest()[:16])
        .rstrip(b"=")
        .decode()
    )
    return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": n, "e": e}


def public_jwks() -> dict:
    return {"keys": [public_jwk()]}


def sign_tool_jwt(claims: dict) -> str:
    """Sign a standards-compliant *outgoing* LTI JWT built by the caller."""
    import jwt

    return jwt.encode(
        claims,
        _private_key(),
        algorithm="RS256",
        headers={"kid": public_jwk()["kid"], "typ": "JWT"},
    )
