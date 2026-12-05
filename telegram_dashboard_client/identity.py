from __future__ import annotations

import hashlib
import hmac


def hmac_user_key(user_id: int, secret: str) -> str:
    if isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("user_id must be a positive Telegram user ID")
    key = secret.encode("utf-8")
    if len(key) < 32:
        raise ValueError("HMAC secret must contain at least 32 bytes")
    return hmac.new(key, str(user_id).encode("ascii"), hashlib.sha256).hexdigest()
