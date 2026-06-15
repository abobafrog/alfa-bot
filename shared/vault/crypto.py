"""AES-256-GCM шифрование. Мастер-ключ берётся из окружения (base64, 32 байта).

В проде мастер-ключ должен жить в KMS/HSM, а не в env (см. docs/ARCHITECTURE.md,
§6). Здесь — MVP-вариант с ключом из переменной окружения."""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..config import settings

NONCE_BYTES = 12


def _master_key() -> bytes:
    raw = settings.vault_master_key_b64
    if not raw:
        raise RuntimeError("VAULT_MASTER_KEY_B64 не задан")
    key = base64.b64decode(raw)
    if len(key) != 32:
        raise RuntimeError("Мастер-ключ должен быть ровно 32 байта (AES-256)")
    return key


def encrypt(plaintext: bytes, aad: bytes | None = None) -> tuple[bytes, bytes]:
    """Возвращает (nonce, ciphertext+tag)."""
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(_master_key()).encrypt(nonce, plaintext, aad)
    return nonce, ciphertext


def decrypt(nonce: bytes, ciphertext: bytes, aad: bytes | None = None) -> bytes:
    return AESGCM(_master_key()).decrypt(nonce, ciphertext, aad)
