from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time
import uuid
from typing import Any


MAX_SIGNAL_DEPTH = 6


class Capability(str, Enum):
    PURE = "pure"
    READ_INBOX = "read_inbox"
    READ_DEV = "read_dev"
    HTTP_GET = "http_get"
    EMIT_USER_OUTPUT = "emit_user_output"


class CellStatus(str, Enum):
    ALIVE = "alive"
    APOPTOSED = "apoptosed"
    QUARANTINED = "quarantined"


class CellTier(str, Enum):
    SEED = "seed"
    CELL = "cell"      # L1: atomic single cell (env.* -> cell.*)
    TISSUE = "tissue"  # L2: composed tissue of cells (cell.* -> tissue.*)
    ORGAN = "organ"    # L3: high-level organ executing complex tasks (tissue.* -> user.*)


@dataclass(frozen=True)
class Signal:
    topic: str
    source: str
    payload: dict[str, Any]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)
    depth: int = 0
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "source": self.source,
            "payload": self.payload,
            "ts": self.ts,
            "depth": self.depth,
            "trace_id": self.trace_id,
        }

    def derive(self, topic: str, source: str, payload: dict[str, Any]) -> Signal:
        return Signal(
            topic=topic,
            source=source,
            payload=payload,
            depth=self.depth + 1,
            trace_id=self.trace_id,
        )


@dataclass
class CellRecord:
    cell_id: str
    name: str
    role: str
    kind: str  # "seed" | "differentiated"
    subscribes: list[str]
    emits: list[str]
    capabilities: list[str]
    tier: str = CellTier.CELL.value
    members: list[str] = field(default_factory=list)
    code_path: str | None = None
    parent_id: str | None = None
    generation: int = 0
    energy: float = 10.0
    immortal: bool = False
    status: str = CellStatus.ALIVE.value
    invocations: int = 0
    emit_count: int = 0
    error_count: int = 0
    positive_feedback: int = 0
    negative_feedback: int = 0
    age_ticks: int = 0
    spawn_tokens: int = 0
    avg_exec_ms: float = 0.0
    metabolic_rate: float = 0.35
    state_json: str = "{}"
    state_bytes: int = 0
    organism_id: str = "org_prime"
    atom_id: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    apoptosis_reason: str | None = None

    def niche_key(self) -> str:
        subs = ",".join(sorted(self.subscribes))
        return f"{self.tier}:{subs}"

    def error_rate(self) -> float:
        if self.invocations == 0:
            return 0.0
        return self.error_count / self.invocations


@dataclass
class UserOutput:
    output_id: str
    trace_id: str
    source_cell: str
    topic: str
    title: str
    body: str
    severity: str
    payload: dict[str, Any]
    ts: float = field(default_factory=time.time)


@dataclass(frozen=True)
class TokenUsage:
    driver: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "driver": self.driver,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "thinking_tokens": self.thinking_tokens,
            "cached_tokens": self.cached_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "status": self.status,
        }


@dataclass
class OrganismRecord:
    organism_id: str
    name: str
    species_code: str
    stem_goal: str
    parent_organism_id: str | None = None
    founder_cell_id: str | None = None
    founder_cell_name: str | None = None
    metabolic_bias: float = 1.0
    palette: list[str] = field(default_factory=lambda: ["#c084fc", "#2dd4bf", "#f59e0b"])
    mutation_reason: str = ""
    status: str = "alive"
    generation: int = 1
    offspring_count: int = 0
    traits: dict[str, Any] = field(default_factory=dict)
    extinct_reason: str | None = None
    extinct_at: float | None = None
    created_at: float = field(default_factory=time.time)


@dataclass
class SourceRecord:
    source_id: str
    kind: str  # "rss" | "http" | "inbox" | "log" | "repo" | "sys_metrics"
    name: str
    target: str
    enabled: bool = True
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "name": self.name,
            "target": self.target,
            "enabled": self.enabled,
            "created_at": self.created_at,
        }


@dataclass
class EvolutionAction:
    op: str  # "differentiate" | "mutate" | "rewire" | "apoptose" | "noop"
    rationale: str
    name: str | None = None
    role: str | None = None
    cell_id: str | None = None
    tier: str = CellTier.CELL.value
    members: list[str] = field(default_factory=list)
    subscribes: list[str] = field(default_factory=list)
    emits: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=lambda: [Capability.PURE.value])
    code: str | None = None
    smoke_tests: list[dict[str, Any]] = field(default_factory=list)
