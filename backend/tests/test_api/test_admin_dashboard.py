
import pytest
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


class TestDashboardAPI:
    def test_overview(self, admin_token: str, client: TestClient):
        """Test dashboard overview endpoint."""
        resp = client.get(
            "/api/v1/admin/dashboard/overview",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "total_users" in data
        assert "total_resumes" in data
        assert "total_job_profiles" in data
        assert "total_matches" in data
        assert "total_reports" in data
        assert "total_chat_sessions" in data
        # S4: total_matches / total_reports 已由写死的 0 改为真实计数，
        # 并与 /snapshot-stats 的已匹配快照数交叉校验（防止再次写死）
        assert data["total_matches"] >= 0
        assert data["total_reports"] >= 0
        stats = client.get(
            "/api/v1/admin/dashboard/snapshot-stats",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert stats.status_code == 200
        assert data["total_matches"] == stats.json()["matched_snapshots"]

    def test_user_growth(self, admin_token: str, client: TestClient):
        """Test user growth endpoint."""
        resp = client.get(
            "/api/v1/admin/dashboard/user-growth",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)

    def test_job_categories(self, admin_token: str, client: TestClient):
        """Test job categories endpoint."""
        resp = client.get(
            "/api/v1/admin/dashboard/job-categories",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)

    def test_quality_distribution(self, admin_token: str, client: TestClient):
        """Test quality distribution endpoint."""
        resp = client.get(
            "/api/v1/admin/dashboard/quality-distribution",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)

    def test_snapshot_stats(self, admin_token: str, client: TestClient):
        """S4/D8: /snapshot-stats 取代原 /match-stats（匹配明细不再落表）。"""
        resp = client.get(
            "/api/v1/admin/dashboard/snapshot-stats",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {"total_snapshots", "matched_snapshots", "pending_snapshots"}
        assert data["total_snapshots"] == data["matched_snapshots"] + data["pending_snapshots"]
        assert data["total_snapshots"] >= 0

    def test_match_stats_removed(self, admin_token: str, client: TestClient):
        """原 /match-stats 已按 D8 删除 -> 404（不是 501）。"""
        resp = client.get(
            "/api/v1/admin/dashboard/match-stats",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 404

    def test_system_health(self, admin_token: str, client: TestClient):
        """Test system health endpoint."""
        resp = client.get(
            "/api/v1/admin/dashboard/system-health",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["database"] == "healthy"
        # S4: 改为读 app.state.scheduler（旧实现现场 new 且无公开 running 属性 -> 恒 unknown）
        assert data["scheduler"] in {"running", "stopped", "not_initialized"}
        assert "llm_gateway" in data


class TestImportOverviewP16:
    """P1-6：仪表盘「导入任务状态」卡片的数据源。"""

    def test_fields_and_internal_consistency(self, admin_token: str, client: TestClient):
        resp = client.get(
            "/api/v1/admin/dashboard/import-overview",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {
            "total_jobs",
            "pending",
            "processing",
            "awaiting_confirmation",
            "completed",
            "failed",
            "total_rows",
            "success_rows",
            "error_rows",
            "last_import_at",
        }
        # 分组之和必须等于总数（#32：`awaiting_confirmation` 曾漏掉，导致总数比明细多 1）
        assert data["total_jobs"] == (
            data["pending"]
            + data["processing"]
            + data["awaiting_confirmation"]
            + data["completed"]
            + data["failed"]
        )
        for key in ("total_rows", "success_rows", "error_rows"):
            assert data[key] >= 0

    def test_buckets_cover_every_status(self):
        """**结构性防线**（#32）：接口的分桶字段必须覆盖 `IMPORT_STATUSES` 的每一个状态。

        这条不碰数据库，纯静态对照。以后若有新状态只加进模型却没加进 schema，
        这里会立刻红 —— 而不是等到管理端出现"总数 25、明细 24"才被发现。
        """
        from app.domain.models.import_job import IMPORT_STATUSES
        from app.schemas.admin import ImportOverview

        fields = set(ImportOverview.model_fields)
        missing = [status for status in IMPORT_STATUSES if status not in fields]
        assert missing == [], f"ImportOverview 缺少状态分桶：{missing}（总数会与明细对不上）"

    def test_awaiting_confirmation_is_counted(self, admin_token: str, client: TestClient):
        """#32 的**真实回归**：库里存在切片闸门任务时，总数仍等于各桶之和。

        这正是当初暴露的场景 —— 旧实现把它算进 `total_jobs` 却不给桶，
        于是管理端"总计比明细多 1"，而且只在第二次跑全量时才崩（隐蔽）。
        """
        import asyncio
        import time

        from app.domain.models.import_job import (
            IMPORT_STATUS_AWAITING_CONFIRMATION,
            DataImportJob,
        )
        from app.infrastructure.database import async_session_factory

        marker = f"b32_{int(time.time() * 1000)}.csv"

        async def _seed() -> int:
            async with async_session_factory() as session:
                job = DataImportJob(
                    file_name=marker,
                    file_size=10,
                    status=IMPORT_STATUS_AWAITING_CONFIRMATION,
                    total_rows=5,
                )
                session.add(job)
                await session.commit()
                return job.id

        async def _drop(job_id: int) -> None:
            async with async_session_factory() as session:
                row = await session.get(DataImportJob, job_id)
                if row is not None:
                    await session.delete(row)
                    await session.commit()

        job_id = asyncio.run(_seed())
        try:
            data = client.get(
                "/api/v1/admin/dashboard/import-overview",
                headers={"Authorization": f"Bearer {admin_token}"},
            ).json()

            assert data["awaiting_confirmation"] >= 1
            assert data["total_jobs"] == (
                data["pending"]
                + data["processing"]
                + data["awaiting_confirmation"]
                + data["completed"]
                + data["failed"]
            )
        finally:
            asyncio.run(_drop(job_id))


    def test_total_jobs_matches_import_list(self, admin_token: str, client: TestClient):
        """与导入列表的 total 交叉校验（防止统计口径漂移）。"""
        overview = client.get(
            "/api/v1/admin/dashboard/import-overview",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).json()
        listing = client.get(
            "/api/v1/admin/import?limit=1",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).json()
        assert overview["total_jobs"] == listing["total"]
