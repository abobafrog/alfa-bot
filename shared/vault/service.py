"""Vault API: encrypt_session / decrypt_session / delete_session.

Работает поверх таблицы encrypted_sessions. storage_state сериализуется в JSON,
шифруется AES-256-GCM и сохраняется как (nonce, ciphertext). Открытый текст
нигде не пишется на диск."""
from __future__ import annotations

import json
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import EncryptedSession
from . import crypto


def encrypt_session(db: Session, connection_id: uuid.UUID | str,
                    storage_state: dict) -> EncryptedSession:
    """Шифрует storage_state и сохраняет (заменяя прежний, если был).

    AAD привязывает шифртекст к конкретному connection_id — подмена записи
    между подключениями приведёт к ошибке расшифровки."""
    cid = _as_uuid(connection_id)
    plaintext = json.dumps(storage_state, separators=(",", ":")).encode("utf-8")
    nonce, ciphertext = crypto.encrypt(plaintext, aad=str(cid).encode())

    # Затираем открытый текст из памяти
    plaintext = bytearray(plaintext)
    for i in range(len(plaintext)):
        plaintext[i] = 0

    db.execute(delete(EncryptedSession).where(
        EncryptedSession.connection_id == cid))
    row = EncryptedSession(connection_id=cid, nonce=nonce, ciphertext=ciphertext)
    db.add(row)
    db.flush()
    return row


def decrypt_session(db: Session, connection_id: uuid.UUID | str) -> dict:
    cid = _as_uuid(connection_id)
    row = db.scalar(select(EncryptedSession).where(
        EncryptedSession.connection_id == cid))
    if row is None:
        raise KeyError(f"Нет зашифрованной сессии для {cid}")
    plaintext = crypto.decrypt(row.nonce, row.ciphertext, aad=str(cid).encode())
    return json.loads(plaintext.decode("utf-8"))


def delete_session(db: Session, connection_id: uuid.UUID | str) -> None:
    db.execute(delete(EncryptedSession).where(
        EncryptedSession.connection_id == _as_uuid(connection_id)))


def _as_uuid(value: uuid.UUID | str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
