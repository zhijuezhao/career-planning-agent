from __future__ import annotations

from app.core.dimensions.rubrics import SCALE_MAX
from app.core.resume_agent.schemas import TOP_DIMENSIONS


def build_radar_option(dimension_scoring: dict | None) -> dict:
    # 2026-10-25 十分制：量程必须跟着量表走（这里曾写死 5，导致 6–10 分的点画到
    # 网格外面：网格只到 5，多边形却到 7.9，看起来像"画歪了"）。
    indicators = [{"name": dim, "max": SCALE_MAX} for dim in TOP_DIMENSIONS]

    if dimension_scoring is None:
        return {
            "indicators": indicators,
            "values": [0] * len(TOP_DIMENSIONS),
            "total_score": 0,
        }

    dimensions = dimension_scoring.get("dimensions", {})
    values = []
    for dim in TOP_DIMENSIONS:
        dim_data = dimensions.get(dim) or {}
        score = dim_data.get("score")
        # 缺证据的维度是 null → 图上按 0 画（不是"给 0 分"，只是没有这个点）
        values.append(float(score) if isinstance(score, (int, float)) else 0.0)

    return {
        "indicators": indicators,
        "values": values,
        "total_score": dimension_scoring.get("total_dim_score", 0),
    }
