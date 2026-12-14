from __future__ import annotations

import hashlib
import random
import time
from typing import Any

from .sensors import BaseSensor
from .types import Signal


INTENSITY_BATCH_SIZE: dict[str, int] = {
    "off": 0,
    "low": 2,
    "medium": 5,
    "high": 10,
}

# Rich, high-entropy realistic multi-modal environmental stimuli spanning ops, dev, security, tasks & research
_DEPLOY_SERVICES = [
    "inference-gateway",
    "vector-indexer",
    "checkout-api",
    "auth-edge",
    "scheduler-core",
    "billing-worker",
    "rag-retriever",
    "stream-router",
]

_LOG_PATTERNS = [
    ("ERROR", "connection pool exhausted (timeout=5000ms) on shard-{shard}"),
    ("CRITICAL", "OOM killer triggered in worker-{shard}: rss=3.9GB > limit"),
    ("ERROR", "TLS handshake failure against upstream partner-{shard}"),
    ("WARN", "p99 latency spiked to {lat}ms on /v2/infer (baseline 140ms)"),
    ("ERROR", "deadlock detected while acquiring lock on table_events_{shard}"),
    ("CRITICAL", "circuit breaker OPEN for dependency model-router-{shard}"),
    ("WARN", "retry storm detected: {lat} retries/min on queue-ingest-{shard}"),
]

_GIT_REPOS = [
    ("smart-cell-core", ["runtime.py", "metabolism.py", "sandbox.py", "bus.py"]),
    ("ai-agent-orchestrator", ["planner.py", "memory.py", "tool_router.py"]),
    ("edge-telemetry", ["collector.rs", "ringbuf.rs", "exporter.go"]),
    ("knowledge-graph", ["indexer.py", "ranker.py", "embeddings.py"]),
]

_INBOX_TASKS = [
    ("TODO: 核查 {svc} 生产错误率飙升根因并准备回滚方案", "ops_incident_{id}.md"),
    ("URGENT: 评估新发布的开源推理引擎在 {svc} 上的吞吐与成本收益", "arch_review_{id}.md"),
    ("ACTION: 修复 {svc} 内存泄漏并补充压测回归用例", "bug_triage_{id}.md"),
    ("TODO: 整理本周 AI Agent 安全隔离最佳实践与沙盒漏洞清单", "sec_brief_{id}.md"),
    ("URGENT: 客户反馈 {svc} 接口偶发 502，需排查连接池上限", "escalation_{id}.md"),
]

_SECURITY_EVENTS = [
    ("high", "异常 API Key 爆破探测", "检测到来自未知 ASN 的高频 401/403 请求针对 {svc} ({lat} req/min)"),
    ("critical", "依赖包供应链漏洞告警", "{svc} 引入的依赖库披露高危 RCE CVE-2026-{code}，需立即升级"),
    ("medium", "沙盒越权尝试拦截", "外部输入触发受限系统调用尝试，已被只读容器膜拦截 (trace={id})"),
    ("high", "异常出站流量激增", "{svc} 向非常用域名发起 {lat} 次未知连接尝试"),
]

_RESEARCH_SIGNALS = [
    ("稀疏注意力机制将长上下文推理显存降低 {pct}%", "arxiv.cs.CL", "architecture"),
    ("多智能体进化沙盒中自发涌现分工协作机制", "arxiv.cs.AI", "multi-agent"),
    ("低比特量化推理内核在 ARM64 上实现 {mult}x 吞吐提升", "arxiv.cs.LG", "systems"),
    ("基于代谢成本约束的神经网络稀疏剪枝新范式", "arxiv.cs.NE", "bio-inspired"),
    ("代码自演化系统的形式化安全验证框架发布", "arxiv.cs.SE", "safety"),
]


class EnvironmentStimulusSensor(BaseSensor):
    """Multi-modal environmental stimulus engine delivering configurable, high-entropy
    pressures across webhook, dev-log, git, inbox, and research sensory channels."""

    sensor_id = "env:stimulus"

    def __init__(
        self,
        intensity: str = "high",
        seed: int | None = None,
    ) -> None:
        self.intensity = intensity if intensity in INTENSITY_BATCH_SIZE else "high"
        self._rng = random.Random(seed)
        self._seq = 0
        self.last_poll_ts = 0.0
        self.emitted_total = 0

    def set_intensity(self, level: str) -> str:
        lvl = str(level or "").strip().lower()
        if lvl not in INTENSITY_BATCH_SIZE:
            raise ValueError("intensity_must_be_off_low_medium_or_high")
        self.intensity = lvl
        return self.intensity

    def _next_id(self) -> str:
        self._seq += 1
        raw = f"{time.time_ns()}-{self._seq}-{self._rng.randint(0, 999999)}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]

    def _make_one_signal(self, channel_idx: int) -> Signal:
        uid = self._next_id()
        svc = self._rng.choice(_DEPLOY_SERVICES)
        shard = self._rng.randint(1, 12)
        lat = self._rng.randint(320, 4800)
        code = self._rng.randint(1000, 9999)
        ch = channel_idx % 6

        if ch == 0:
            # Webhook deploy / canary incident
            sev = self._rng.choice(["medium", "high", "critical"])
            err_pct = round(self._rng.uniform(2.5, 18.0), 1)
            ver = f"v{self._rng.randint(1,4)}.{self._rng.randint(0,9)}.{self._rng.randint(0,19)}"
            return Signal(
                topic="env.webhook.deploy",
                source="env:webhook",
                payload={
                    "subtopic": "deploy",
                    "severity": sev,
                    "title": f"[{svc} {ver}] 灰度发布错误率升至 {err_pct}% (#{uid})",
                    "message": f"服务 {svc} 发布 {ver} 后 5xx={err_pct}%，p99={lat}ms，触发自动观测刺激",
                    "service": svc,
                    "version": ver,
                    "stimulus_id": uid,
                },
            )

        if ch == 1:
            # Webhook security event
            sev, title_t, msg_t = self._rng.choice(_SECURITY_EVENTS)
            return Signal(
                topic="env.webhook.security",
                source="env:webhook",
                payload={
                    "subtopic": "security",
                    "severity": sev,
                    "title": f"{title_t}: {svc} (#{uid})",
                    "message": msg_t.format(svc=svc, lat=lat, code=code, id=uid),
                    "service": svc,
                    "stimulus_id": uid,
                },
            )

        if ch == 2:
            # Dev log anomaly stream
            lvl, tpl = self._rng.choice(_LOG_PATTERNS)
            line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {lvl} [{svc}] {tpl.format(shard=shard, lat=lat)} ref={uid}"
            return Signal(
                topic="env.dev.log",
                source="env:dev_log",
                payload={
                    "path": f"/var/log/{svc}.log",
                    "service": svc,
                    "level": lvl,
                    "new_lines": [line],
                    "line_count": 1,
                    "stimulus_id": uid,
                },
            )

        if ch == 3:
            # Git repository activity
            repo, files = self._rng.choice(_GIT_REPOS)
            f = self._rng.choice(files)
            ins = self._rng.randint(8, 220)
            dels = self._rng.randint(2, 95)
            return Signal(
                topic="env.dev.git",
                source="env:dev_git",
                payload={
                    "repo": repo,
                    "branch": self._rng.choice(["main", "feat/evolution", "hotfix/memory"]),
                    "dirty": True,
                    "changed_files": [f"M {f}"],
                    "diff_stat": f" {f} | {ins + dels} {'+' * min(8, ins // 15)}{'-' * min(4, dels // 15)} (+{ins}/-{dels})",
                    "last_commit": f"{uid} refactor({repo}): tune {f} ({ins}+/{dels}-)",
                    "stimulus_id": uid,
                },
            )

        if ch == 4:
            # Inbox task / document drop
            tpl, fname_tpl = self._rng.choice(_INBOX_TASKS)
            content = tpl.format(svc=svc, id=uid)
            fname = fname_tpl.format(id=uid)
            return Signal(
                topic="env.inbox.file",
                source="env:inbox",
                payload={
                    "event": "created",
                    "name": fname,
                    "path": f"/mnt/inbox/{fname}",
                    "size": len(content.encode("utf-8")),
                    "content": content,
                    "stimulus_id": uid,
                },
            )

        # Research & frontier tech signal channel (new modality!)
        title_t, venue, domain = self._rng.choice(_RESEARCH_SIGNALS)
        pct = self._rng.randint(25, 78)
        mult = round(self._rng.uniform(1.6, 5.4), 1)
        title = title_t.format(pct=pct, mult=mult)
        return Signal(
            topic="env.research.signal",
            source=self.sensor_id,
            payload={
                "title": f"[{venue}] {title} (#{uid})",
                "venue": venue,
                "domain": domain,
                "summary": f"{title}，来源 {venue}，对多细胞低耗能演化与推理架构具有直接启发。",
                "impact_score": round(self._rng.uniform(0.65, 0.99), 2),
                "stimulus_id": uid,
            },
        )

    def generate_burst(self, count: int = 12) -> list[Signal]:
        """Generate an immediate multi-channel wave covering all 6 environmental modalities."""
        n = max(1, min(36, int(count)))
        start = self._seq
        out = [self._make_one_signal(start + i) for i in range(n)]
        self.last_poll_ts = time.time()
        self.emitted_total += len(out)
        return out

    def poll(self) -> list[Signal]:
        n = INTENSITY_BATCH_SIZE.get(self.intensity, 0)
        if n <= 0:
            return []
        return self.generate_burst(n)

    def status(self) -> dict[str, Any]:
        return {
            "intensity": self.intensity,
            "batch_size": INTENSITY_BATCH_SIZE.get(self.intensity, 0),
            "emitted_total": self.emitted_total,
            "last_poll_ts": self.last_poll_ts,
        }
