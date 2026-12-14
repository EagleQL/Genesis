from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import time
from typing import Any

from .runtime import CellRuntime
from .types import CellRecord, CellStatus


class _AlphaNormalizer(ast.NodeTransformer):
    """Canonicalize local variable identifiers so functionally identical Python functions
    produce the exact same structural AST hash regardless of arbitrary variable renaming."""

    _KEEP_NAMES = frozenset({
        "handle", "signal", "state", "dict", "list", "set", "tuple", "str", "int",
        "float", "bool", "len", "min", "max", "sum", "round", "sorted", "enumerate",
        "range", "isinstance", "any", "all", "abs", "True", "False", "None",
        "json", "re", "math", "hashlib",
    })

    def __init__(self) -> None:
        self._map: dict[str, str] = {}

    def _norm(self, name: str) -> str:
        if name in self._KEEP_NAMES or name.startswith("__"):
            return name
        if name not in self._map:
            self._map[name] = f"v{len(self._map)}"
        return self._map[name]

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        # Strip leading docstring expression
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            node.body = node.body[1:]
        for arg in node.args.args:
            arg.arg = self._norm(arg.arg)
        self.generic_visit(node)
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self._norm(node.id)
        return node


def _extract_structural_tokens(tree: ast.AST) -> set[str]:
    """Extract normalized AST structural + literal tokens for Jaccard similarity."""
    tokens: set[str] = set()
    for node in ast.walk(tree):
        tokens.add(f"N:{type(node).__name__}")
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str) and 2 <= len(node.value) <= 64:
                tokens.add(f"S:{node.value}")
            elif isinstance(node.value, (int, float, bool)):
                tokens.add(f"C:{type(node.value).__name__}")
        elif isinstance(node, ast.Attribute):
            tokens.add(f"A:{node.attr}")
    return tokens


def _normalize_topic_group(topics: list[str]) -> str:
    """Normalize organism-specific suffixes in topic names so redundant atoms across
    distinct organisms sharing the same functional role cluster together cleanly."""
    normed: list[str] = []
    for t in sorted(set(topics)):
        parts = t.split(".")
        if len(parts) >= 2 and parts[0] in ("cell", "tissue", "organ"):
            # Collapse organism-specific middle tag like cell.ai_scholar_g2_ab12.digest -> cell.*.digest
            if len(parts) >= 3:
                normed.append(f"{parts[0]}.*.{parts[-1]}")
            else:
                normed.append(f"{parts[0]}.*")
        else:
            normed.append(t)
    return ",".join(sorted(set(normed)))


def compute_atom_identity(
    code: str,
    tier: str,
    subscribes: list[str],
    emits: list[str],
) -> dict[str, Any]:
    """Compute a deterministic unique Functional Atomic Unit ID (`atom_id`) for a standalone Python function."""
    sig_key = f"{tier}|{_normalize_topic_group(subscribes)}=>{_normalize_topic_group(emits)}"
    try:
        tree = ast.parse(code)
        norm_tree = _AlphaNormalizer().visit(tree)
        ast.fix_missing_locations(norm_tree)
        dumped = ast.dump(norm_tree, include_attributes=False)
        tokens = _extract_structural_tokens(norm_tree)
    except SyntaxError:
        dumped = " ".join(code.split())
        tokens = set(dumped.split())
    ast_hash = hashlib.sha256(dumped.encode("utf-8")).hexdigest()
    tier_tag = (tier[:1] or "c").lower()
    atom_id = f"atom_{tier_tag}_{ast_hash[:12]}"
    return {
        "atom_id": atom_id,
        "tier": tier,
        "signature_key": sig_key,
        "ast_hash": ast_hash[:24],
        "tokens": tokens,
    }


def ast_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    inter = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return round(inter / max(1, union), 4)


class AtomicUnitRegistry:
    """Manages standalone Python functional atomic units (unique `atom_id`) and drives
    autonomous convergence of redundant / near-duplicate atoms toward the highest-fitness canonical unit."""

    def __init__(self, runtime: CellRuntime, cooldown_sec: float = 90.0) -> None:
        self.runtime = runtime
        self.cooldown_sec = cooldown_sec
        self._last_converge_ts: float = 0.0

    def _read_cell_code(self, cell: CellRecord) -> str:
        code = self.runtime._code_cache.get(cell.cell_id)
        if code:
            return code
        if cell.code_path and Path(cell.code_path).exists():
            try:
                code = Path(cell.code_path).read_text(encoding="utf-8")
                self.runtime._code_cache[cell.cell_id] = code
                return code
            except OSError:
                return ""
        return ""

    def sync_all_atoms(self) -> dict[str, Any]:
        """Ensure every alive differentiated cell has a deterministic `atom_id` and refresh registry metrics."""
        now = time.time()
        alive = [c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"]
        groups: dict[str, list[tuple[CellRecord, str, dict[str, Any]]]] = {}
        for cell in alive:
            code = self._read_cell_code(cell)
            if not code:
                continue
            ident = compute_atom_identity(code, cell.tier, cell.subscribes, cell.emits)
            aid = ident["atom_id"]
            if cell.atom_id != aid:
                cell.atom_id = aid
                self.runtime.store.save_cell(cell)
            groups.setdefault(aid, []).append((cell, code, ident))

        for aid, items in groups.items():
            best_cell, best_code, ident = max(
                items,
                key=lambda x: self.runtime.metabolism.fitness_score(x[0]),
            )
            avg_fit = round(
                sum(self.runtime.metabolism.fitness_score(c) for c, _, _ in items) / len(items),
                3,
            )
            avg_ms = round(
                sum(c.avg_exec_ms for c, _, _ in items) / len(items),
                2,
            )
            existing = self.runtime.store.get_functional_atom(aid)
            conv_cnt = int(existing.get("convergence_count", 0)) if existing else 0
            created_at = float(existing.get("created_at", now)) if existing else now
            self.runtime.store.save_functional_atom(
                {
                    "atom_id": aid,
                    "tier": ident["tier"],
                    "signature_key": ident["signature_key"],
                    "ast_hash": ident["ast_hash"],
                    "canonical_atom_id": aid,
                    "source_code": best_code,
                    "sample_cell_id": best_cell.cell_id,
                    "member_count": len(items),
                    "avg_fitness": avg_fit,
                    "avg_exec_ms": avg_ms,
                    "convergence_count": conv_cnt,
                    "status": "active",
                    "created_at": created_at,
                    "updated_at": now,
                }
            )
        self.runtime.store.retire_unused_atoms(set(groups.keys()))
        return self.summary()

    def converge_redundant_atoms(
        self,
        similarity_threshold: float = 0.72,
        force: bool = False,
    ) -> dict[str, Any]:
        """Allow organisms to evolve redundant/similar atomic Python functions independently,
        then autonomously converge near-duplicate functional atoms onto the fittest canonical `atom_id`!"""
        now = time.time()
        if not force and (now - self._last_converge_ts) < self.cooldown_sec:
            return {"ok": False, "skipped_reason": "atom_convergence_cooldown"}

        self.sync_all_atoms()
        alive = [c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"]
        # Group by functional I/O signature_key
        by_sig: dict[str, dict[str, list[tuple[CellRecord, str, dict[str, Any]]]]] = {}
        for cell in alive:
            code = self._read_cell_code(cell)
            if not code:
                continue
            ident = compute_atom_identity(code, cell.tier, cell.subscribes, cell.emits)
            by_sig.setdefault(ident["signature_key"], {}).setdefault(ident["atom_id"], []).append(
                (cell, code, ident)
            )

        convergences: list[dict[str, Any]] = []
        for sig_key, atom_buckets in by_sig.items():
            if len(atom_buckets) < 2:
                continue
            # Rank distinct atoms inside the same functional signature by real runtime fitness
            ranked: list[tuple[float, str, CellRecord, str, set[str]]] = []
            for aid, items in atom_buckets.items():
                avg_fit = sum(self.runtime.metabolism.fitness_score(c) for c, _, _ in items) / len(items)
                rep_cell, rep_code, rep_ident = max(
                    items, key=lambda x: self.runtime.metabolism.fitness_score(x[0])
                )
                ranked.append((avg_fit, aid, rep_cell, rep_code, rep_ident["tokens"]))
            ranked.sort(key=lambda x: x[0], reverse=True)

            win_fit, win_aid, win_cell, win_code, win_tokens = ranked[0]
            for lose_fit, lose_aid, _lose_rep, _lose_code, lose_tokens in ranked[1:]:
                sim = ast_similarity(win_tokens, lose_tokens)
                if sim < similarity_threshold:
                    continue
                # Converge every cell using `lose_aid` onto the winning canonical Python atom!
                migrated_cells: list[str] = []
                for cell, _old_code, _old_ident in atom_buckets[lose_aid]:
                    if cell.immortal:
                        continue
                    # Only hot-rewrite when exact emit topics are compatible (safe membrane contract!)
                    if set(cell.emits) != set(win_cell.emits):
                        continue
                    try:
                        if cell.code_path:
                            Path(cell.code_path).write_text(win_code, encoding="utf-8")
                        self.runtime._code_cache[cell.cell_id] = win_code
                        cell.atom_id = win_aid
                        cell.metabolic_rate = self.runtime.metabolism.compute_metabolic_rate(cell)
                        self.runtime.store.save_cell(cell)
                        migrated_cells.append(cell.cell_id)
                    except OSError:
                        continue
                if not migrated_cells:
                    continue

                # Mark duplicate atom as converged -> canonical winner
                lose_rec = self.runtime.store.get_functional_atom(lose_aid)
                if lose_rec:
                    lose_rec["status"] = "converged"
                    lose_rec["canonical_atom_id"] = win_aid
                    lose_rec["member_count"] = 0
                    lose_rec["updated_at"] = now
                    self.runtime.store.save_functional_atom(lose_rec)
                win_rec = self.runtime.store.get_functional_atom(win_aid)
                if win_rec:
                    win_rec["convergence_count"] = int(win_rec.get("convergence_count", 0)) + len(migrated_cells)
                    win_rec["member_count"] = int(win_rec.get("member_count", 1)) + len(migrated_cells)
                    win_rec["updated_at"] = now
                    self.runtime.store.save_functional_atom(win_rec)

                msg = (
                    f"⚛️ 功能原子收敛：相似冗余原子 `{lose_aid}` (适应度 {lose_fit:.1f} · 相似度 {int(sim*100)}%) "
                    f"自动收敛至优胜规范原子 `{win_aid}` (适应度 {win_fit:.1f})，统一 {len(migrated_cells)} 个细胞实现"
                )
                self.runtime.store.record_organism_event(
                    kind="atom_converged",
                    actor_org_id=win_cell.organism_id or "org_prime",
                    summary=msg,
                    details={
                        "canonical_atom_id": win_aid,
                        "merged_atom_id": lose_aid,
                        "similarity": sim,
                        "signature_key": sig_key,
                        "migrated_cells": migrated_cells,
                    },
                    ts=now,
                )
                convergences.append(
                    {
                        "canonical_atom_id": win_aid,
                        "merged_atom_id": lose_aid,
                        "similarity": sim,
                        "migrated_cells": migrated_cells,
                        "summary": msg,
                    }
                )

        self._last_converge_ts = now
        self.sync_all_atoms()
        if not convergences:
            return {"ok": True, "converged": 0, "details": [], "summary": "当前活跃功能原子均已收敛，无需合并"}
        return {
            "ok": True,
            "converged": len(convergences),
            "details": convergences,
            "summary": convergences[0]["summary"],
        }

    def summary(self) -> dict[str, Any]:
        alive = [c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"]
        st_counts = self.runtime.store.functional_atoms_stats()
        atoms = self.runtime.store.list_functional_atoms(status="active", limit=30)
        total_cells = len(alive)
        unique_active = len({c.atom_id for c in alive if c.atom_id})
        sharing_ratio = round(1.0 - (unique_active / max(1, total_cells)), 3) if total_cells else 0.0
        return {
            "total_alive_cells": total_cells,
            "unique_active_atoms": unique_active,
            "converged_atom_count": st_counts["converged"],
            "retired_atom_count": st_counts["retired"],
            "total_merges": st_counts["total_merges"],
            "convergence_ratio": sharing_ratio,
            "top_atoms": [
                {
                    "atom_id": a["atom_id"],
                    "tier": a["tier"],
                    "signature_key": a["signature_key"],
                    "member_count": a["member_count"],
                    "avg_fitness": a["avg_fitness"],
                    "avg_exec_ms": a["avg_exec_ms"],
                    "convergence_count": a["convergence_count"],
                    "status": a["status"],
                    "canonical_atom_id": a["canonical_atom_id"],
                }
                for a in atoms[:30]
            ],
        }
