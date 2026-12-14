"""Guest identity boundary shared by reader comments and discussions."""
import hashlib
import hmac
import re
from typing import Optional

from fastapi import HTTPException

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_uuid(uuid: str) -> str:
    if not uuid or not UUID_RE.match(uuid):
        raise HTTPException(status_code=400, detail="Invalid commenter UUID")
    return uuid.lower()


def _viewer_uuid(header_value: Optional[str]) -> Optional[str]:
    """Permissive: malformed header → None (read-only context)."""
    if not header_value:
        return None
    s = header_value.strip()
    if UUID_RE.match(s):
        return s.lower()
    return None


# ------------------------------------------------------------------
# Public response shaping
# ------------------------------------------------------------------

def _fingerprint(display_name: Optional[str], email: Optional[str]) -> str:
    """
    4-hex-char public tag derived from (display_name, email).

    Lets readers disambiguate impersonation: an impostor reusing
    someone else's display name will not know their email, so the
    tag will differ. Email is treated as a shared secret since it
    is never exposed in public responses. Tying the tag to the
    display name (instead of UUID) means it follows the user across
    devices, where the UUID would otherwise change.
    """
    name = (display_name or "").strip().casefold()
    mail = (email or "").strip().lower()
    if not name and not mail:
        return ""
    payload = f"{name}\x1f{mail}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:4]


def account_key(account):
    # This namespace cannot be supplied via the guest UUID parser.
    return f"account:{account['id']}"


def owns(row, viewer):
    if row.get("account_id") is not None:
        return viewer == f"account:{row['account_id']}"
    return bool(viewer and row.get("account_id") is None and
                hmac.compare_digest(viewer, str(row.get("commenter_uuid")).lower()))


def public_author(row):
    if row["status"] == "deleted":
        return {"display_name": "[removed]", "fingerprint": ""}
    return {"display_name": row.get("display_name"),
            "moderator": row.get("author_role") == "moderator",
            "fingerprint": _fingerprint(row.get("display_name"), row.get("email"))}
