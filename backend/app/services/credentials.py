import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import Credential, utcnow
from app.security.crypto import decrypt, encrypt, key_version


def _context(credential: Credential) -> str:
    return f"{credential.organization_id}:{credential.id}:{credential.kind}"


def store(db: Session, org_id: uuid.UUID, kind: str, label: str, secret: str) -> Credential:
    credential = Credential(id=uuid.uuid4(), organization_id=org_id, kind=kind, label=label, ciphertext="")
    credential.ciphertext = encrypt(secret, _context(credential))
    db.add(credential)
    db.flush()
    return credential


def reveal(db: Session, org_id: uuid.UUID, credential_id: uuid.UUID | None) -> str | None:
    if credential_id is None:
        return None
    credential = db.scalar(
        select(Credential).where(Credential.id == credential_id, Credential.organization_id == org_id)
    )
    if not credential or credential.revoked_at:
        raise NotFound("The credential was revoked", code="credential_revoked")
    return decrypt(credential.ciphertext, _context(credential))


def revoke(db: Session, credential_id: uuid.UUID | None) -> None:
    """Destroy the ciphertext as well, so a revoked secret cannot be recovered from the live database."""
    if credential_id and (credential := db.get(Credential, credential_id)):
        credential.ciphertext = ""
        credential.revoked_at = utcnow()


def rotate_all(db: Session) -> int:
    """Re-encrypt every credential that is not under the active key."""
    from app.config import get_settings

    active = next(iter(get_settings().key_ring()))
    count = 0
    for credential in db.scalars(select(Credential).where(Credential.revoked_at.is_(None)).with_for_update()):
        if key_version(credential.ciphertext) != active:
            context = _context(credential)
            credential.ciphertext = encrypt(decrypt(credential.ciphertext, context), context)
            count += 1
    return count
