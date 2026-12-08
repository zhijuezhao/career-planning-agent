"""缺维闸门 + 补充接口的 **API 级**测试（Step 13，2026-10-26）。

纯函数判定在 `tests/test_core/test_portrait_gate.py`，这里钉接口契约：

1. 草稿可存：`PUT /profile` 只写不拦（用户可能只填一半就去干别的）；
2. 全缺 → 快照 422，`blank=True`，文案要提"扫描件"（引导重传而不是手工填六维）；
3. 单维缺 → 快照 422，`missing` 精确到那一维；
4. `GET /resume/{id}/portrait-gaps` 的结构（每个缺维下发 layer/hint/fields + 勾选文案）；
5. 勾「暂时没有」是有效回答：**不调模型**、可入库、快照放行；
6. 填内容只重评**缺失维**：已有分数一字不动（方案 B），响应 `rescored` 只含被重评维。

数据构造直接插 `resumes` 行（不跑上传链路）：上传会调解析 LLM，而本文件的关注点是
"给定解析结果之后的闸门与补充"，插行更快也更可控。
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.domain.models.resume import Resume
from app.infrastructure.database import async_session_factory
from fastapi.testclient import TestClient

_ALL = list(DIMENSION_ORDER)
_MISSING_ONE = _ALL[-1]  # 基础资质条件


# ── 数据构造 ──────────────────────────────────────────────────────────────────


async def _insert_resume(user_id: int, parsed_data: dict) -> int:
    async with async_session_factory() as session:
        resume = Resume(
            user_id=user_id,
            file_name="gaps_fixture.pdf",
            file_path="/tmp/gaps_fixture.pdf",
            file_size=1,
            content_hash=f"gaps{time.time_ns()}",
            status="parsed",
            parsed_data=parsed_data,
        )
        session.add(resume)
        await session.commit()
        await session.refresh(resume)
        return resume.id


def _scoring(dims: list[str], score: float = 6.0) -> dict:
    """六维评分结构（只给 `dims` 里的维度下分）。"""
    return {
        "profile_type": "candidate",
        "dimensions": {dim: {"score": score, "sub_dimensions": {}} for dim in dims},
    }


def _new_student(client: TestClient) -> SimpleNamespace:
    """注册+登录一个全新用户，返回 (id, Bearer 头)。每个用例独立，避免互相污染。"""
    uname = f"gaps_{int(time.time() * 1000)}_{time.perf_counter_ns() % 100000}"
    reg = client.post(
        "/api/v1/auth/register",
        json={"username": uname, "password": "testpass123456"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"username": uname, "password": "testpass123456"},
    )
    assert login.status_code == 200, login.text
    return SimpleNamespace(
        id=reg.json()["id"],
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )


def _create_resume(student: SimpleNamespace, dims: list[str]) -> int:
    parsed = {"dimension_scoring": _scoring(dims)} if dims else {}
    return asyncio.run(_insert_resume(student.id, parsed))


def _put_profile(client: TestClient, student: SimpleNamespace, form: dict) -> None:
    resp = client.put("/api/v1/profile", json={"resume_form": form}, headers=student.headers)
    assert resp.status_code == 200, resp.text


def _read_supplement(resume_id: int) -> dict:
    """读 `resumes.supplement_json`（补充审计记录）。"""

    async def _read() -> dict:
        from sqlalchemy import select

        async with async_session_factory() as session:
            row = (
                await session.execute(select(Resume).where(Resume.id == resume_id))
            ).scalar_one()
            return row.supplement_json or {}

    return asyncio.run(_read())


# ── 1. 草稿可存 ───────────────────────────────────────────────────────────────


def test_partial_form_is_saved_as_draft(client: TestClient):
    """`PUT /profile` 是草稿箱：只填一维也能存，闸门不在这里。"""
    student = _new_student(client)
    draft = {"basic": {"name": "张三"}, "six_dim_scores": {_ALL[0]: 6.5}}

    _put_profile(client, student, draft)

    got = client.get("/api/v1/profile", headers=student.headers)
    assert got.status_code == 200
    assert got.json()["resume_form"] == draft


# ── 2/3. 快照闸门 ─────────────────────────────────────────────────────────────


def test_snapshot_rejected_when_all_blank(client: TestClient):
    """六维全空 → 422 `PORTRAIT_INCOMPLETE` + `blank=True` + 扫描件文案。"""
    student = _new_student(client)
    _put_profile(client, student, {"basic": {"name": "张三"}})

    resp = client.post("/api/v1/profile/snapshot", headers=student.headers)

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "PORTRAIT_INCOMPLETE"
    assert detail["blank"] is True
    assert detail["missing"] == _ALL
    assert "扫描件" in detail["message"]
    # blank 的语义是"没有分"，不是"缺很多维"：引导重传而不是逐个手工填
    assert detail["scored"] == {}
    assert detail["declared_absent"] == []


def test_snapshot_rejected_when_one_dimension_missing(client: TestClient):
    """五维有分、一维缺 → 422，`missing` 精确到那一维、`blank=False`。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    _put_profile(
        client, student, {"six_dim_scores": {dim: 6.0 for dim in scored}}
    )

    resp = client.post("/api/v1/profile/snapshot", headers=student.headers)

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["blank"] is False
    assert detail["missing"] == [_MISSING_ONE]
    assert _MISSING_ONE in detail["message"]
    assert detail["scored"] == {dim: 6.0 for dim in scored}


def test_snapshot_allowed_after_declaring_absent(client: TestClient):
    """「暂时没有」是有效回答：声明后快照放行（该维匹配时不参与）。"""
    student = _new_student(client)
    _put_profile(
        client,
        student,
        {"six_dim_scores": {}, "portrait_absent": _ALL},
    )

    resp = client.post("/api/v1/profile/snapshot", headers=student.headers)

    assert resp.status_code == 200, resp.text
    assert resp.json()["task_id"]


# ── 4. gaps 结构 ──────────────────────────────────────────────────────────────


def test_portrait_gaps_structure(client: TestClient):
    """`portrait-gaps` 要能直接驱动前端表单：每维给 layer/hint/fields + 勾选文案。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)

    resp = client.get(f"/api/v1/resume/{resume_id}/portrait-gaps", headers=student.headers)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["resume_id"] == resume_id
    assert data["complete"] is False
    assert data["blank"] is False
    assert data["scored"] == {dim: 6.0 for dim in scored}
    assert [gap["dimension"] for gap in data["missing"]] == [_MISSING_ONE]
    assert data["rubric_version"]

    gap = data["missing"][0]
    assert gap["layer"]
    assert gap["hint"]
    assert gap["declared_absent_label"]
    assert gap["fields"], "缺维必须下发要填的字段，否则前端无从渲染"
    for field in gap["fields"]:
        assert {"key", "label", "widget"} <= set(field)


def test_portrait_gaps_blank_resume(client: TestClient):
    """完全没解析出东西 → `blank=True`，前端据此引导重传（而不是让用户填六维）。"""
    student = _new_student(client)
    resume_id = _create_resume(student, [])

    data = client.get(
        f"/api/v1/resume/{resume_id}/portrait-gaps", headers=student.headers
    ).json()

    assert data["blank"] is True
    assert data["complete"] is False
    assert [gap["dimension"] for gap in data["missing"]] == _ALL


def test_portrait_gaps_of_other_user_is_404(client: TestClient):
    """越权：别人的简历不能看缺维（否则能推断他人画像）。"""
    owner = _new_student(client)
    intruder = _new_student(client)
    resume_id = _create_resume(owner, [])

    resp = client.get(
        f"/api/v1/resume/{resume_id}/portrait-gaps", headers=intruder.headers
    )
    assert resp.status_code == 404


# ── 5. 「暂时没有」不调模型 ──────────────────────────────────────────────────


def test_declared_absent_does_not_call_model(client: TestClient):
    """勾「暂时没有」= 枚举声明，零 LLM 调用；声明落进表单草稿，gaps 变完整。"""
    student = _new_student(client)
    resume_id = _create_resume(student, [])

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(side_effect=AssertionError("声明『暂时没有』不该调模型")),
    ) as mocked:
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={"items": {}, "declared_absent": _ALL},
            headers=student.headers,
        )
        assert resp.status_code == 200, resp.text
        mocked.assert_not_awaited()

    data = resp.json()
    assert data["complete"] is True
    assert data["missing"] == []
    assert data["rescored"] == []
    assert sorted(data["declared_absent"]) == sorted(_ALL)

    # 声明存进表单（草稿），快照闸门据此认为该维已处理
    form = client.get("/api/v1/profile", headers=student.headers).json()["resume_form"]
    assert sorted(form["portrait_absent"]) == sorted(_ALL)

    r = client.post("/api/v1/profile/snapshot", headers=student.headers)
    assert r.status_code == 200, r.text


# ── 6. 填内容只重评缺失维（方案 B）────────────────────────────────────────────


def test_supplement_rescores_only_the_given_dimension(client: TestClient):
    """已有五维分数一动不动，只把用户补的那一维重评后写回。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)

    fake_rescore = AsyncMock(
        return_value={_MISSING_ONE: {"score": 7.2, "sub_dimensions": {"学历": 7.2}}}
    )
    with patch("app.api.v1.resume.rescore_dimensions", new=fake_rescore):
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={
                "items": {
                    _MISSING_ONE: {
                        "education": {"school": "某大学", "degree": "本科", "major": "计算机"}
                    }
                }
            },
            headers=student.headers,
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["rescored"] == [_MISSING_ONE]
    assert data["complete"] is True
    assert data["missing"] == []

    dims = data["dimension_scoring"]["dimensions"]
    assert dims[_MISSING_ONE]["score"] == 7.2
    # 方案 B：其它维原值不变
    assert all(dims[dim]["score"] == 6.0 for dim in scored)

    # 只把缺的那一维交给模型（token 与"别顺手改已有分"都靠这个保证）
    fake_rescore.assert_awaited_once()
    assert fake_rescore.await_args.args[0] == [_MISSING_ONE]


def test_supplement_is_recorded_for_audit(client: TestClient):
    """每一轮补充都留痕（填了什么 / 重评前后分数），便于复盘模型判分。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(return_value={_MISSING_ONE: {"score": 7.0, "sub_dimensions": {}}}),
    ):
        client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={"items": {_MISSING_ONE: {"certificates": ["CET-6"]}}},
            headers=student.headers,
        )

    # 用户填的内容**不进 `parsed_data`**（那是模型原始输出），只留在 `supplement_json`
    detail = client.get(f"/api/v1/resume/{resume_id}", headers=student.headers).json()
    assert "supplement_json" not in detail["parsed_data"]

    history = _read_supplement(resume_id)
    assert len(history["rounds"]) == 1
    record = history["rounds"][0]
    assert record["items"] == {_MISSING_ONE: {"certificates": ["CET-6"]}}
    assert record["rescored"] == [_MISSING_ONE]
    assert record["scores_before"] == {dim: 6.0 for dim in scored}
    assert record["scores_after"][_MISSING_ONE] == 7.0


def test_supplement_keeps_dimension_missing_when_model_says_no_evidence(
    client: TestClient,
):
    """模型说"没证据"（返回 None）→ 该维仍是 missing，绝不落假分数；用户可再选暂时没有。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(return_value={_MISSING_ONE: None}),
    ):
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={"items": {_MISSING_ONE: {"certificates": ["CET-6"]}}},
            headers=student.headers,
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["rescored"] == []
    assert [gap["dimension"] for gap in data["missing"]] == [_MISSING_ONE]
    assert data["complete"] is False
    assert data["dimension_scoring"]["dimensions"][_MISSING_ONE]["score"] is None


@pytest.mark.parametrize("dim", _ALL)
def test_every_dimension_can_be_supplemented(client: TestClient, dim: str):
    """六维里任何一维都可能缺，补充链路不能只对某一维生效。"""
    student = _new_student(client)
    scored = [d for d in _ALL if d != dim]
    resume_id = _create_resume(student, scored)

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(return_value={dim: {"score": 7.5, "sub_dimensions": {}}}),
    ):
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={"items": {dim: {"tags": ["示例"]}}},
            headers=student.headers,
        )

    assert resp.status_code == 200, resp.text
    assert resp.json()["rescored"] == [dim]
    assert resp.json()["complete"] is True


# ── 审计 J：LLM 故障不能吞掉用户输入 ─────────────────────────────────────────


def test_supplement_degrades_when_llm_fails(client: TestClient):
    """网关抖动 → 200 + warning，用户填的内容已留痕，该维仍缺可重试（不是 500）。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)
    payload = {_MISSING_ONE: {"certificates": ["CET-6"], "languages": ["英语六级"]}}

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(side_effect=RuntimeError("gateway timeout")),
    ):
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={"items": payload},
            headers=student.headers,
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["warning"], "降级时必须告诉前端'内容已保存但没评上'"
    assert data["rescored"] == []
    assert [gap["dimension"] for gap in data["missing"]] == [_MISSING_ONE]
    assert data["complete"] is False

    # 用户输入没有丢：进审计记录，前端可原样回填/重试
    rounds = _read_supplement(resume_id)["rounds"]
    assert rounds[-1]["items"] == payload
    assert rounds[-1]["warning"]


# ── 审计 K：同维"既填了内容又勾了暂时没有" → 内容优先 ────────────────────────


def test_declared_absent_ignored_for_rescored_dimension(client: TestClient):
    """同一维既给内容又勾"没有"：忽略声明（否则库里同时有分和"没有"，自相矛盾）。"""
    student = _new_student(client)
    scored = [dim for dim in _ALL if dim != _MISSING_ONE]
    resume_id = _create_resume(student, scored)

    with patch(
        "app.api.v1.resume.rescore_dimensions",
        new=AsyncMock(return_value={_MISSING_ONE: {"score": 7.4, "sub_dimensions": {}}}),
    ):
        resp = client.post(
            f"/api/v1/resume/{resume_id}/supplement",
            json={
                "items": {_MISSING_ONE: {"certificates": ["CET-6"]}},
                "declared_absent": [_MISSING_ONE],
            },
            headers=student.headers,
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["rescored"] == [_MISSING_ONE]
    assert data["ignored_declared_absent"] == [_MISSING_ONE]
    assert _MISSING_ONE not in data["declared_absent"]
    assert data["complete"] is True

    form = client.get("/api/v1/profile", headers=student.headers).json()["resume_form"]
    assert _MISSING_ONE not in (form.get("portrait_absent") or [])

    rounds = _read_supplement(resume_id)["rounds"]
    assert rounds[-1]["ignored_declared_absent"] == [_MISSING_ONE]
    assert rounds[-1]["declared_absent"] == []


def test_declared_absent_still_works_for_untouched_dimensions(client: TestClient):
    """没填内容的缺维照常收"暂时没有" —— K 的忽略只针对本轮被重评的维。"""
    student = _new_student(client)
    resume_id = _create_resume(student, [])

    resp = client.post(
        f"/api/v1/resume/{resume_id}/supplement",
        json={"declared_absent": [_ALL[0], _ALL[1]]},
        headers=student.headers,
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert sorted(data["declared_absent"]) == sorted([_ALL[0], _ALL[1]])
    assert data["ignored_declared_absent"] == []
    assert [gap["dimension"] for gap in data["missing"]] == _ALL[2:]
