"""回归：确认回填（PUT /profile 整表覆盖）不得冲掉补评写入的 `portrait_absent`。

2026-11-21 用户实测：手动勾「暂时没有」并保存后，再点「确认回填」报缺维。
根因：前端组装的 resume_form 不含 portrait_absent，PUT 覆盖后声明丢失。
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_put_profile_preserves_declared_absent(client: TestClient, authed_user):
    headers = {"Authorization": client.headers["Authorization"]}
    first = client.put(
        "/api/v1/profile",
        json={
            "resume_form": {
                "six_dim_scores": {"成长潜力": 5.0},
                "portrait_absent": ["职业匹配度"],
            }
        },
        headers=headers,
    )
    assert first.status_code == 200, first.text

    # 模拟确认回填：表单里没有 portrait_absent 这个键
    second = client.put(
        "/api/v1/profile",
        json={"resume_form": {"six_dim_scores": {"成长潜力": 5.0}}},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["resume_form"]["portrait_absent"] == ["职业匹配度"]


def test_put_profile_can_clear_declared_absent_explicitly(client: TestClient, authed_user):
    headers = {"Authorization": client.headers["Authorization"]}
    client.put(
        "/api/v1/profile",
        json={"resume_form": {"portrait_absent": ["职业匹配度", "成长潜力"]}},
        headers=headers,
    )
    cleared = client.put(
        "/api/v1/profile",
        json={"resume_form": {"portrait_absent": []}},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["resume_form"]["portrait_absent"] == []
