---
description: 启动造物 10 轮「优化 → 部署 Docker → 实跑 5 分钟观测 → 下一轮」闭环优化
argumentHint: "[rounds=10] [soak_seconds=300] [focus]"
---
请严格加载并执行 `skill://genesis-10-round-loop`（`.omp/skills/genesis-10-round-loop/SKILL.md`）定义的 **10 轮实跑闭环优化流程**。

附加参数：$ARGUMENTS

核心要求重申：
1. **逐轮串行推进**（默认 10 轮）：每轮完成代码优化与单测 → 重新构建并部署 Docker 容器 → 调用 `.omp/skills/genesis-10-round-loop/scripts/observe_5m.py --round <k> --seconds 300` **真实运行观测 5 分钟** → 根据 5 分钟实跑结果和暴露的新异常决定下一轮优化点；
2. 每轮结束用 `out://` 简明播报本轮改动、5 分钟实跑数据与下一轮计划；
3. 若涉及 UI 修改仅做无头浏览器 DOM 校验，不发截图；严格保持宿主机工作区与下载目录只读挂载安全；全部完成后汇总 10 轮对比表并用 `commit` 命名空间选择性提交。
