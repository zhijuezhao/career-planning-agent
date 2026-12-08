"""API Key 的加密存储与掩码回显（B2-1）。

约定：
    * 落库一律 `encrypt_secret()` → `enc:v1:<fernet-token>`；
    * 读取用 `decrypt_secret()`，**兼容历史明文**（ai_configs.api_key_encrypted 就是明文），
      所以无需数据迁移；
    * 对外接口只回 `mask_secret()`（`sk-***1234`），永不回明文。

密钥派生（#7，2026-10-22 修订）
------------------------------
**加密密钥与 JWT 密钥解耦**：

* 配了 `SECRETS_ENCRYPTION_KEY` → 用它派生主密钥；轮换 `JWT_SECRET_KEY` 不再影响密钥解密
  （此前两者共用 `jwt_secret_key`，换 JWT 会把 3 个供应商密钥一起打瘫 —— 真实发生过）。
* 没配 → **回落到 `jwt_secret_key`**，与历史行为逐字一致（已存的密文立刻还能解）。
* `decrypt_secret()` 会**依次尝试**主密钥与历史密钥：这样"先上线解耦、后轮换 JWT"
  这个顺序不会把老密文变成垃圾。

## 正确的迁移顺序（很重要，别反过来）

1. 先配好 `SECRETS_ENCRYPTION_KEY` 并重启（此时**不要**动 `JWT_SECRET_KEY`）——
   老密文仍能靠 jwt 回落解开；
2. 让管理员在管理端把 3 个供应商密钥**重新保存一次**（这一步把密文迁移到新主密钥）；
   用 `needs_reencrypt()` 可以判断哪些还需要补一次（管理端/脚本可据此提示）；
3. 之后再轮换 `JWT_SECRET_KEY`。

反过来做（先轮换 JWT 再配解耦密钥）没有任何补救手段：旧 jwt 派生出的主密钥已经不存在了，
那些密文只能靠重新填写 api_key 恢复。
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

from app.config import get_settings

_PREFIX = "enc:v1:"


def _fernet_from_seed(seed: str) -> Fernet:
    """任意字符串 → Fernet 实例（SHA256 派生 32 字节 key）。"""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _fernets() -> list[Fernet]:
    """候选密钥，**第一个用于加密**，全部用于解密。

    顺序：`SECRETS_ENCRYPTION_KEY`（若配置）→ `jwt_secret_key`（历史派生）。
    重复的 seed 只保留一次（两者相同时不做无谓的二次尝试）。
    """
    settings = get_settings()
    seeds: list[str] = []
    dedicated = (settings.secrets_encryption_key or "").strip()
    if dedicated:
        seeds.append(dedicated)
    legacy = settings.jwt_secret_key
    if legacy and legacy not in seeds:
        seeds.append(legacy)
    return [_fernet_from_seed(seed) for seed in seeds]


def is_encrypted(value: str | None) -> bool:
    return bool(value) and value.startswith(_PREFIX)


def encrypt_secret(plain: str) -> str:
    """明文 → 密文（幂等保护：已是密文则原样返回，避免二次加密）。"""
    if not plain:
        return ""
    if is_encrypted(plain):
        return plain
    return _PREFIX + _fernets()[0].encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(stored: str | None) -> str:
    """密文 → 明文；历史明文原样返回；所有候选密钥都不匹配时返回空串并告警。"""
    if not stored:
        return ""
    if not is_encrypted(stored):
        return stored

    token = stored[len(_PREFIX):].encode("utf-8")
    for fernet in _fernets():
        try:
            return fernet.decrypt(token).decode("utf-8")
        except InvalidToken:
            continue  # 试下一条候选密钥

    logger.warning(
        "API Key 解密失败（SECRETS_ENCRYPTION_KEY 与 JWT_SECRET_KEY 都解不开），"
        "请重新保存该供应商密钥"
    )
    return ""


def mask_secret(plain: str | None) -> str:
    """掩码回显：`sk-***1234`（短密钥只保留末 4 位）。"""
    if not plain:
        return ""
    if len(plain) <= 8:
        return "***" + plain[-4:]
    return f"{plain[:3]}***{plain[-4:]}"


def needs_reencrypt(stored: str | None) -> bool:
    """这条密文是否仍由**历史密钥**加密（= 需要用当前主密钥重新保存一次）。

    用途：解耦上线后，让管理端/脚本能精确指出"哪几条还没迁移"，而不是盲目全部重填。

    Returns:
        True  —— 主密钥解不开、历史密钥能解开 → 需要重新加密；
        False —— 明文 / 空值 / 主密钥可解 / 两条都解不开（后者属于"坏了"，不是"待迁移"）。
    """
    if not is_encrypted(stored):
        return False

    fernets = _fernets()
    if len(fernets) < 2:  # 没配独立密钥时不存在"新旧"之分
        return False

    token = stored[len(_PREFIX):].encode("utf-8")
    try:
        fernets[0].decrypt(token)
        return False  # 已经是主密钥加密的
    except InvalidToken:
        pass

    for fernet in fernets[1:]:
        try:
            fernet.decrypt(token)
            return True  # 历史密钥能解 → 待迁移
        except InvalidToken:
            continue
    return False


__all__ = [
    "decrypt_secret",
    "encrypt_secret",
    "is_encrypted",
    "mask_secret",
    "needs_reencrypt",
]
