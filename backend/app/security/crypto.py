"""AES-256-GCM envelope for credentials at rest, with versioned keys.

Format: ``v1.<key version>.<base64(nonce + ciphertext)>``. The associated data binds a ciphertext to
its owner so a value copied between rows or tenants fails to decrypt.
"""

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings


class DecryptionError(Exception):
    pass


def encrypt(plaintext: str, context: str) -> str:
    version, key = next(iter(get_settings().key_ring().items()))
    nonce = os.urandom(12)
    sealed = nonce + AESGCM(key).encrypt(nonce, plaintext.encode(), context.encode())
    return f"v1.{version}.{base64.urlsafe_b64encode(sealed).decode()}"


def decrypt(token: str, context: str) -> str:
    try:
        scheme, version, body = token.split(".", 2)
        key = get_settings().key_ring()[version]
        if scheme != "v1":
            raise ValueError(scheme)
        sealed = base64.urlsafe_b64decode(body)
        return AESGCM(key).decrypt(sealed[:12], sealed[12:], context.encode()).decode()
    except (ValueError, KeyError, InvalidTag) as exc:
        raise DecryptionError("Credential cannot be decrypted with the configured keys") from exc


def key_version(token: str) -> str:
    return token.split(".", 2)[1]
