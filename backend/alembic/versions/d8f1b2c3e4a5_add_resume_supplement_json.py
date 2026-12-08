"""简历补充记录列（Step 13，2026-10-26）

Revision ID: d8f1b2c3e4a5
Revises: c7e9a1b3d5f7

六维缺证据时，用户要在解析页的补充面板里填内容（不是自评分数）。这些补充：
1. 要能合并回 `parsed_data` 参与单维重评；
2. 要**可审计** —— 谁在哪一轮填了什么、重评前后分数怎么变，出问题时能复盘；
3. 不能混进 `parsed_data`（那是**模型输出**的原始记录，混进去以后就无法区分
   "模型抽的"和"用户填的"）。

所以单独一列 `resumes.supplement_json`，形状：
```json
{"rounds": [{"at": "2026-10-26T01:02:03", "items": {...},
             "declared_absent": [...], "rescored": [...],
             "scores_before": {...}, "scores_after": {...}}]}
```
`nullable` —— 老简历没有补充记录是正常状态。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d8f1b2c3e4a5"
down_revision = "c7e9a1b3d5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "resumes",
        sa.Column("supplement_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("resumes", "supplement_json")
