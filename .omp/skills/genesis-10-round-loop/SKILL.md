---
name: genesis-10-round-loop
description: Run a strict 10-round iterative optimization loop on Zaowu (smart-cell): optimize -> rebuild & deploy Docker -> soak-run live for 5 minutes -> collect real telemetry & diagnose new issues -> feed findings into the next round.
---

# 造物 · 10 轮实跑闭环优化 Skill (`genesis-10-round-loop`)

本 Skill 固化「**优化 → 重新部署 Docker → 真实运行 5 分钟观测 → 提炼新问题/新优化点 → 进入下一轮**」的严格 10 轮工程演进闭环。

## 触发参数（可选）
- `rounds`：总轮数，默认 **`10`** 轮。
- `soak_seconds`：每轮部署后在 Docker 内真实观测时长，默认 **`300`** 秒（5 分钟）。
- `focus`：可选的重点关注方向（如“真实工作产出质量”“性能与成本”“生态与符号推理”）；若未指定，则完全由每轮 5 分钟实跑暴露的真实证据驱动。

## 硬性铁律（每轮必须严格遵守）
1. **禁止一口气改完 10 件事假装 10 轮**：必须真正执行 **第 1 轮 → 部署 → 实跑 5 分钟观测 → 基于观测结果做第 2 轮 → … → 第 10 轮**。
2. **禁止脑补观测结果**：每轮部署后必须真正运行自带的 5 分钟实跑采集脚本：
   ```bash
   python3 .omp/skills/genesis-10-round-loop/scripts/observe_5m.py --round <k> --seconds 300
   ```
   调用 `bash` 时设置足够大的 `timeout`（如 `timeout=420`），等待完整 5 分钟采样结束（中途不要提前打断）。
3. **只读宿主机与卷保护红线**：绝不放宽 `/mnt/host_workspace:ro` 与 `/mnt/host_downloads:ro` 的只读约束；绝不泄露或提交 `.env` 密钥；**严禁执行 `docker compose down -v` 或删除 `smart_cell_state` 持久化卷**；每次构建前必须先过 `python3 scripts/verify_guardrails.py`。
4. **每轮留痕与进度播报**：每完成一轮（含 5 分钟实跑分析），使用 `out://` 向用户发送一份极简 5 行进度卡片（本轮改了什么、单测结果、5 分钟实跑关键指标与新发现、下一轮目标），让用户随时掌握长程优化节奏。
5. **UI 验证不发截图**：若该轮修改了 `smart_cell/static/dashboard.html`，必须用无头浏览器校验 DOM 与零报错，但**绝不向用户发送截图**。

## 单轮标准作业流程（SOP，对 `k = 1 .. N` 循环执行）

### 阶段 1 · 证据诊断与选题（第 `k` 轮）
- 若 `k == 1`：先运行一次 `--seconds 10 --round 0` 快速基线体检（或直接读取容器日志与 `/api/state`），找出当前最真实、最高杠杆的 1 个痛点。
- 若 `k >= 2`：严格从第 `k-1` 轮 **5 分钟实跑观测报告** 中的 `ANOMALIES`、`ERRORS`、`DELTAS` 选取下一轮优化目标（若上轮引入回归，本轮必须优先根治回归）。

### 阶段 2 · 精准实现与单测
- 聚焦 1 个明确主题（例如：消除某类高频 429/超时、降低某路径延迟、提升 `egglog` 产出质量、修复生态失衡、提升小时报告信噪比、拆解重构耦合模块等）。
- 修改对应源码，并补充能捕获真实回归的单元测试（禁止空壳/回声测试）。

### 阶段 3 · Docker 重新部署与回归验证
```bash
docker build -t smart-cell:sandbox . \
  && docker compose up -d --no-build smart-cell-ui \
  && sleep 2 \
  && docker compose exec -T -w /app smart-cell-ui python -m unittest <affected_test_files> -v
```
- 必须看到所跑测试全部 `OK` 且 `http://127.0.0.1:37429/api/state` 返回 `200`，才进入 5 分钟实跑观测。

### 阶段 4 · 5 分钟实跑观测与验收
```bash
python3 .omp/skills/genesis-10-round-loop/scripts/observe_5m.py --round <k> --seconds 300 --url http://127.0.0.1:37429
```
重点核验脚本输出的 8 项活体信号：
1. **稳定性**：容器无重启、`docker logs` 无 Python `Traceback` / 未捕获异常；
2. **响应与存储**：`/api/state` 冷/热延迟、SQLite 体积增长速率、`PRAGMA journal_mode=wal`；
3. **细胞健康与能量**：活细胞调用增量、报错数是否为 0、平均能量是否健康（防通胀/全灭）；
4. **感官与网络**：感官器官数与动态能量上限匹配度、新增有效采集 vs 429/超时报错增量；
5. **生态与金字塔**：`strict_monotonic` 是否保持 `True`、低/中/高阶生物量与活跃率；
6. **独占消费与原子收敛**：独占消费增量、跨体争抢拦截、唯一原子收敛度；
7. **`egglog` 符号大脑**：0-Token 产出增强数、滤噪数、失败域名退避数、交叉与化简增量；
8. **成本与真实产出**：5 分钟内 LLM 调用次数与费用、特权席位轮换、宿主机只读观测与报告产出状态。

### 阶段 5 · 记录本轮结论并播报 `out://`
- 将本轮实测数据与结论追加写入 `local://genesis_opt10_report.md`；
- 通过 `out://` 向用户推送简洁进度（本轮目标 / 实跑 5 分钟是否符合预期 / 发现的新优化点 / 下一轮计划）；
- 若 `k < rounds`，立刻进入第 `k+1` 轮。

## 全部 10 轮结束后的收尾
1. 跑全量回归：`docker compose exec -T -w /app smart-cell-ui python -m unittest discover -s /app/tests -v`；
2. 输出 **10 轮总对比表**（第 0 轮基线 vs 第 10 轮终态的关键指标、每轮改动与 5 分钟实跑验证结论）；
3. 若工作区有未提交改动，使用 `eval` 的 `commit` 命名空间（`commit.draft()` → `d.commit(...)`）做选择性提交，并报告提交 SHA。
