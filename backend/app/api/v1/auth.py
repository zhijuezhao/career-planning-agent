from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import check_login, check_register
from app.domain.models.user import User
from app.infrastructure.database import get_db
from app.infrastructure.security import create_access_token, decode_access_token, hash_password, verify_password
from app.schemas.user import TokenResponse, UserLogin, UserRegister, UserResponse

router = APIRouter()


_bearer_scheme = HTTPBearer(auto_error=False, description="Bearer token")


async def require_auth(
    # P2-1：HTTPBearer(auto_error=False) 让 OpenAPI 生成 securitySchemes / Authorize 按钮，
    # 同时缺 token 时仍由下面的手动判空返回 401（不能用必填 Header，否则会变 422）。
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    # 兼容既有手写 Header 调用；同时作为 HTTPBearer 未解析时的兜底
    authorization: str | None = Header(None, description="Bearer token"),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is not None:
        token = credentials.credentials
    else:
        if not authorization:
            raise HTTPException(status_code=401, detail="缺少 Authorization 请求头")
        if not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Authorization 头格式应为 Bearer token")
        token = authorization[7:]

    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")

    if user.status != 1:
        raise HTTPException(status_code=403, detail="Account is disabled")

    return user


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(data: UserRegister, request: Request, db: AsyncSession = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    retry = check_register(client_ip)
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="注册过于频繁，请稍后再试",
            headers={"Retry-After": str(int(retry) + 1)},
        )

    username_taken = (
        await db.execute(select(User).where(User.username == data.username))
    ).scalar_one_or_none()
    email_taken = None
    if data.email:
        email_taken = (
            await db.execute(select(User).where(User.email == data.email))
        ).scalar_one_or_none()
    # F11：统一文案，避免"先查用户名"就泄露哪个字段被占用
    if username_taken or email_taken:
        raise HTTPException(status_code=400, detail="用户名或邮箱已被占用")

    user = User(
        username=data.username,
        password_hash=hash_password(data.password),
        email=data.email,
        phone=data.phone,
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse)
async def login(data: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    retry = check_login(data.username)
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(int(retry) + 1)},
        )

    result = await db.execute(select(User).where(User.username == data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    if user.status != 1:
        raise HTTPException(status_code=403, detail="Account is disabled")

    token = create_access_token({"sub": str(user.id), "username": user.username})
    return TokenResponse(access_token=token)


@router.get("/me", response_model=UserResponse)
async def get_current_user(current_user: User = Depends(require_auth)):
    return current_user
