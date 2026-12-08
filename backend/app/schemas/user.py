from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.roles import UserRole


class UserRegister(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=8, max_length=128)
    email: EmailStr | None = None
    phone: str | None = Field(None, max_length=20)

    @field_validator("password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        """F8：至少 8 位 + 字母与数字两类（存量用户登录不受影响）。"""
        if not any(ch.isalpha() for ch in v) or not any(ch.isdigit() for ch in v):
            raise ValueError("密码需同时包含字母和数字，且至少 8 位")
        return v


class UserLogin(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    username: str
    email: str | None
    phone: str | None
    role: str
    status: int
    created_at: datetime

    model_config = {"from_attributes": True}


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    phone: str | None = Field(None, max_length=20)
    # B2-4：改用角色白名单常量（此前是与 AdminUserUpdate 各自硬编码的正则，容易漂移）
    role: UserRole | None = None
    status: int | None = Field(None, ge=0, le=1)


class UserListResponse(BaseModel):
    total: int
    items: list[UserResponse]
