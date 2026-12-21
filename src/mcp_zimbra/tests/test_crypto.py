import pytest
from cryptography.fernet import Fernet

from mcp_zimbra.crypto import decrypt, encrypt


def test_round_trip():
    assert decrypt(encrypt("secret")) == "secret"


def test_ciphertext_does_not_contain_the_password():
    assert "secret" not in encrypt("secret")


def test_two_encryptions_of_the_same_value_differ():
    assert encrypt("secret") != encrypt("secret")


def test_missing_key_is_an_error(monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY")
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        encrypt("secret")


def test_another_key_cannot_decrypt(monkeypatch):
    token = encrypt("secret")
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(ValueError):
        decrypt(token)