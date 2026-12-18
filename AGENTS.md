# smart-cell (造物 · Genesis) — Engineering Guardrails

Any AI agent or contributor modifying this repository MUST obey these invariants.

## 1. Hard Red Lines (NEVER Violate)
1. **NEVER wipe persistent Docker volumes**:
   - **FORBIDDEN**: `docker compose down -v`, `docker volume rm smart-cell_smart_cell_state`, or deleting `/workspace/state`. Doing so permanently destroys evolved organisms, biological age, energy ledgers, and human-approved API permissions/schemas.
   - **Required deploy command**:
     ```bash
     docker compose build smart-cell-ui && docker compose up -d --no-build smart-cell-ui
     ```
2. **NEVER relax container or host read-only isolation (`docker-compose.yml`)**:
   - Keep `read_only: true`, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`.
   - Keep host mounts strictly read-only: `/mnt/host_workspace:ro` and `/mnt/host_downloads:ro`.
   - Keep dashboard port bound to loopback only: `127.0.0.1:${SMART_CELL_PORT:-37429}:37429` (NEVER `0.0.0.0`).
3. **NEVER commit secrets or runtime state**:
   - `.env`, API keys (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, webhook tokens), SQLite DBs, and `state/` must never be committed.
4. **NEVER weaken or delete existing tests to make failures pass**:
   - Fix root causes in source code. Update a test only when the user explicitly changes the contract.

## 2. High-Risk Architecture Contracts (Read Before Editing)
- **`smart_cell/web.py` (`Handler` & `ColonyController`)**:
  - `Handler` inside `create_web_server()` is a `BaseHTTPRequestHandler` closure. The SQLite store is **`controller.runtime.store`** — NEVER `self.store` or `controller.store`.
  - Any state-mutating endpoint MUST call `controller._broadcast_state()` (which invalidates `_state_cache` and notifies SSE clients).
- **`smart_cell/agency.py` (Bounded Writes & Permissions)**:
  - All workspace writes go through `_safe_write_file(subdir, filename, ...)`, enforced against `ALLOWED_WRITE_SUBDIRS` and `ALLOWED_WRITE_EXTS`.
  - `PERMISSION_CATALOG`, `ACTION_TO_PERMISSION`, and `PERMISSION_TO_ACTION` MUST remain 1-to-1.
  - Direct grants (`set_permission(..., granted=True)`) MUST auto-resolve matching `pending` permission requests so the approval queue never duplicates already-granted permissions.
  - Per-permission on/off switches use `is_permission_active` / `set_permission_active` (`POST /api/agency/permission/<key>/toggle`). When `external_webhook_post` is turned OFF, it MUST keep archiving outputs locally to `logs/pending_webhooks.log` rather than dropping them.
  - Manual webhook test clicks pass `is_test=True` and MUST emit clearly labeled test payloads (`[测试消息 ...]`) with unique `event_id` — never real organism outputs.
- **`smart_cell/static/dashboard.html`**:
  - `#view-outputs` is the **inbound** passive event injector (`POST /api/webhook/<topic>`). Do NOT place outbound push controls there.
  - `#view-agency` is the **outbound** permission & approval center:
    - Approval Queue (`#agencyRequestsPane`) renders **`pending` requests only**.
    - Permission Matrix (`#agencyMatrixBody`) renders **all 7 permissions** with full status (`已授予` / `待审批` / `已拒绝` / `已撤回` / `锁定`), per-row `开关: 开/关`, and per-row `🧪 测试`.
  - Inline `<script>` MUST pass `node --check`, and every static `onclick`/`onchange`/`oninput` handler MUST resolve to a defined JS function.

## 3. Mandatory Pre-Commit & Pre-Deploy Gate
Before committing or rebuilding Docker, ALWAYS run:
```bash
python3 scripts/verify_guardrails.py
```
For changes touching core runtime/ecology/symbolic/agency logic, run the full suite:
```bash
python3 scripts/verify_guardrails.py --full
```
`.githooks/pre-commit` automatically enforces `verify_guardrails.py --staged` on `git commit`.
