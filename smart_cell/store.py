from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .types import (
    CellRecord,
    CellStatus,
    CellTier,
    OrganismRecord,
    Signal,
    SourceRecord,
    UserOutput,
)


SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    source TEXT NOT NULL,
    payload TEXT NOT NULL,
    depth INTEGER NOT NULL,
    handled_by TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signals_topic_ts ON signals(topic, ts);
CREATE INDEX IF NOT EXISTS idx_signals_trace ON signals(trace_id);

CREATE TABLE IF NOT EXISTS cells (
    cell_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    kind TEXT NOT NULL,
    tier TEXT NOT NULL DEFAULT 'cell',
    members TEXT NOT NULL DEFAULT '[]',
    subscribes TEXT NOT NULL,
    emits TEXT NOT NULL,
    capabilities TEXT NOT NULL,
    code_path TEXT,
    parent_id TEXT,
    generation INTEGER NOT NULL,
    energy REAL NOT NULL,
    immortal INTEGER NOT NULL,
    status TEXT NOT NULL,
    invocations INTEGER NOT NULL,
    emit_count INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    positive_feedback INTEGER NOT NULL,
    negative_feedback INTEGER NOT NULL,
    age_ticks INTEGER NOT NULL,
    spawn_tokens INTEGER NOT NULL DEFAULT 0,
    avg_exec_ms REAL NOT NULL DEFAULT 0.0,
    metabolic_rate REAL NOT NULL DEFAULT 0.35,
    state_json TEXT NOT NULL DEFAULT '{}',
    state_bytes INTEGER NOT NULL DEFAULT 0,
    organism_id TEXT NOT NULL DEFAULT 'org_prime',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    apoptosis_reason TEXT
);

CREATE TABLE IF NOT EXISTS organisms (
    organism_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    species_code TEXT NOT NULL,
    stem_goal TEXT NOT NULL,
    parent_organism_id TEXT,
    founder_cell_id TEXT,
    founder_cell_name TEXT,
    metabolic_bias REAL NOT NULL DEFAULT 1.0,
    palette TEXT NOT NULL DEFAULT '["#c084fc","#2dd4bf","#f59e0b"]',
    mutation_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'alive',
    generation INTEGER NOT NULL DEFAULT 1,
    offspring_count INTEGER NOT NULL DEFAULT 0,
    traits TEXT NOT NULL DEFAULT '{}',
    extinct_reason TEXT,
    extinct_at REAL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS organism_relations (
    id TEXT PRIMARY KEY,
    org_a TEXT NOT NULL,
    org_b TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    strength REAL NOT NULL DEFAULT 0.5,
    shared_topics TEXT NOT NULL DEFAULT '[]',
    benefit_note TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS organism_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    actor_org_id TEXT NOT NULL,
    target_org_id TEXT,
    summary TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_org_events_ts ON organism_events(ts);

CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    assigned_org_ids TEXT NOT NULL DEFAULT '[]',
    used_exocortex INTEGER NOT NULL DEFAULT 0,
    exocortex_driver TEXT NOT NULL DEFAULT 'colony',
    result_summary TEXT NOT NULL DEFAULT '',
    deliverable_path TEXT NOT NULL DEFAULT '',
    human_rating INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL,
    completed_at REAL
);

CREATE INDEX IF NOT EXISTS idx_missions_ts ON missions(created_at);

CREATE TABLE IF NOT EXISTS sensory_organs (
    organ_id TEXT PRIMARY KEY,
    organism_id TEXT NOT NULL,
    modality TEXT NOT NULL,
    name_zh TEXT NOT NULL,
    name_en TEXT NOT NULL,
    organ_level INTEGER NOT NULL DEFAULT 1,
    sensitivity REAL NOT NULL DEFAULT 0.45,
    selectivity REAL NOT NULL DEFAULT 0.35,
    harvest_total INTEGER NOT NULL DEFAULT 0,
    error_total INTEGER NOT NULL DEFAULT 0,
    discovered_sources TEXT NOT NULL DEFAULT '[]',
    pruned_sources TEXT NOT NULL DEFAULT '[]',
    optimization_log TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sensory_org ON sensory_organs(organism_id, status);

CREATE TABLE IF NOT EXISTS energy_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cell_id TEXT NOT NULL,
    delta REAL NOT NULL,
    energy_after REAL NOT NULL,
    reason TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ledger_cell_ts ON energy_ledger(cell_id, ts);

CREATE TABLE IF NOT EXISTS lineage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    op TEXT NOT NULL,
    cell_id TEXT NOT NULL,
    parent_id TEXT,
    generation INTEGER NOT NULL,
    rationale TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS outputs (
    output_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    source_cell TEXT NOT NULL,
    topic TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    severity TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    output_id TEXT NOT NULL,
    score INTEGER NOT NULL,
    note TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tick INTEGER NOT NULL,
    driver TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    thinking_tokens INTEGER NOT NULL,
    cached_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL,
    latency_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_ts ON llm_usage(ts);

CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    target TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_entries (
    sensor_id TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    seen_at REAL NOT NULL,
    PRIMARY KEY (sensor_id, entry_key)
);

CREATE TABLE IF NOT EXISTS foraging_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    cell_id TEXT,
    cell_name TEXT,
    tier TEXT,
    from_dim TEXT NOT NULL,
    to_dim TEXT NOT NULL,
    nutrient_gain REAL NOT NULL DEFAULT 0.0,
    drive_score REAL NOT NULL DEFAULT 0.0,
    rationale TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_foraging_ts ON foraging_events(ts);

CREATE TABLE IF NOT EXISTS organism_explorations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level INTEGER NOT NULL,
    stage TEXT NOT NULL,
    action_type TEXT NOT NULL,
    query TEXT NOT NULL DEFAULT '',
    target_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    signals_emitted INTEGER NOT NULL DEFAULT 0,
    feeds_discovered INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_org_explore_ts ON organism_explorations(ts);

CREATE TABLE IF NOT EXISTS permission_requests (
    id TEXT PRIMARY KEY,
    permission_key TEXT NOT NULL,
    title TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    rationale TEXT NOT NULL,
    proposed_scope TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    decided_at REAL
);

CREATE INDEX IF NOT EXISTS idx_perm_req_status ON permission_requests(status, created_at);

CREATE TABLE IF NOT EXISTS organism_actions (
    id TEXT PRIMARY KEY,
    permission_key TEXT NOT NULL,
    action_type TEXT NOT NULL,
    target TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT '',
    bytes_written INTEGER NOT NULL DEFAULT 0,
    details TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_org_actions_ts ON organism_actions(ts);

CREATE TABLE IF NOT EXISTS consumed_resources (
    resource_uid TEXT PRIMARY KEY,
    consumed_by_org TEXT NOT NULL,
    consumed_by_cell TEXT NOT NULL,
    signal_id TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL,
    consumed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_consumed_ts ON consumed_resources(consumed_at);

CREATE TABLE IF NOT EXISTS functional_atoms (
    atom_id TEXT PRIMARY KEY,
    tier TEXT NOT NULL,
    signature_key TEXT NOT NULL,
    ast_hash TEXT NOT NULL,
    canonical_atom_id TEXT NOT NULL,
    source_code TEXT NOT NULL,
    sample_cell_id TEXT NOT NULL,
    member_count INTEGER NOT NULL DEFAULT 1,
    avg_fitness REAL NOT NULL DEFAULT 0.0,
    avg_exec_ms REAL NOT NULL DEFAULT 0.0,
    convergence_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_atoms_sig ON functional_atoms(signature_key, status);

CREATE TABLE IF NOT EXISTS verification_runs (
    id TEXT PRIMARY KEY,
    organism_id TEXT NOT NULL,
    organism_name TEXT NOT NULL,
    backend TEXT NOT NULL,
    output_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    summary TEXT NOT NULL,
    score REAL NOT NULL,
    verdict_zh TEXT NOT NULL,
    hint_zh TEXT NOT NULL DEFAULT '',
    reward_delta REAL NOT NULL DEFAULT 0.0,
    granted_privilege INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verif_ts ON verification_runs(ts);

CREATE TABLE IF NOT EXISTS symbolic_knowledge (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    organism_id TEXT NOT NULL DEFAULT '',
    expr TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'egglog',
    hits INTEGER NOT NULL DEFAULT 0,
    ts REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sym_kind ON symbolic_knowledge(kind, ts);
"""


class StateStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            # High-throughput concurrent SQLite tuning: WAL mode + NORMAL sync + 16MB page cache
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.execute("PRAGMA temp_store=MEMORY")
            self.conn.execute("PRAGMA cache_size=-16000")
            self.conn.executescript(SCHEMA)
            self._migrate_schema()
            self._ensure_perf_indexes()
            self.conn.commit()

    def _ensure_perf_indexes(self) -> None:
        """Create composite & covering indexes for every hot query and pruning path."""
        idx_stmts = (
            "CREATE INDEX IF NOT EXISTS idx_signals_ts ON signals(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_signals_topic_ts ON signals(topic, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_signals_trace_depth ON signals(trace_id, depth, ts)",
            "CREATE INDEX IF NOT EXISTS idx_cells_status_updated ON cells(status, updated_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_cells_org_status ON cells(organism_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_outputs_ts ON outputs(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_outputs_topic_title_ts ON outputs(topic, title, ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_seen_entries_ts ON seen_entries(seen_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_lineage_ts ON lineage(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_lineage_status_op_id ON lineage(status, op, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_sensory_status_updated ON sensory_organs(status, updated_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_org_events_ts_desc ON organism_events(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_energy_ledger_cell_ts ON energy_ledger(cell_id, ts DESC)",
        )
        for sql in idx_stmts:
            self.conn.execute(sql)

    def _migrate_schema(self) -> None:
        cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(cells)").fetchall()
        }
        if "tier" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN tier TEXT NOT NULL DEFAULT 'cell'")
        if "members" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN members TEXT NOT NULL DEFAULT '[]'")
        if "spawn_tokens" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN spawn_tokens INTEGER NOT NULL DEFAULT 0")
        if "avg_exec_ms" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN avg_exec_ms REAL NOT NULL DEFAULT 0.0")
        if "metabolic_rate" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN metabolic_rate REAL NOT NULL DEFAULT 0.35")
        if "state_json" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN state_json TEXT NOT NULL DEFAULT '{}'")
        if "state_bytes" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN state_bytes INTEGER NOT NULL DEFAULT 0")
        if "organism_id" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN organism_id TEXT NOT NULL DEFAULT 'org_prime'")
        if "atom_id" not in cols:
            self.conn.execute("ALTER TABLE cells ADD COLUMN atom_id TEXT NOT NULL DEFAULT ''")
        cr_cols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(consumed_resources)").fetchall()
        }
        if cr_cols and "signal_id" not in cr_cols:
            self.conn.execute("ALTER TABLE consumed_resources ADD COLUMN signal_id TEXT NOT NULL DEFAULT ''")
        ocols = {
            r["name"]
            for r in self.conn.execute("PRAGMA table_info(organisms)").fetchall()
        }
        if "generation" not in ocols:
            self.conn.execute("ALTER TABLE organisms ADD COLUMN generation INTEGER NOT NULL DEFAULT 1")
        if "offspring_count" not in ocols:
            self.conn.execute("ALTER TABLE organisms ADD COLUMN offspring_count INTEGER NOT NULL DEFAULT 0")
        if "traits" not in ocols:
            self.conn.execute("ALTER TABLE organisms ADD COLUMN traits TEXT NOT NULL DEFAULT '{}'")
        if "extinct_reason" not in ocols:
            self.conn.execute("ALTER TABLE organisms ADD COLUMN extinct_reason TEXT")
        if "extinct_at" not in ocols:
            self.conn.execute("ALTER TABLE organisms ADD COLUMN extinct_at REAL")
        # Ensure root Prime Organism always exists
        exists = self.conn.execute(
            "SELECT 1 FROM organisms WHERE organism_id = 'org_prime'"
        ).fetchone()
        if exists is None:
            self.conn.execute(
                """
                INSERT INTO organisms (
                    organism_id, name, species_code, stem_goal, parent_organism_id,
                    founder_cell_id, founder_cell_name, metabolic_bias, palette,
                    mutation_reason, status, created_at
                ) VALUES (?, ?, ?, ?, NULL, 'stem', 'meta_stem_cell', 1.0, ?, ?, 'alive', ?)
                """,
                (
                    "org_prime",
                    "元祖智胞体 (Prime)",
                    "prime_generalist",
                    "获取及消化尽可能多的多源信息流，通过细胞分化、组织协同与器官分工持续帮助人类用户",
                    json.dumps(["#c084fc", "#2dd4bf", "#f59e0b"]),
                    "由初始元干细胞直接孵化诞生的母体生命",
                    time.time(),
                ),
            )

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # --- Signals ---
    def record_signal(self, signal: Signal, handled_by: list[str]) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO signals
                    (id, trace_id, topic, source, payload, depth, handled_by, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.id,
                    signal.trace_id,
                    signal.topic,
                    signal.source,
                    json.dumps(signal.payload, ensure_ascii=False),
                    signal.depth,
                    json.dumps(handled_by),
                    signal.ts,
                ),
            )
            self.conn.commit()

    def recent_unhandled_signals(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT id, trace_id, topic, source, payload, depth, ts
                FROM signals
                WHERE handled_by = '[]'
                  AND topic NOT LIKE 'user.%'
                  AND topic != 'cell.error'
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "trace_id": r["trace_id"],
                "topic": r["topic"],
                "source": r["source"],
                "payload": json.loads(r["payload"]),
                "depth": r["depth"],
                "ts": r["ts"],
            }
            for r in rows
        ]

    def recent_signals(self, limit: int = 30, topic: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if topic:
                rows = self.conn.execute(
                    """
                    SELECT id, trace_id, topic, source, payload, depth, handled_by, ts
                    FROM signals WHERE topic = ? ORDER BY ts DESC LIMIT ?
                    """,
                    (topic, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT id, trace_id, topic, source, payload, depth, handled_by, ts
                    FROM signals ORDER BY ts DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "trace_id": r["trace_id"],
                "topic": r["topic"],
                "source": r["source"],
                "payload": json.loads(r["payload"]),
                "depth": r["depth"],
                "handled_by": json.loads(r["handled_by"]),
                "ts": r["ts"],
            }
            for r in rows
        ]

    def trace_cells(self, trace_id: str) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT source, handled_by FROM signals WHERE trace_id = ?",
                (trace_id,),
            ).fetchall()
        seen: list[str] = []
        for r in rows:
            src = r["source"]
            if src not in seen and not src.startswith("env:") and src != "user":
                seen.append(src)
            for cid in json.loads(r["handled_by"]):
                if cid not in seen:
                    seen.append(cid)
        return seen

    # --- Cells ---
    def save_cell(self, cell: CellRecord) -> None:
        cell.updated_at = time.time()
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO cells (
                    cell_id, name, role, kind, tier, members, subscribes, emits, capabilities,
                    code_path, parent_id, generation, energy, immortal, status,
                    invocations, emit_count, error_count, positive_feedback,
                    negative_feedback, age_ticks, spawn_tokens, avg_exec_ms, metabolic_rate,
                    state_json, state_bytes, organism_id, atom_id, created_at, updated_at, apoptosis_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cell.cell_id,
                    cell.name,
                    cell.role,
                    cell.kind,
                    cell.tier,
                    json.dumps(cell.members),
                    json.dumps(cell.subscribes),
                    json.dumps(cell.emits),
                    json.dumps(cell.capabilities),
                    cell.code_path,
                    cell.parent_id,
                    cell.generation,
                    cell.energy,
                    1 if cell.immortal else 0,
                    cell.status,
                    cell.invocations,
                    cell.emit_count,
                    cell.error_count,
                    cell.positive_feedback,
                    cell.negative_feedback,
                    cell.age_ticks,
                    cell.spawn_tokens,
                    cell.avg_exec_ms,
                    cell.metabolic_rate,
                    cell.state_json,
                    cell.state_bytes,
                    cell.organism_id or "org_prime",
                    cell.atom_id or "",
                    cell.created_at,
                    cell.updated_at,
                    cell.apoptosis_reason,
                ),
            )
            self.conn.commit()

    def _row_to_cell(self, r: sqlite3.Row) -> CellRecord:
        keys = set(r.keys())
        return CellRecord(
            cell_id=r["cell_id"],
            name=r["name"],
            role=r["role"],
            kind=r["kind"],
            tier=r["tier"] if "tier" in keys and r["tier"] else CellTier.CELL.value,
            members=json.loads(r["members"]) if "members" in keys and r["members"] else [],
            subscribes=json.loads(r["subscribes"]),
            emits=json.loads(r["emits"]),
            capabilities=json.loads(r["capabilities"]),
            code_path=r["code_path"],
            parent_id=r["parent_id"],
            generation=r["generation"],
            energy=r["energy"],
            immortal=bool(r["immortal"]),
            status=r["status"],
            invocations=r["invocations"],
            emit_count=r["emit_count"],
            error_count=r["error_count"],
            positive_feedback=r["positive_feedback"],
            negative_feedback=r["negative_feedback"],
            age_ticks=r["age_ticks"],
            spawn_tokens=int(r["spawn_tokens"]) if "spawn_tokens" in keys else 0,
            avg_exec_ms=float(r["avg_exec_ms"]) if "avg_exec_ms" in keys else 0.0,
            metabolic_rate=float(r["metabolic_rate"]) if "metabolic_rate" in keys else 0.35,
            state_json=str(r["state_json"]) if "state_json" in keys and r["state_json"] else "{}",
            state_bytes=int(r["state_bytes"]) if "state_bytes" in keys else 0,
            organism_id=str(r["organism_id"]) if "organism_id" in keys and r["organism_id"] else "org_prime",
            atom_id=str(r["atom_id"]) if "atom_id" in keys and r["atom_id"] else "",
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            apoptosis_reason=r["apoptosis_reason"],
        )

    def get_cell(self, cell_id: str) -> CellRecord | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM cells WHERE cell_id = ?", (cell_id,)
            ).fetchone()
        return self._row_to_cell(row) if row else None

    def list_cells(self, status: str | None = None) -> list[CellRecord]:
        with self._lock:
            if status:
                rows = self.conn.execute(
                    "SELECT * FROM cells WHERE status = ? ORDER BY created_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM cells ORDER BY created_at ASC"
                ).fetchall()
        return [self._row_to_cell(r) for r in rows]

    def alive_cells(self) -> list[CellRecord]:
        return self.list_cells(status=CellStatus.ALIVE.value)

    # --- Energy Ledger ---
    def record_energy(
        self, cell_id: str, delta: float, energy_after: float, reason: str
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO energy_ledger (cell_id, delta, energy_after, reason, ts)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cell_id, delta, energy_after, reason, time.time()),
            )
            self.conn.commit()

    def energy_history(self, cell_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if cell_id:
                rows = self.conn.execute(
                    "SELECT * FROM energy_ledger WHERE cell_id = ? ORDER BY id DESC LIMIT ?",
                    (cell_id, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM energy_ledger ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    # --- Lineage ---
    def record_lineage(
        self,
        op: str,
        cell_id: str,
        parent_id: str | None,
        generation: int,
        rationale: str,
        status: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO lineage (op, cell_id, parent_id, generation, rationale, status, details, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    op,
                    cell_id,
                    parent_id,
                    generation,
                    rationale,
                    status,
                    json.dumps(details or {}, ensure_ascii=False),
                    time.time(),
                ),
            )
            self.conn.commit()

    def list_lineage(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM lineage ORDER BY id ASC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["details"] = json.loads(item["details"])
            out.append(item)
        return out

    # --- Outputs & Feedback ---
    def record_output(self, out: UserOutput) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO outputs
                    (output_id, trace_id, source_cell, topic, title, body, severity, payload, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    out.output_id,
                    out.trace_id,
                    out.source_cell,
                    out.topic,
                    out.title,
                    out.body,
                    out.severity,
                    json.dumps(out.payload, ensure_ascii=False),
                    out.ts,
                ),
            )
            self.conn.commit()

    def get_output(self, output_id: str) -> UserOutput | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT * FROM outputs WHERE output_id = ?", (output_id,)
            ).fetchone()
        if not r:
            return None
        return UserOutput(
            output_id=r["output_id"],
            trace_id=r["trace_id"],
            source_cell=r["source_cell"],
            topic=r["topic"],
            title=r["title"],
            body=r["body"],
            severity=r["severity"],
            payload=json.loads(r["payload"]),
            ts=r["ts"],
        )

    def list_outputs(self, limit: int = 20) -> list[UserOutput]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM outputs ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_output(r) for r in rows]

    def search_outputs(self, query: str, limit: int = 50) -> list[UserOutput]:
        """Full-history keyword search over title/body/topic/source_cell/output_id
        (multi-keyword, space-separated, AND semantics) so users can find OLD outputs
        for +1/-1 feedback even beyond the newest-30 panel window."""
        toks = [t for t in (query or "").split() if t]
        if not toks:
            return []
        like_clause = "(title LIKE ? OR body LIKE ? OR topic LIKE ? OR source_cell LIKE ? OR output_id LIKE ?)"
        sql = (
            "SELECT * FROM outputs WHERE "
            + " AND ".join(like_clause for _ in toks)
            + " ORDER BY ts DESC LIMIT ?"
        )
        params: list[Any] = []
        for t in toks:
            like = f"%{t}%"
            params.extend([like, like, like, like, like])
        params.append(int(limit))
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return [self._row_to_output(r) for r in rows]

    def _row_to_output(self, r: sqlite3.Row) -> UserOutput:
        return UserOutput(
            output_id=r["output_id"],
            trace_id=r["trace_id"],
            source_cell=r["source_cell"],
            topic=r["topic"],
            title=r["title"],
            body=r["body"],
            severity=r["severity"],
            payload=json.loads(r["payload"]),
            ts=r["ts"],
        )

    def record_feedback(self, output_id: str, score: int, note: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO feedback (output_id, score, note, ts) VALUES (?, ?, ?, ?)",
                (output_id, score, note, time.time()),
            )
            self.conn.commit()

    def has_feedback(self, output_id: str) -> bool:
        """True once a human has already rated this output (one vote per output)."""
        with self._lock:
            r = self.conn.execute(
                "SELECT 1 FROM feedback WHERE output_id = ? LIMIT 1", (output_id,)
            ).fetchone()
        return r is not None

    def get_feedback_verdict(self, output_id: str) -> int:
        """Current human verdict for an output: +1, -1, or 0 (unrated)."""
        with self._lock:
            r = self.conn.execute(
                "SELECT score FROM feedback WHERE output_id = ? ORDER BY id DESC LIMIT 1",
                (output_id,),
            ).fetchone()
        return int(r["score"]) if r else 0

    def recent_feedback(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT f.id, f.output_id, f.score, f.note, f.ts,
                       o.source_cell, o.topic, o.title, o.trace_id
                FROM feedback f
                LEFT JOIN outputs o ON f.output_id = o.output_id
                ORDER BY f.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- LLM Token & Cost Usage ---
    def record_llm_usage(
        self,
        tick: int,
        driver: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        thinking_tokens: int,
        cached_tokens: int,
        total_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO llm_usage (
                    tick, driver, model, input_tokens, output_tokens,
                    thinking_tokens, cached_tokens, total_tokens,
                    cost_usd, latency_ms, status, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tick,
                    driver,
                    model,
                    int(input_tokens),
                    int(output_tokens),
                    int(thinking_tokens),
                    int(cached_tokens),
                    int(total_tokens),
                    float(cost_usd),
                    int(latency_ms),
                    status,
                    time.time(),
                ),
            )
            self.conn.commit()

    def llm_usage_summary(
        self, session_since: float | None = None, recent_limit: int = 30
    ) -> dict[str, Any]:
        agg_sql = """
            SELECT
                COUNT(*) AS calls,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cost_usd), 0.0) AS cost_usd
            FROM llm_usage
        """
        with self._lock:
            tot_row = self.conn.execute(agg_sql).fetchone()
            if session_since is not None:
                ses_row = self.conn.execute(
                    agg_sql + " WHERE ts >= ?", (session_since,)
                ).fetchone()
            else:
                ses_row = tot_row
            recent_rows = self.conn.execute(
                "SELECT * FROM llm_usage ORDER BY id DESC LIMIT ?", (recent_limit,)
            ).fetchall()

        def _fmt(row: sqlite3.Row) -> dict[str, Any]:
            return {
                "calls": int(row["calls"]),
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "thinking_tokens": int(row["thinking_tokens"]),
                "cached_tokens": int(row["cached_tokens"]),
                "total_tokens": int(row["total_tokens"]),
                "cost_usd": round(float(row["cost_usd"]), 8),
            }

        recent = [dict(r) for r in recent_rows]
        return {
            "total": _fmt(tot_row),
            "session": _fmt(ses_row),
            "last_call": recent[0] if recent else None,
            "recent": recent,
        }

    def llm_quota_status(
        self,
        hourly_limit: int = 0,
        daily_usd_budget: float = 1.0,
        window_s: float = 3600.0,
    ) -> dict[str, Any]:
        now = time.time()
        hour_cutoff = now - window_s
        day_window_s = window_s * 24.0
        day_cutoff = now - day_window_s
        with self._lock:
            day_rows = self.conn.execute(
                """
                SELECT ts, cost_usd FROM llm_usage
                WHERE ts >= ? AND driver != 'local-heuristic'
                ORDER BY ts ASC
                """,
                (day_cutoff,),
            ).fetchall()

        hour_rows = [r for r in day_rows if float(r["ts"]) >= hour_cutoff]
        used_hour = len(hour_rows)
        used_day = len(day_rows)
        spent_hour = round(sum(float(r["cost_usd"]) for r in hour_rows), 8)
        spent_day = round(sum(float(r["cost_usd"]) for r in day_rows), 8)

        daily_budget = max(0.0, float(daily_usd_budget))
        hourly_budget = round(daily_budget / 24.0, 6) if daily_budget > 0 else 0.0

        def _usd_reset_sec(rows: list[sqlite3.Row], budget: float, win: float) -> int:
            total = sum(float(r["cost_usd"]) for r in rows)
            if total < budget or not rows:
                return 0
            freed = 0.0
            for r in rows:
                freed += float(r["cost_usd"])
                if (total - freed) < budget:
                    return max(1, int((float(r["ts"]) + win) - now))
            return max(1, int((float(rows[-1]["ts"]) + win) - now))

        reasons: list[str] = []
        reset_candidates: list[int] = []

        if hourly_budget > 0 and spent_hour >= hourly_budget:
            reasons.append("hourly_budget")
            reset_candidates.append(_usd_reset_sec(hour_rows, hourly_budget, window_s))

        if daily_budget > 0 and spent_day >= daily_budget:
            reasons.append("daily_budget")
            reset_candidates.append(_usd_reset_sec(day_rows, daily_budget, day_window_s))

        if hourly_limit > 0 and used_hour >= hourly_limit:
            reasons.append("hourly_calls")
            if hour_rows:
                idx = max(0, len(hour_rows) - hourly_limit)
                reset_candidates.append(
                    max(1, int((float(hour_rows[idx]["ts"]) + window_s) - now))
                )

        degraded = bool(reasons)
        reset_in_sec = max(reset_candidates) if reset_candidates else 0
        avg_cost = (spent_day / used_day) if used_day > 0 and spent_day > 0 else 0.0
        est_hourly_calls = (
            max(1, int(hourly_budget / avg_cost))
            if hourly_budget > 0 and avg_cost > 0
            else None
        )

        return {
            "daily_usd_budget": round(daily_budget, 4),
            "hourly_usd_budget": hourly_budget,
            "spent_last_hour_usd": spent_hour,
            "spent_last_24h_usd": spent_day,
            "remaining_hour_usd": round(max(0.0, hourly_budget - spent_hour), 6) if hourly_budget > 0 else None,
            "remaining_24h_usd": round(max(0.0, daily_budget - spent_day), 6) if daily_budget > 0 else None,
            "hourly_limit": hourly_limit,
            "used_last_hour": used_hour,
            "used_last_24h": used_day,
            "remaining": max(0, hourly_limit - used_hour) if hourly_limit > 0 else None,
            "est_hourly_calls": est_hourly_calls,
            "degraded": degraded,
            "degrade_reasons": reasons,
            "reset_in_sec": reset_in_sec,
        }

    # --- Per-Cell I/O, Actions & Causal Impact Audit ---
    def cell_audit(self, cell_id: str, limit: int = 30) -> dict[str, Any]:
        with self._lock:
            in_rows = self.conn.execute(
                """
                SELECT id, trace_id, topic, source, payload, depth, handled_by, ts
                FROM signals
                WHERE handled_by LIKE ?
                ORDER BY ts DESC
                LIMIT ?
                """,
                (f'%"{cell_id}"%', limit * 2),
            ).fetchall()
            out_rows = self.conn.execute(
                """
                SELECT id, trace_id, topic, source, payload, depth, handled_by, ts
                FROM signals
                WHERE source = ?
                ORDER BY ts DESC
                LIMIT ?
                """,
                (cell_id, limit * 4),
            ).fetchall()
            ledger_rows = self.conn.execute(
                "SELECT * FROM energy_ledger WHERE cell_id = ? ORDER BY id DESC LIMIT ?",
                (cell_id, limit),
            ).fetchall()
            lineage_rows = self.conn.execute(
                "SELECT * FROM lineage WHERE cell_id = ? OR parent_id = ? ORDER BY id DESC LIMIT 20",
                (cell_id, cell_id),
            ).fetchall()

        inputs: list[dict[str, Any]] = []
        for r in in_rows:
            handled = json.loads(r["handled_by"])
            if cell_id not in handled:
                continue
            inputs.append(
                {
                    "id": r["id"],
                    "trace_id": r["trace_id"],
                    "topic": r["topic"],
                    "source": r["source"],
                    "payload": json.loads(r["payload"]),
                    "depth": r["depth"],
                    "handled_by": handled,
                    "ts": r["ts"],
                }
            )
            if len(inputs) >= limit:
                break

        outputs_by_trace: dict[str, list[dict[str, Any]]] = {}
        errors_by_trace: dict[str, list[dict[str, Any]]] = {}
        all_emitted: list[dict[str, Any]] = []
        for r in out_rows:
            item = {
                "id": r["id"],
                "trace_id": r["trace_id"],
                "topic": r["topic"],
                "source": r["source"],
                "payload": json.loads(r["payload"]),
                "depth": r["depth"],
                "handled_by": json.loads(r["handled_by"]),
                "ts": r["ts"],
            }
            all_emitted.append(item)
            if item["topic"] == "cell.error":
                errors_by_trace.setdefault(item["trace_id"], []).append(item)
            else:
                outputs_by_trace.setdefault(item["trace_id"], []).append(item)

        trace_ids = list({i["trace_id"] for i in inputs} | {o["trace_id"] for o in all_emitted})
        user_outputs_by_trace: dict[str, list[dict[str, Any]]] = {}
        feedback_by_output: dict[str, list[dict[str, Any]]] = {}
        if trace_ids:
            placeholders = ",".join("?" for _ in trace_ids)
            with self._lock:
                uo_rows = self.conn.execute(
                    f"""
                    SELECT output_id, trace_id, source_cell, topic, title, body, severity, ts
                    FROM outputs
                    WHERE trace_id IN ({placeholders})
                    ORDER BY ts DESC
                    """,
                    trace_ids,
                ).fetchall()
                uo_ids = [r["output_id"] for r in uo_rows]
                fb_rows = []
                if uo_ids:
                    fb_ph = ",".join("?" for _ in uo_ids)
                    fb_rows = self.conn.execute(
                        f"SELECT output_id, score, note, ts FROM feedback WHERE output_id IN ({fb_ph}) ORDER BY id DESC",
                        uo_ids,
                    ).fetchall()
            for fb in fb_rows:
                feedback_by_output.setdefault(fb["output_id"], []).append(dict(fb))
            for uo in uo_rows:
                uo_dict = dict(uo)
                uo_dict["direct"] = uo_dict["source_cell"] == cell_id
                uo_dict["feedback"] = feedback_by_output.get(uo_dict["output_id"], [])
                user_outputs_by_trace.setdefault(uo_dict["trace_id"], []).append(uo_dict)

        executions: list[dict[str, Any]] = []
        filtered_count = 0
        error_execs = 0
        downstream_set: set[str] = set()
        caused_user_outputs: dict[str, dict[str, Any]] = {}

        for inp in inputs:
            tr = inp["trace_id"]
            emitted = outputs_by_trace.get(tr, [])
            errs = errors_by_trace.get(tr, [])
            uos = user_outputs_by_trace.get(tr, [])
            ds_cells: list[str] = []
            for ev in emitted:
                for target in ev.get("handled_by", []):
                    if target != cell_id and target not in ds_cells:
                        ds_cells.append(target)
                        downstream_set.add(target)
            for uo in uos:
                caused_user_outputs[uo["output_id"]] = uo

            if errs:
                action_kind = "error"
                error_execs += 1
            elif cell_id == "seed_user_effector":
                action_kind = "deliver_user"
            elif any(ev["topic"].startswith("user.") for ev in emitted):
                action_kind = "emit_user"
            elif emitted:
                action_kind = "emit_signal"
            else:
                action_kind = "filter_noise"
                filtered_count += 1

            executions.append(
                {
                    "trace_id": tr,
                    "ts": inp["ts"],
                    "action_kind": action_kind,
                    "input": inp,
                    "outputs": emitted,
                    "errors": errs,
                    "downstream_cells": ds_cells,
                    "user_outputs": uos,
                }
            )

        ledger = [dict(r) for r in ledger_rows]
        gained = round(sum(float(e["delta"]) for e in ledger if float(e["delta"]) > 0), 4)
        spent = round(sum(float(e["delta"]) for e in ledger if float(e["delta"]) < 0), 4)
        lineage = []
        for r in lineage_rows:
            d = dict(r)
            d["details"] = json.loads(d["details"])
            lineage.append(d)

        return {
            "summary": {
                "input_count": len(inputs),
                "output_signal_count": sum(len(v) for v in outputs_by_trace.values()),
                "filtered_count": filtered_count,
                "error_count": error_execs,
                "downstream_cells": sorted(downstream_set),
                "user_output_count": len(caused_user_outputs),
                "energy_gained": gained,
                "energy_spent": spent,
                "energy_net": round(gained + spent, 4),
            },
            "executions": executions,
            "user_outputs": list(caused_user_outputs.values()),
            "energy_ledger": ledger,
            "lineage": lineage,
        }

    # --- Dynamic Information Sources ---
    def save_source(self, src: SourceRecord) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO sources (source_id, kind, name, target, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    src.source_id,
                    src.kind,
                    src.name,
                    src.target,
                    1 if src.enabled else 0,
                    src.created_at,
                ),
            )
            self.conn.commit()

    def get_source(self, source_id: str) -> SourceRecord | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT * FROM sources WHERE source_id = ?", (source_id,)
            ).fetchone()
        if not r:
            return None
        return SourceRecord(
            source_id=r["source_id"],
            kind=r["kind"],
            name=r["name"],
            target=r["target"],
            enabled=bool(r["enabled"]),
            created_at=r["created_at"],
        )

    def list_sources(self) -> list[SourceRecord]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM sources ORDER BY created_at ASC"
            ).fetchall()
        return [
            SourceRecord(
                source_id=r["source_id"],
                kind=r["kind"],
                name=r["name"],
                target=r["target"],
                enabled=bool(r["enabled"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def set_source_enabled(self, source_id: str, enabled: bool) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE sources SET enabled = ? WHERE source_id = ?",
                (1 if enabled else 0, source_id),
            )
            self.conn.commit()
        return cur.rowcount > 0

    def delete_source(self, source_id: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM sources WHERE source_id = ?", (source_id,)
            )
            self.conn.commit()
        return cur.rowcount > 0

    # --- Persistent Runtime Settings ---
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return str(r["value"]) if r else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, str(value), time.time()),
            )
            self.conn.commit()

    def get_all_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self.conn.execute("SELECT key, value FROM settings").fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    # --- Persistent Sensor Deduplication ---
    def has_seen_entry(self, sensor_id: str, entry_key: str) -> bool:
        with self._lock:
            r = self.conn.execute(
                "SELECT 1 FROM seen_entries WHERE sensor_id = ? AND entry_key = ?",
                (sensor_id, entry_key),
            ).fetchone()
        return r is not None

    def mark_seen_entry(self, sensor_id: str, entry_key: str) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO seen_entries (sensor_id, entry_key, seen_at)
                VALUES (?, ?, ?)
                """,
                (sensor_id, entry_key, time.time()),
            )
            self.conn.commit()

    # --- Output Window Deduplication ---
    def has_recent_similar_output(
        self, topic: str, title: str, window_s: float = 300.0
    ) -> bool:
        since = time.time() - max(1.0, window_s)
        with self._lock:
            r = self.conn.execute(
                """
                SELECT 1 FROM outputs
                WHERE topic = ? AND title = ? AND ts >= ?
                LIMIT 1
                """,
                (topic, title, since),
            ).fetchone()
        return r is not None

    # --- Rolling History Retention (Prevent Unbounded DB Growth) ---
    def prune_history(
        self,
        max_signals: int = 3000,
        max_ledger: int = 4000,
        max_outputs: int = 400,
        max_seen_entries: int = 5000,
        max_events: int = 1500,
        max_lineage: int = 1000,
        max_consumed: int = 6000,
        max_dead_cells: int = 250,
        max_atrophied_organs: int = 40,
        max_verifications: int = 200,
        vacuum: bool = False,
    ) -> dict[str, int]:
        removed: dict[str, int] = {}
        with self._lock:
            # Preserve biological age monotonicity: count major capability upgrades in lineage & dead_cells
            # about to be pruned and accumulate them into settings['archived_upgrades_offset']!
            pruned_lin_upg = self.conn.execute(
                """
                SELECT COUNT(*) AS c FROM lineage
                WHERE status = 'applied'
                  AND op IN ('mutate', 'rewire')
                  AND details NOT LIKE '%"micro_tune"%'
                  AND id NOT IN (SELECT id FROM lineage ORDER BY id DESC LIMIT ?)
                """,
                (max_lineage,),
            ).fetchone()
            pruned_cell_upg = self.conn.execute(
                """
                SELECT COUNT(DISTINCT name) AS c FROM cells
                WHERE status != 'alive'
                  AND kind = 'differentiated'
                  AND cell_id NOT IN (SELECT cell_id FROM cells WHERE status != 'alive' ORDER BY updated_at DESC LIMIT ?)
                """,
                (max_dead_cells,),
            ).fetchone()
            archived_delta = (int(pruned_lin_upg["c"]) if pruned_lin_upg else 0) + (
                int(pruned_cell_upg["c"]) if pruned_cell_upg else 0
            )
            if archived_delta > 0:
                row_off = self.conn.execute(
                    "SELECT value FROM settings WHERE key = 'archived_upgrades_offset'"
                ).fetchone()
                cur_off = int(row_off["value"]) if row_off and str(row_off["value"]).isdigit() else 0
                new_off = cur_off + archived_delta
                self.conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('archived_upgrades_offset', ?, ?)",
                    (str(new_off), time.time()),
                )

            # Fast O(log N) indexed cutoff deletes instead of O(N log N) NOT IN full-table scans
            def _prune_cutoff(
                table: str,
                order_col: str,
                keep: int,
                where_clause: str = "",
            ) -> int:
                where_sql = f"WHERE {where_clause}" if where_clause else ""
                row = self.conn.execute(
                    f"SELECT {order_col} AS cut FROM {table} {where_sql} ORDER BY {order_col} DESC LIMIT 1 OFFSET ?",
                    (max(0, int(keep)),),
                ).fetchone()
                if row is None or row["cut"] is None:
                    return 0
                cond = f"{where_clause} AND {order_col} <= ?" if where_clause else f"{order_col} <= ?"
                cur = self.conn.execute(f"DELETE FROM {table} WHERE {cond}", (row["cut"],))
                return max(0, cur.rowcount)

            removed["signals"] = _prune_cutoff("signals", "ts", max_signals)
            removed["energy_ledger"] = _prune_cutoff("energy_ledger", "id", max_ledger)
            removed["outputs"] = _prune_cutoff("outputs", "ts", max_outputs)
            removed["seen_entries"] = _prune_cutoff("seen_entries", "seen_at", max_seen_entries)
            removed["foraging_events"] = _prune_cutoff("foraging_events", "id", 400)
            removed["organism_explorations"] = _prune_cutoff("organism_explorations", "id", 300)
            removed["organism_events"] = _prune_cutoff("organism_events", "id", max_events)
            removed["lineage"] = _prune_cutoff("lineage", "id", max_lineage)
            removed["consumed_resources"] = _prune_cutoff("consumed_resources", "consumed_at", max_consumed)
            removed["atrophied_organs"] = _prune_cutoff("sensory_organs", "updated_at", max_atrophied_organs, "status = 'atrophied'")
            removed["dead_cells"] = _prune_cutoff("cells", "updated_at", max_dead_cells, "status != 'alive'")
            removed["verification_runs"] = _prune_cutoff("verification_runs", "ts", max_verifications)
            # Only prune stale 'retired' atoms; preserve historical 'converged' merge records!
            removed["retired_atoms"] = _prune_cutoff("functional_atoms", "updated_at", 120, "status = 'retired'")
            self.conn.commit()
            if vacuum:
                try:
                    self.conn.execute("VACUUM")
                except sqlite3.OperationalError:
                    pass
            else:
                try:
                    self.conn.execute("PRAGMA optimize")
                except sqlite3.OperationalError:
                    pass
        return removed

    def db_stats(self) -> dict[str, Any]:
        size_mb = round(self.db_path.stat().st_size / (1024 * 1024), 2) if self.db_path.exists() else 0.0
        counts: dict[str, int] = {}
        with self._lock:
            for tbl in (
                "cells", "signals", "outputs", "lineage", "organism_events",
                "sensory_organs", "consumed_resources", "functional_atoms", "verification_runs",
            ):
                row = self.conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                counts[tbl] = int(row["c"]) if row else 0
        return {"db_size_mb": size_mb, "table_counts": counts}

    # --- Exclusive One-Shot Environmental Resource Consumption ---
    def try_consume_resource(
        self,
        resource_uid: str,
        organism_id: str,
        cell_id: str,
        topic: str,
        signal_id: str = "",
        ts: float | None = None,
    ) -> bool:
        """Atomically claim a real-world food resource so strictly ONE organism can ever consume it ONCE.
        Different specialized cells inside that SAME winning organism processing the SAME signal_id
        are allowed to digest the meal cooperatively, while any other organism or any subsequent
        re-emission of the same resource_uid is strictly rejected (resource is gone!)."""
        now = ts if ts is not None else time.time()
        with self._lock:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO consumed_resources (
                    resource_uid, consumed_by_org, consumed_by_cell, signal_id, topic, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (resource_uid, organism_id, cell_id, signal_id, topic, now),
            )
            self.conn.commit()
            if cur.rowcount == 1:
                return True
            if signal_id:
                row = self.conn.execute(
                    "SELECT consumed_by_org, signal_id FROM consumed_resources WHERE resource_uid = ?",
                    (resource_uid,),
                ).fetchone()
                if row and row["consumed_by_org"] == organism_id and row["signal_id"] == signal_id:
                    return True
            return False

    def is_resource_consumed(self, resource_uid: str) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM consumed_resources WHERE resource_uid = ?",
                (resource_uid,),
            ).fetchone()
            return row is not None

    def consumption_stats(self, window_s: float = 3600.0) -> dict[str, Any]:
        cutoff = time.time() - window_s
        with self._lock:
            tot = self.conn.execute("SELECT COUNT(*) AS c FROM consumed_resources").fetchone()
            recent = self.conn.execute(
                "SELECT consumed_by_org, COUNT(*) AS c FROM consumed_resources WHERE consumed_at >= ? GROUP BY consumed_by_org ORDER BY c DESC LIMIT 12",
                (cutoff,),
            ).fetchall()
        return {
            "total_exclusive_consumed": int(tot["c"]) if tot else 0,
            "by_organism_last_hour": {str(r["consumed_by_org"]): int(r["c"]) for r in recent},
        }

    # --- Functional Atomic Units Registry ---
    def save_functional_atom(self, atom: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO functional_atoms (
                    atom_id, tier, signature_key, ast_hash, canonical_atom_id,
                    source_code, sample_cell_id, member_count, avg_fitness,
                    avg_exec_ms, convergence_count, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(atom["atom_id"]),
                    str(atom.get("tier", "cell")),
                    str(atom.get("signature_key", "")),
                    str(atom.get("ast_hash", "")),
                    str(atom.get("canonical_atom_id", atom["atom_id"])),
                    str(atom.get("source_code", ""))[:12000],
                    str(atom.get("sample_cell_id", "")),
                    int(atom.get("member_count", 1)),
                    float(atom.get("avg_fitness", 0.0)),
                    float(atom.get("avg_exec_ms", 0.0)),
                    int(atom.get("convergence_count", 0)),
                    str(atom.get("status", "active")),
                    float(atom.get("created_at", now)),
                    float(atom.get("updated_at", now)),
                ),
            )
            self.conn.commit()

    def get_functional_atom(self, atom_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM functional_atoms WHERE atom_id = ?", (atom_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_functional_atoms(self, status: str | None = None, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self.conn.execute(
                    "SELECT * FROM functional_atoms WHERE status = ? ORDER BY member_count DESC, updated_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM functional_atoms ORDER BY status ASC, member_count DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def retire_unused_atoms(self, active_atom_ids: set[str]) -> int:
        """Mark previously active atoms with zero remaining alive cells as 'retired'."""
        now = time.time()
        with self._lock:
            rows = self.conn.execute(
                "SELECT atom_id FROM functional_atoms WHERE status = 'active'"
            ).fetchall()
            stale = [str(r["atom_id"]) for r in rows if str(r["atom_id"]) not in active_atom_ids]
            for aid in stale:
                self.conn.execute(
                    "UPDATE functional_atoms SET status = 'retired', member_count = 0, updated_at = ? WHERE atom_id = ?",
                    (now, aid),
                )
            if stale:
                self.conn.commit()
            return len(stale)

    def functional_atoms_stats(self) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) AS c, COALESCE(SUM(convergence_count), 0) AS m FROM functional_atoms GROUP BY status"
            ).fetchall()
        by_st = {str(r["status"]): int(r["c"]) for r in rows}
        tot_merges = sum(int(r["m"]) for r in rows)
        return {
            "active": by_st.get("active", 0),
            "converged": by_st.get("converged", 0),
            "retired": by_st.get("retired", 0),
            "total_merges": tot_merges,
        }

    # --- Low-Frequency LLM Verification Runs ---
    def record_verification_run(self, run: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO verification_runs (
                    id, organism_id, organism_name, backend, output_id, topic,
                    summary, score, verdict_zh, hint_zh, reward_delta,
                    granted_privilege, tokens_used, cost_usd, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(run["id"]),
                    str(run["organism_id"]),
                    str(run.get("organism_name", run["organism_id"])),
                    str(run.get("backend", "gemini")),
                    str(run.get("output_id", "")),
                    str(run.get("topic", "")),
                    str(run.get("summary", ""))[:500],
                    float(run.get("score", 0.0)),
                    str(run.get("verdict_zh", ""))[:400],
                    str(run.get("hint_zh", ""))[:300],
                    float(run.get("reward_delta", 0.0)),
                    1 if run.get("granted_privilege") else 0,
                    int(run.get("tokens_used", 0)),
                    float(run.get("cost_usd", 0.0)),
                    float(run.get("ts", time.time())),
                ),
            )
            self.conn.commit()

    def list_verification_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM verification_runs ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["granted_privilege"] = bool(d["granted_privilege"])
            out.append(d)
        return out

    def verification_stats(self) -> dict[str, Any]:
        with self._lock:
            row = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(AVG(score), 0.0) AS avg_score,
                       COALESCE(SUM(granted_privilege), 0) AS priv_grants,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd
                FROM verification_runs
                """
            ).fetchone()
        return {
            "total_runs": int(row["cnt"]) if row else 0,
            "avg_score": round(float(row["avg_score"]), 3) if row else 0.0,
            "privilege_grants": int(row["priv_grants"]) if row else 0,
            "total_cost_usd": round(float(row["cost_usd"]), 6) if row else 0.0,
        }

    # --- egglog Symbolic Facts, Rules & Compiled Programs ---
    def save_symbolic_fact(self, rec: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO symbolic_knowledge (
                    id, kind, organism_id, expr, rationale, source, hits, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(rec["id"]),
                    str(rec.get("kind", "fact")),
                    str(rec.get("organism_id", "")),
                    str(rec.get("expr", ""))[:2000],
                    str(rec.get("rationale", ""))[:400],
                    str(rec.get("source", "egglog")),
                    int(rec.get("hits", 0)),
                    float(rec.get("ts", time.time())),
                ),
            )
            self.conn.commit()

    def list_symbolic_facts(self, kind: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            if kind:
                rows = self.conn.execute(
                    "SELECT * FROM symbolic_knowledge WHERE kind = ? ORDER BY ts DESC LIMIT ?",
                    (kind, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM symbolic_knowledge ORDER BY ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # --- Active Information Foraging & Cognitive Migration Telemetry ---
    def record_foraging_event(
        self,
        kind: str,
        from_dim: str,
        to_dim: str,
        rationale: str,
        cell_id: str | None = None,
        cell_name: str | None = None,
        tier: str | None = None,
        nutrient_gain: float = 0.0,
        drive_score: float = 0.0,
        details: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO foraging_events (
                    kind, cell_id, cell_name, tier, from_dim, to_dim,
                    nutrient_gain, drive_score, rationale, details, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    kind,
                    cell_id,
                    cell_name,
                    tier,
                    from_dim,
                    to_dim,
                    round(float(nutrient_gain), 4),
                    round(float(drive_score), 4),
                    rationale,
                    json.dumps(details or {}, ensure_ascii=False),
                    ts if ts is not None else time.time(),
                ),
            )
            self.conn.commit()

    def list_foraging_events(
        self, limit: int = 80, kind: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if kind:
                rows = self.conn.execute(
                    "SELECT * FROM foraging_events WHERE kind = ? ORDER BY id DESC LIMIT ?",
                    (kind, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM foraging_events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d["details"])
            except (TypeError, json.JSONDecodeError):
                d["details"] = {}
            out.append(d)
        return out

    def recent_signals_since(
        self, since_ts: float, limit: int = 600
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM signals WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (since_ts, limit),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["payload"] = json.loads(d["payload"])
            except (TypeError, json.JSONDecodeError):
                d["payload"] = {}
            try:
                d["handled_by"] = json.loads(d["handled_by"])
            except (TypeError, json.JSONDecodeError):
                d["handled_by"] = []
            out.append(d)
        return out

    def foraging_nutrient_stats(self, window_s: float = 300.0) -> dict[str, Any]:
        now = time.time()
        since = now - max(10.0, window_s)
        with self._lock:
            total_row = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(delta), 0.0) AS energy
                FROM energy_ledger
                WHERE reason LIKE 'info_nutrient:%' AND delta > 0
                """
            ).fetchone()
            recent_row = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(delta), 0.0) AS energy
                FROM energy_ledger
                WHERE reason LIKE 'info_nutrient:%' AND delta > 0 AND ts >= ?
                """,
                (since,),
            ).fetchone()
            ev_rows = self.conn.execute(
                "SELECT kind, COUNT(*) AS cnt FROM foraging_events GROUP BY kind"
            ).fetchall()
        counts_by_kind = {str(r["kind"]): int(r["cnt"]) for r in ev_rows}
        recent_energy = round(float(recent_row["energy"] or 0.0), 3)
        per_min = round(recent_energy / max(1.0, window_s / 60.0), 3)
        return {
            "total_absorptions": int(total_row["cnt"] or 0),
            "total_nutrient_energy": round(float(total_row["energy"] or 0.0), 3),
            "recent_absorptions": int(recent_row["cnt"] or 0),
            "recent_nutrient_energy": recent_energy,
            "nutrient_per_min": per_min,
            "counts_by_kind": counts_by_kind,
            "total_migrations": counts_by_kind.get("niche_migrate", 0),
            "total_ascents": counts_by_kind.get("cognitive_ascent", 0),
            "total_discoveries": counts_by_kind.get("source_discover", 0),
        }

    # --- Organism-Level Staged External Internet Exploration ---
    def record_organism_exploration(
        self,
        level: int,
        stage: str,
        action_type: str,
        status: str,
        summary: str,
        query: str = "",
        target_url: str = "",
        signals_emitted: int = 0,
        feeds_discovered: int = 0,
        details: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO organism_explorations (
                    level, stage, action_type, query, target_url, status,
                    signals_emitted, feeds_discovered, summary, details, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(level),
                    stage,
                    action_type,
                    query[:200],
                    target_url[:400],
                    status,
                    int(signals_emitted),
                    int(feeds_discovered),
                    summary[:500],
                    json.dumps(details or {}, ensure_ascii=False),
                    ts if ts is not None else time.time(),
                ),
            )
            self.conn.commit()

    def list_organism_explorations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM organism_explorations ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d["details"])
            except (TypeError, json.JSONDecodeError):
                d["details"] = {}
            out.append(d)
        return out

    def organism_exploration_stats(self) -> dict[str, Any]:
        hour_ago = time.time() - 3600.0
        with self._lock:
            tot = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(signals_emitted), 0) AS sigs,
                       COALESCE(SUM(feeds_discovered), 0) AS feeds
                FROM organism_explorations
                WHERE status = 'ok'
                """
            ).fetchone()
            hr = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM organism_explorations
                WHERE ts >= ? AND status IN ('ok', 'error')
                """,
                (hour_ago,),
            ).fetchone()
            by_act = self.conn.execute(
                """
                SELECT action_type, COUNT(*) AS cnt
                FROM organism_explorations
                WHERE status = 'ok'
                GROUP BY action_type
                """
            ).fetchall()
        return {
            "total_expeditions": int(tot["cnt"] or 0),
            "total_signals_emitted": int(tot["sigs"] or 0),
            "total_feeds_discovered": int(tot["feeds"] or 0),
            "requests_last_hour": int(hr["cnt"] or 0),
            "by_action": {str(r["action_type"]): int(r["cnt"]) for r in by_act},
        }

    # --- Organism Agency: Permission Requests & Bounded Actions ---
    def create_permission_request(
        self,
        req_id: str,
        permission_key: str,
        title: str,
        risk_level: str,
        rationale: str,
        proposed_scope: dict[str, Any] | None = None,
        status: str = "pending",
        created_at: float | None = None,
    ) -> dict[str, Any]:
        ts = created_at if created_at is not None else time.time()
        scope_json = json.dumps(proposed_scope or {}, ensure_ascii=False)
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO permission_requests (
                    id, permission_key, title, risk_level, rationale,
                    proposed_scope, status, decision_note, created_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, NULL)
                """,
                (
                    req_id,
                    permission_key,
                    title[:160],
                    risk_level,
                    rationale[:600],
                    scope_json,
                    status,
                    ts,
                ),
            )
            self.conn.commit()
        return self.get_permission_request(req_id) or {}

    def get_permission_request(self, req_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM permission_requests WHERE id = ?",
                (req_id,),
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        try:
            d["proposed_scope"] = json.loads(d["proposed_scope"])
        except (TypeError, json.JSONDecodeError):
            d["proposed_scope"] = {}
        return d

    def list_permission_requests(
        self, status: str | None = None, limit: int = 60
    ) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self.conn.execute(
                    """
                    SELECT * FROM permission_requests
                    WHERE status = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT * FROM permission_requests
                    ORDER BY
                        CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
                        created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["proposed_scope"] = json.loads(d["proposed_scope"])
            except (TypeError, json.JSONDecodeError):
                d["proposed_scope"] = {}
            out.append(d)
        return out

    def update_permission_request(
        self,
        req_id: str,
        status: str,
        decision_note: str = "",
        proposed_scope: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            existing = self.conn.execute(
                "SELECT * FROM permission_requests WHERE id = ?",
                (req_id,),
            ).fetchone()
            if existing is None:
                return None
            if proposed_scope is not None:
                scope_json = json.dumps(proposed_scope, ensure_ascii=False)
                self.conn.execute(
                    """
                    UPDATE permission_requests
                    SET status = ?, decision_note = ?, proposed_scope = ?, decided_at = ?
                    WHERE id = ?
                    """,
                    (status, decision_note[:300], scope_json, now, req_id),
                )
            else:
                self.conn.execute(
                    """
                    UPDATE permission_requests
                    SET status = ?, decision_note = ?, decided_at = ?
                    WHERE id = ?
                    """,
                    (status, decision_note[:300], now, req_id),
                )
            self.conn.commit()
        return self.get_permission_request(req_id)

    def record_organism_action(
        self,
        action_id: str,
        permission_key: str,
        action_type: str,
        target: str,
        summary: str,
        status: str,
        outcome: str = "",
        bytes_written: int = 0,
        details: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO organism_actions (
                    id, permission_key, action_type, target, summary,
                    status, outcome, bytes_written, details, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action_id,
                    permission_key,
                    action_type,
                    target[:300],
                    summary[:400],
                    status,
                    outcome[:400],
                    int(bytes_written),
                    json.dumps(details or {}, ensure_ascii=False),
                    ts if ts is not None else time.time(),
                ),
            )
            self.conn.commit()

    def list_organism_actions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM organism_actions ORDER BY ts DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d["details"])
            except (TypeError, json.JSONDecodeError):
                d["details"] = {}
            out.append(d)
        return out

    def organism_action_stats(self) -> dict[str, Any]:
        hour_ago = time.time() - 3600.0
        with self._lock:
            tot = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(bytes_written), 0) AS total_bytes
                FROM organism_actions
                WHERE status = 'ok'
                """
            ).fetchone()
            hr = self.conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM organism_actions
                WHERE ts >= ? AND status = 'ok'
                """,
                (hour_ago,),
            ).fetchone()
            blocked = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM organism_actions WHERE status = 'blocked'"
            ).fetchone()
            pending_req = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM permission_requests WHERE status = 'pending'"
            ).fetchone()
        return {
            "total_actions": int(tot["cnt"] or 0),
            "total_bytes_written": int(tot["total_bytes"] or 0),
            "actions_last_hour": int(hr["cnt"] or 0),
            "blocked_actions": int(blocked["cnt"] or 0),
            "pending_requests": int(pending_req["cnt"] or 0),
        }

    # --- Multi-Organism Speciation Records ---
    def save_organism(self, org: OrganismRecord) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO organisms (
                    organism_id, name, species_code, stem_goal, parent_organism_id,
                    founder_cell_id, founder_cell_name, metabolic_bias, palette,
                    mutation_reason, status, generation, offspring_count, traits,
                    extinct_reason, extinct_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    org.organism_id,
                    org.name[:120],
                    org.species_code[:60],
                    org.stem_goal[:400],
                    org.parent_organism_id,
                    org.founder_cell_id,
                    org.founder_cell_name,
                    float(org.metabolic_bias),
                    json.dumps(list(org.palette)),
                    org.mutation_reason[:400],
                    org.status,
                    int(org.generation),
                    int(org.offspring_count),
                    json.dumps(org.traits or {}, ensure_ascii=False),
                    org.extinct_reason,
                    org.extinct_at,
                    org.created_at,
                ),
            )
            self.conn.commit()

    def _row_to_organism(self, r: sqlite3.Row) -> OrganismRecord:
        try:
            pal = json.loads(r["palette"])
            if not isinstance(pal, list) or len(pal) < 3:
                pal = ["#c084fc", "#2dd4bf", "#f59e0b"]
        except (TypeError, json.JSONDecodeError):
            pal = ["#c084fc", "#2dd4bf", "#f59e0b"]
        keys = set(r.keys())
        traits_val: dict[str, Any] = {}
        if "traits" in keys and r["traits"]:
            try:
                parsed_t = json.loads(r["traits"])
                if isinstance(parsed_t, dict):
                    traits_val = parsed_t
            except (TypeError, json.JSONDecodeError):
                traits_val = {}
        return OrganismRecord(
            organism_id=r["organism_id"],
            name=r["name"],
            species_code=r["species_code"],
            stem_goal=r["stem_goal"],
            parent_organism_id=r["parent_organism_id"],
            founder_cell_id=r["founder_cell_id"],
            founder_cell_name=r["founder_cell_name"],
            metabolic_bias=float(r["metabolic_bias"]),
            palette=[str(c) for c in pal[:3]],
            mutation_reason=r["mutation_reason"],
            status=r["status"],
            generation=int(r["generation"]) if "generation" in keys and r["generation"] is not None else 1,
            offspring_count=int(r["offspring_count"]) if "offspring_count" in keys and r["offspring_count"] is not None else 0,
            traits=traits_val,
            extinct_reason=r["extinct_reason"] if "extinct_reason" in keys else None,
            extinct_at=float(r["extinct_at"]) if "extinct_at" in keys and r["extinct_at"] is not None else None,
            created_at=float(r["created_at"]),
        )

    def get_organism(self, organism_id: str) -> OrganismRecord | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM organisms WHERE organism_id = ?",
                (organism_id,),
            ).fetchone()
        return self._row_to_organism(row) if row else None

    def list_organisms(self, status: str | None = None) -> list[OrganismRecord]:
        with self._lock:
            if status:
                rows = self.conn.execute(
                    "SELECT * FROM organisms WHERE status = ? ORDER BY created_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM organisms ORDER BY created_at ASC"
                ).fetchall()
        return [self._row_to_organism(r) for r in rows]

    def upsert_organism_relation(
        self,
        org_a: str,
        org_b: str,
        relation_type: str,
        strength: float,
        shared_topics: list[str] | None = None,
        benefit_note: str = "",
    ) -> dict[str, Any]:
        a, b = sorted([org_a, org_b])
        rel_id = f"rel:{a}:{b}:{relation_type}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO organism_relations (
                    id, org_a, org_b, relation_type, strength,
                    shared_topics, benefit_note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rel_id,
                    a,
                    b,
                    relation_type,
                    round(max(0.05, min(1.0, float(strength))), 3),
                    json.dumps(shared_topics or [], ensure_ascii=False),
                    benefit_note[:300],
                    now,
                ),
            )
            self.conn.commit()
        return {
            "id": rel_id,
            "org_a": a,
            "org_b": b,
            "relation_type": relation_type,
            "strength": round(max(0.05, min(1.0, float(strength))), 3),
            "shared_topics": shared_topics or [],
            "benefit_note": benefit_note[:300],
            "updated_at": now,
        }

    def list_organism_relations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM organism_relations ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["shared_topics"] = json.loads(d["shared_topics"])
            except (TypeError, json.JSONDecodeError):
                d["shared_topics"] = []
            out.append(d)
        return out

    def remove_relations_for_organism(self, organism_id: str) -> None:
        with self._lock:
            self.conn.execute(
                "DELETE FROM organism_relations WHERE org_a = ? OR org_b = ?",
                (organism_id, organism_id),
            )
            self.conn.commit()

    def record_organism_event(
        self,
        kind: str,
        actor_org_id: str,
        summary: str,
        target_org_id: str | None = None,
        details: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO organism_events (
                    kind, actor_org_id, target_org_id, summary, details, ts
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    kind,
                    actor_org_id,
                    target_org_id,
                    summary[:400],
                    json.dumps(details or {}, ensure_ascii=False),
                    ts if ts is not None else time.time(),
                ),
            )
            self.conn.commit()

    def list_organism_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM organism_events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d["details"])
            except (TypeError, json.JSONDecodeError):
                d["details"] = {}
            out.append(d)
        return out

    # --- Human-Delegated Missions (Selection Pressure + LLM Exocortex) ---
    def save_mission(self, m: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO missions (
                    id, title, prompt, status, assigned_org_ids,
                    used_exocortex, exocortex_driver, result_summary,
                    deliverable_path, human_rating, tokens_used, cost_usd,
                    created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(m["id"]),
                    str(m["title"])[:160],
                    str(m["prompt"])[:1200],
                    str(m.get("status", "queued")),
                    json.dumps(m.get("assigned_org_ids") or [], ensure_ascii=False),
                    1 if m.get("used_exocortex") else 0,
                    str(m.get("exocortex_driver", "colony")),
                    str(m.get("result_summary", ""))[:1200],
                    str(m.get("deliverable_path", ""))[:300],
                    int(m.get("human_rating", 0)),
                    int(m.get("tokens_used", 0)),
                    float(m.get("cost_usd", 0.0)),
                    float(m.get("created_at", time.time())),
                    float(m["completed_at"]) if m.get("completed_at") is not None else None,
                ),
            )
            self.conn.commit()

    # --- Organism-Evolved Sensory Organs (Autopoietic Perception & Self-Discovered Sources) ---
    def save_sensory_organ(self, organ: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO sensory_organs (
                    organ_id, organism_id, modality, name_zh, name_en,
                    organ_level, sensitivity, selectivity, harvest_total, error_total,
                    discovered_sources, pruned_sources, optimization_log, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(organ["organ_id"]),
                    str(organ["organism_id"]),
                    str(organ["modality"]),
                    str(organ["name_zh"])[:80],
                    str(organ.get("name_en", organ["modality"]))[:80],
                    max(1, int(organ.get("organ_level", 1))),
                    float(organ.get("sensitivity", 0.45)),
                    float(organ.get("selectivity", 0.35)),
                    int(organ.get("harvest_total", 0)),
                    int(organ.get("error_total", 0)),
                    json.dumps(organ.get("discovered_sources") or [], ensure_ascii=False),
                    json.dumps(organ.get("pruned_sources") or [], ensure_ascii=False),
                    json.dumps((organ.get("optimization_log") or [])[:12], ensure_ascii=False),
                    str(organ.get("status", "active")),
                    float(organ.get("created_at", now)),
                    float(organ.get("updated_at", now)),
                ),
            )
            self.conn.commit()

    def list_sensory_organs(
        self, *, organism_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if organism_id is not None:
            clauses.append("organism_id = ?")
            params.append(organism_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM sensory_organs {where} ORDER BY created_at ASC",
                params,
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            for k in ("discovered_sources", "pruned_sources", "optimization_log"):
                try:
                    d[k] = json.loads(d[k])
                except (TypeError, json.JSONDecodeError):
                    d[k] = []
            out.append(d)
        return out

    def get_mission(self, mission_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM missions WHERE id = ?", (mission_id,)
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["used_exocortex"] = bool(d["used_exocortex"])
        try:
            d["assigned_org_ids"] = json.loads(d["assigned_org_ids"])
        except (TypeError, json.JSONDecodeError):
            d["assigned_org_ids"] = []
        return d

    def list_missions(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM missions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["used_exocortex"] = bool(d["used_exocortex"])
            try:
                d["assigned_org_ids"] = json.loads(d["assigned_org_ids"])
            except (TypeError, json.JSONDecodeError):
                d["assigned_org_ids"] = []
            out.append(d)
        return out
