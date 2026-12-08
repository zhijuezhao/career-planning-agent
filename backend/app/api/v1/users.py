from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1._params import IDPath
from app.api.v1.auth import require_auth
from app.domain.models.user import User
from app.infrastructure.database import get_db
from app.schemas.user import UserResponse, UserUpdate

router = APIRouter()


# F1（S12）：原先这里的 GET ""（管理员列表）挂在学生命名空间，与管理端
# `/api/v1/admin/users` 重复且契约不一致；已移除，管理端统一走 admin 路由。
# /users/{user_id} 保留为「本人读写」自助接口。


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    if current_user.role != "admin" and current_user.id != user_id:
        raise HTTPException(status_code=403, detail="Permission denied")
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: IDPath,
    data: UserUpdate,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    # Only admin can update other users or change role
    if current_user.id != user_id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Permission denied")

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    update_data = data.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields to update")

    # role 与 status 都是「平台级状态」，仅 admin 可改。
    # 学生改 status=0 会把自己禁用，而 require_auth 对 status!=1 直接 403，
    # 导致连「改回 1」的请求也被拦下（自锁死闭环，2026-11-22 靶场 M-1）。
    for field in ("role", "status"):
        if field in update_data and current_user.role != "admin":
            raise HTTPException(status_code=403, detail=f"Only admin can change {field}")

    if "email" in update_data and update_data["email"] is not None:
        existing = await db.execute(
            select(User).where(User.email == update_data["email"], User.id != user_id)
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Email already registered")

    for field, value in update_data.items():
        setattr(user, field, value)

    await db.flush()
    await db.refresh(user)
    return user


@router.delete("/{user_id}", status_code=204)
async def delete_user(
    user_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    # 仅 admin 可删除用户（F3）：本人自删不可逆，学生注销走管理员流程。
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admin can delete users")

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    await db.delete(user)
    await db.flush()
