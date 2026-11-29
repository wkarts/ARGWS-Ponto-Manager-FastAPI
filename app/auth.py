import hashlib
import hmac
import secrets


def digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def hash_password(password):
    if not 14 <= len(password) <= 128:
        raise ValueError("A senha deve ter entre 14 e 128 caracteres")
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + digest(password, salt).hex()


DUMMY = hash_password(secrets.token_urlsafe(24))


def check_password(password, encoded):
    if len(password) > 128:
        return False
    salt, expected = encoded.split(":")
    return hmac.compare_digest(digest(password, bytes.fromhex(salt)).hex(), expected)
