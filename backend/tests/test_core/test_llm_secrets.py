"""供应商密钥加密（``app/core/llm/secrets.py``）单测 —— #7 密钥与 JWT 解耦。

核心断言：**加密密钥与 JWT 密钥解耦后，轮换 JWT 不会再打瘫已存的供应商密钥**；
同时"先解耦、后轮换"这个顺序必须真的能平滑迁移（老密文可解 + 能指出哪些待迁移）。
"""

from __future__ import annotations

import base64
import hashlib

import pytest
from app.config import get_settings
from app.core.llm import secrets as secrets_mod
from cryptography.fernet import Fernet

LEGACY_JWT = "legacy-jwt-secret-for-tests"
DEDICATED = "dedicated-secrets-key-for-tests"


def _legacy_token(plain: str, jwt: str) -> str:
    """按**旧实现**手工造一条密文（seed = jwt_secret_key）。

    这样能证明"升级后仍能解开历史密文"，而不是自己加密自己解。
    """
    key = hashlib.sha256(jwt.encode("utf-8")).digest()
    fernet = Fernet(base64.urlsafe_b64encode(key))
    return secrets_mod._PREFIX + fernet.encrypt(plain.encode("utf-8")).decode("utf-8")


@pytest.fixture
def configure(monkeypatch):
    """改环境变量并清掉 `get_settings` 的 lru_cache（否则新值不生效）。"""

    def _set(*, jwt: str | None = None, dedicated: str | None = None) -> None:
        if jwt is not None:
            monkeypatch.setenv("JWT_SECRET_KEY", jwt)
        if dedicated is not None:
            monkeypatch.setenv("SECRETS_ENCRYPTION_KEY", dedicated)
        get_settings.cache_clear()

    yield _set
    get_settings.cache_clear()


class TestDecoupledKeys:
    def test_legacy_ciphertext_still_decrypts_after_decoupling(self, configure):
        """上线解耦那一刻，**已存的旧密文必须立刻还能解**（不改数据、不改调用方）。"""
        legacy = _legacy_token("sk-legacy-1234", LEGACY_JWT)

        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)  # 只加新密钥，JWT 不动

        assert secrets_mod.decrypt_secret(legacy) == "sk-legacy-1234"

    def test_new_encryption_uses_dedicated_key(self, configure):
        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)

        token = secrets_mod.encrypt_secret("sk-new-5678")

        # 用独立密钥直接解开 → 证明加密真的走的是新主密钥
        fernet = Fernet(
            base64.urlsafe_b64encode(hashlib.sha256(DEDICATED.encode("utf-8")).digest())
        )
        assert fernet.decrypt(token[len(secrets_mod._PREFIX):].encode("utf-8")).decode() == "sk-new-5678"

    def test_rotating_jwt_after_migration_keeps_working(self, configure):
        """**这就是 #7 要解决的场景**：迁移完之后轮换 JWT，供应商密钥不受影响。"""
        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)
        token = secrets_mod.encrypt_secret("sk-survives-rotation")

        configure(jwt="brand-new-jwt-secret", dedicated=DEDICATED)  # 轮换 JWT

        assert secrets_mod.decrypt_secret(token) == "sk-survives-rotation"

    def test_legacy_ciphertext_is_flagged_for_reencrypt(self, configure):
        """解耦后要能**精确指出**哪几条还在旧密钥上（管理端据此提示重填）。"""
        legacy = _legacy_token("sk-old", LEGACY_JWT)
        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)

        assert secrets_mod.needs_reencrypt(legacy) is True
        assert secrets_mod.needs_reencrypt(secrets_mod.encrypt_secret("sk-new")) is False

    def test_no_dedicated_key_behaves_like_before(self, configure):
        """没配独立密钥时与历史行为逐字一致（回落到 jwt 派生）。

        注意：Fernet 密文带时间戳与随机 IV，**同明文两次加密结果不同**，
        所以只能"用旧派生方式解开"来证明，不能比字符串相等。
        """
        configure(jwt=LEGACY_JWT, dedicated="")

        token = secrets_mod.encrypt_secret("sk-fallback")

        legacy_fernet = Fernet(
            base64.urlsafe_b64encode(hashlib.sha256(LEGACY_JWT.encode("utf-8")).digest())
        )
        assert (
            legacy_fernet.decrypt(token[len(secrets_mod._PREFIX):].encode("utf-8")).decode()
            == "sk-fallback"
        )
        assert secrets_mod.decrypt_secret(token) == "sk-fallback"
        assert secrets_mod.needs_reencrypt(token) is False  # 不存在"新旧"之分

    def test_rotating_jwt_before_migration_is_lossy(self, configure):
        """反过来的顺序是无法补救的 —— 把这个**已知代价**钉成用例，避免以后误以为能兼容。"""
        legacy = _legacy_token("sk-doomed", LEGACY_JWT)

        configure(jwt="rotated-too-early", dedicated="")  # 先轮换、且没配独立密钥

        assert secrets_mod.decrypt_secret(legacy) == ""


class TestBasicContract:
    def test_encrypt_is_idempotent(self, configure):
        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)
        once = secrets_mod.encrypt_secret("sk-x")
        assert secrets_mod.encrypt_secret(once) == once

    def test_plaintext_passthrough(self, configure):
        """历史明文（ai_configs.api_key_encrypted 就是明文）原样返回，无需迁移。"""
        configure(jwt=LEGACY_JWT, dedicated=DEDICATED)
        assert secrets_mod.decrypt_secret("sk-plain") == "sk-plain"
        assert secrets_mod.decrypt_secret("") == ""
        assert secrets_mod.decrypt_secret(None) == ""

    def test_is_encrypted(self):
        assert secrets_mod.is_encrypted("enc:v1:abc") is True
        assert secrets_mod.is_encrypted("sk-plain") is False
        assert secrets_mod.is_encrypted(None) is False

    def test_mask_secret(self):
        assert secrets_mod.mask_secret("sk-1234567890abcd") == "sk-***abcd"
        assert secrets_mod.mask_secret("short") == "***hort"
        assert secrets_mod.mask_secret("") == ""
