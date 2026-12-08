# 测试数据清理与 ID 重排（开发库）

## 规则

1. 每次跑完测试（至少每个阶段验收结束）先汇总测试结果，再执行本清理。
2. 清理后数据库里只保留真实管理员 `s7admin` 及其业务数据；测试用户、测试岗位、测试导入记录全部删除。
3. 所有整数主键表按 id 重排为 **1..N 连续**，外键同步更新，序列重置；下一次新增从 N+1 开始，不出现空洞。
4. 清理前先备份（见下），不要在生产库执行。

## 一键清理

```powershell
cd D:\code\Qoder\student job agent\backend
D:\python\python.exe scripts\cleanup_test_data.py
```

脚本 `scripts/cleanup_test_data.py` 会：

- 删除除 `s7admin` 外的所有用户，以及其 chat / resume / snapshot / report / match / task 记录；
- 删除标题命中测试模式的岗位（`测试%`、`ensjobs`、末尾 10 位以上时间戳）及对应 embedding、孤儿公司；
- 删除 title/company 末尾带 10 位以上时间戳的 `job_raw_data` 测试行；
- 清空开发库的 `data_import_jobs`（该库导入任务均来自测试）；
- 对每张单列整数主键 `id` 表：按原 id 顺序重排为 1..N，同步所有外键，`setval` 到 N；`student_profiles`（主键 user_id）随 users 一起重排；
- 最后逐表校验 `min(id)=1` 且 `max(id)=count(*)`。

## 清理前备份

```powershell
docker exec -e PGPASSWORD=postgres career_postgres pg_dump -U postgres -d career_planning -Fc -f /tmp/career_before_cleanup.dump
docker cp career_postgres:/tmp/career_before_cleanup.dump backend/scripts/_backup/career_before_cleanup.dump
```

## 2026-12-05 首次执行结果

| 表 | 清理前 | 清理后 |
|---|---:|---:|
| users | 9 | 1（仅 s7admin，id=1） |
| job_profiles | 107 | 83（id 1..83） |
| job_raw_data | 380 | 365（id 1..365） |
| companies | 256 | 241（id 1..241） |
| job_company_links | 294 | 294（id 1..294） |
| job_match_embeddings | 107 | 83（id 1..83） |
| job_match_records | 88 | 88（id 1..88） |
| profile_snapshots | 8 | 8（id 1..8） |
| report_records | 8 | 8（id 1..8） |
| resumes | 9 | 9（id 1..9） |
| data_import_jobs | 599 | 0 |

外键完整性校验：snapshot/report/record/link/embedding/task 的孤儿数全部为 0。
`GET /auth/me` 返回 `id=1`，报告列表 id 为 1..8，前端链路正常。

## 注意

- 清理脚本面向本机开发库；`s7admin` 的历史快照/报告/简历会保留，`snapshot_tasks` 中属于 s7admin 的任务也保留。
- 若未来真实岗位标题也以长数字结尾，会误中测试模式；新增测试数据请沿用 `测试*` / `*_<时间戳>` 命名。
- 若只想清测试数据但保留原 id，不要用本脚本；目前没有提供该模式。
