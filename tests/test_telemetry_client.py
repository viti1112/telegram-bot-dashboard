import pytest

from telegram_dashboard_client import hmac_user_key


def test_hmac_user_key_is_stable_and_uses_full_sha256_hex():
    assert hmac_user_key(123456, "s" * 32) == (
        "d8780f938387baf61f932d8ae461c95f767f4c6b29766b20b730ef50012b5491"
    )


@pytest.mark.parametrize("user_id", [0, -1, True])
def test_hmac_user_key_rejects_invalid_user_ids(user_id):
    with pytest.raises(ValueError, match="positive Telegram user ID"):
        hmac_user_key(user_id, "s" * 32)


def test_hmac_user_key_rejects_short_secrets():
    with pytest.raises(ValueError, match="at least 32 bytes"):
        hmac_user_key(123456, "short")
