from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import time

from .demo_env import SandboxDemoEnvironment
from .llm import build_brain
from .runtime import CellRuntime
from .sensors import (
    DevLogSensor,
    GitSensor,
    HttpEndpointSensor,
    InboxSensor,
    RSSSensor,
    SystemMetricsSensor,
    WebhookSensor,
)
from .stem import DEFAULT_GOAL, StemCell
from .host_observer import HostDownloadsSensor, HostWorkspaceSensor
from .sensory_organs import AutopoieticSensorySystem
from .stimulus import EnvironmentStimulusSensor
from .types import UserOutput
from .web import ColonyController, create_web_server


def _print_output(out: UserOutput) -> None:
    print(
        f"  [OUTPUT:{out.output_id}] ({out.topic} | {out.severity} | from={out.source_cell}) "
        f"{out.title} -- {out.body}"
    )


def print_colony_status(runtime: CellRuntime) -> None:
    cells = runtime.store.list_cells()
    print("\n=== COLONY CELLS ===")
    for c in cells:
        print(
            f"  {c.cell_id:<30} status={c.status:<9} gen={c.generation} "
            f"energy={c.energy:>5.2f} calls={c.invocations:<3} emits={c.emit_count:<3} "
            f"err={c.error_count:<2} fb=+{c.positive_feedback}/-{c.negative_feedback} "
            f"sub={c.subscribes} -> emit={c.emits}"
        )
    print("\n=== LINEAGE ===")
    for row in runtime.store.list_lineage(limit=50):
        print(
            f"  #{row['id']:02d} {row['op']:<14} [{row['status']:<8}] "
            f"{row['cell_id']} (parent={row['parent_id']}, gen={row['generation']}) "
            f"-- {row['rationale']}"
        )


def cmd_demo(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir)
    env_dir = Path(args.env_dir)
    brain = build_brain(driver=args.driver, model=args.model)

    print(f"[smart-cell] Starting sandboxed demo (driver={brain.driver_name})")
    demo_env = SandboxDemoEnvironment(env_dir)
    demo_env.setup()
    runtime = CellRuntime(state_dir=state_dir, on_output=_print_output)
    stem = StemCell(
        runtime=runtime,
        brain=brain,
        goal=args.goal,
        hourly_llm_limit=args.hourly_llm_limit,
        daily_usd_budget=args.daily_usd_budget,
    )

    try:
        runtime.register_sensor(InboxSensor(demo_env.inbox_dir))
        runtime.register_sensor(RSSSensor([demo_env.rss_server.url]))
        runtime.register_sensor(DevLogSensor([demo_env.log_file]))
        runtime.register_sensor(GitSensor(demo_env.repo_dir))

        print("\n--- PHASE 1: Raw signals arrive before differentiation ---")
        steps = runtime.poll_sensors()
        unhandled = runtime.store.recent_unhandled_signals(limit=20)
        print(f"  polled={steps} signals; unhandled_topics={sorted({s['topic'] for s in unhandled})}")

        for i in range(1, 3):
            rep = stem.evolve_once()
            print(
                f"  [STEM tick={rep.tick}] applied={rep.applied} "
                f"rejected={rep.rejected} apoptosed={rep.apoptosed}"
            )

        print("\n--- PHASE 2: Wave 2 events digested by newly differentiated cells ---")
        demo_env.inject_wave_2()
        runtime.poll_sensors()
        rep = stem.evolve_once()
        print(
            f"  [STEM tick={rep.tick}] applied={rep.applied} "
            f"rejected={rep.rejected} apoptosed={rep.apoptosed}"
        )

        # Trigger wave 2.5 so 2nd-order correlator processes intermediate signals
        with demo_env.log_file.open("a", encoding="utf-8") as f:
            f.write("2026-12-13T10:08:00 CRITICAL disk full on /var/log\n")
        runtime.poll_sensors()

        print("\n--- PHASE 3: User feedback drives energy & adaptive mutation ---")
        outputs = runtime.store.list_outputs(limit=20)
        rss_out = next((o for o in outputs if "rss_signal_filter" in o.source_cell), None)
        alert_out = next((o for o in outputs if o.topic == "user.alert"), None)
        if alert_out:
            ok, affected = runtime.submit_feedback(alert_out.output_id, +1, "useful incident alert")
            print(f"  [FEEDBACK +1] output={alert_out.output_id} ok={ok} rewarded={affected}")
        if rss_out:
            ok, affected = runtime.submit_feedback(rss_out.output_id, -1, "too broad, only want security/kernel")
            print(f"  [FEEDBACK -1] output={rss_out.output_id} ok={ok} penalized={affected}")

        rep = stem.evolve_once()
        print(
            f"  [STEM tick={rep.tick}] applied={rep.applied} "
            f"rejected={rep.rejected} apoptosed={rep.apoptosed}"
        )

        print("\n--- PHASE 4: Wave 3 RSS tested against mutated gen-2 filter ---")
        demo_env.inject_wave_3()
        runtime.poll_sensors()

        print_colony_status(runtime)
        return 0
    finally:
        runtime.close()
        demo_env.teardown()


def cmd_run(args: argparse.Namespace) -> int:
    brain = build_brain(driver=args.driver, model=args.model)
    runtime = CellRuntime(state_dir=args.state_dir, on_output=_print_output)
    stem = StemCell(
        runtime=runtime,
        brain=brain,
        goal=args.goal,
        hourly_llm_limit=args.hourly_llm_limit,
        daily_usd_budget=args.daily_usd_budget,
    )
    try:
        if args.inbox:
            runtime.register_sensor(InboxSensor(args.inbox))
        if args.rss:
            runtime.register_sensor(RSSSensor(args.rss))
        if args.log:
            runtime.register_sensor(DevLogSensor(args.log))
        if args.repo:
            runtime.register_sensor(GitSensor(args.repo))
        if args.http:
            runtime.register_sensor(HttpEndpointSensor(args.http))
        if args.sys_metrics:
            runtime.register_sensor(SystemMetricsSensor())

        print(
            f"[smart-cell] Running colony (driver={brain.driver_name}, "
            f"sensors={len(runtime.sensors)}, ticks={args.ticks})"
        )
        for tick in range(1, args.ticks + 1):
            dispatched = runtime.poll_sensors()
            rep = stem.evolve_once()
            print(
                f"[tick {tick}/{args.ticks}] dispatched={dispatched} "
                f"applied={rep.applied} rejected={rep.rejected} apoptosed={rep.apoptosed}"
            )
            if tick < args.ticks and args.interval > 0:
                time.sleep(args.interval)
        print_colony_status(runtime)
        return 0
    finally:
        runtime.close()


def cmd_inspect(args: argparse.Namespace) -> int:
    runtime = CellRuntime(state_dir=args.state_dir)
    try:
        print_colony_status(runtime)
        print("\n=== RECENT OUTPUTS ===")
        for out in runtime.store.list_outputs(limit=15):
            _print_output(out)
        return 0
    finally:
        runtime.close()


def cmd_serve(args: argparse.Namespace) -> int:
    brain = build_brain(driver=args.driver, model=args.model)
    runtime = CellRuntime(state_dir=args.state_dir, on_output=_print_output)
    stem = StemCell(
        runtime=runtime,
        brain=brain,
        goal=args.goal,
        hourly_llm_limit=args.hourly_llm_limit,
        daily_usd_budget=args.daily_usd_budget,
    )
    demo_env: SandboxDemoEnvironment | None = None
    webhook_sensor = WebhookSensor()
    runtime.register_sensor(webhook_sensor)
    sensory_enabled = os.environ.get("SMART_CELL_REAL_FIREHOSE", "true").lower() in ("1", "true", "yes")
    sensory_system = AutopoieticSensorySystem(runtime=runtime, enabled=sensory_enabled)
    if not args.demo_seed:
        runtime.register_sensor(sensory_system)
    stim_level = os.environ.get("SMART_CELL_STIMULUS_INTENSITY", "off")
    stimulus_sensor = EnvironmentStimulusSensor(intensity=stim_level)
    runtime.register_sensor(stimulus_sensor)

    ws_sensor: HostWorkspaceSensor | None = None
    dl_sensor: HostDownloadsSensor | None = None
    ws_env = os.environ.get("SMART_CELL_HOST_WORKSPACE", "").strip()
    dl_env = os.environ.get("SMART_CELL_HOST_DOWNLOADS", "").strip()
    if ws_env and Path(ws_env).exists() and not args.demo_seed:
        ws_sensor = HostWorkspaceSensor(ws_env)
        runtime.register_sensor(ws_sensor)
    if dl_env and Path(dl_env).exists() and not args.demo_seed:
        dl_sensor = HostDownloadsSensor(dl_env)
        runtime.register_sensor(dl_sensor)

    try:
        if args.demo_seed:
            demo_env = SandboxDemoEnvironment(args.env_dir)
            demo_env.setup()
            runtime.register_sensor(InboxSensor(demo_env.inbox_dir))
            runtime.register_sensor(RSSSensor([demo_env.rss_server.url]))
            runtime.register_sensor(DevLogSensor([demo_env.log_file]))
            runtime.register_sensor(GitSensor(demo_env.repo_dir))
        if args.inbox:
            runtime.register_sensor(InboxSensor(args.inbox))
        if args.log:
            runtime.register_sensor(DevLogSensor(args.log))
        if args.repo:
            runtime.register_sensor(GitSensor(args.repo))
        if args.sys_metrics or args.demo_seed:
            runtime.register_sensor(SystemMetricsSensor())

        controller = ColonyController(
            runtime=runtime,
            stem=stem,
            webhook_sensor=webhook_sensor,
            stimulus_sensor=stimulus_sensor,
            sensory_system=sensory_system if not args.demo_seed else None,
            workspace_sensor=ws_sensor,
            downloads_sensor=dl_sensor,
            poll_interval_s=args.interval,
            evolve_every=args.evolve_every,
            auto_start=not args.paused,
        )
        if not args.demo_seed and not args.no_default_sources:
            controller.seed_default_sources()
        for rss_url in args.rss:
            try:
                controller.add_source("rss", "", rss_url)
            except ValueError:
                pass
        for http_url in args.http:
            try:
                controller.add_source("http", "", http_url)
            except ValueError:
                pass
        controller.start()
        server = create_web_server(controller, host=args.host, port=args.port)
        model_label = getattr(brain, "model", "heuristic")
        print(
            f"[smart-cell] Live observer at http://{args.host}:{args.port} "
            f"(driver={brain.driver_name}, model={model_label}, sensors={len(runtime.sensors)})",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
            controller.stop()
        return 0
    finally:
        runtime.close()
        if demo_env is not None:
            demo_env.teardown()


def cmd_feedback(args: argparse.Namespace) -> int:
    runtime = CellRuntime(state_dir=args.state_dir)
    try:
        ok, affected = runtime.submit_feedback(args.output_id, args.score, args.note)
        if not ok:
            print(f"output_id not found: {args.output_id}", file=sys.stderr)
            return 1
        print(f"recorded feedback score={args.score} affected_cells={affected}")
        return 0
    finally:
        runtime.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="smart-cell")
    sub = p.add_subparsers(dest="cmd", required=True)

    drivers = ["auto", "gemini", "local", "openai", "anthropic", "ollama"]
    default_hourly_limit = int(os.environ.get("SMART_CELL_HOURLY_LLM_LIMIT", "0") or "0")
    default_daily_budget = float(os.environ.get("SMART_CELL_DAILY_USD_BUDGET", "1.0") or "1.0")

    p_demo = sub.add_parser("demo", help="Run self-contained multi-phase evolution demo")
    p_demo.add_argument("--state-dir", default="/workspace/state")
    p_demo.add_argument("--env-dir", default="/workspace/sandbox_env")
    p_demo.add_argument("--driver", default="auto", choices=drivers)
    p_demo.add_argument("--model", default=None)
    p_demo.add_argument("--hourly-llm-limit", type=int, default=default_hourly_limit)
    p_demo.add_argument("--daily-usd-budget", type=float, default=default_daily_budget)
    p_demo.add_argument("--goal", default=DEFAULT_GOAL)
    p_demo.set_defaults(func=cmd_demo)

    p_run = sub.add_parser("run", help="Run colony against configured read-only sensors")
    p_run.add_argument("--state-dir", default="/workspace/state")
    p_run.add_argument("--inbox", default=None, help="Read-only inbox directory path")
    p_run.add_argument("--rss", action="append", default=[], help="RSS/Atom feed URL (repeatable)")
    p_run.add_argument("--log", action="append", default=[], help="Dev log file path (repeatable)")
    p_run.add_argument("--repo", default=None, help="Read-only local git repo path")
    p_run.add_argument("--http", action="append", default=[], help="HTTP(S) endpoint URL to watch (repeatable)")
    p_run.add_argument("--sys-metrics", action="store_true", help="Enable container/system resource pressure sensor")
    p_run.add_argument("--ticks", type=int, default=5)
    p_run.add_argument("--interval", type=float, default=2.0)
    p_run.add_argument("--driver", default="auto", choices=drivers)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--hourly-llm-limit", type=int, default=default_hourly_limit)
    p_run.add_argument("--daily-usd-budget", type=float, default=default_daily_budget)
    p_run.add_argument("--goal", default=DEFAULT_GOAL)
    p_run.set_defaults(func=cmd_run)

    p_serve = sub.add_parser("serve", help="Start real-time Web Dashboard + passive webhook receptor")
    p_serve.add_argument("--host", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=37429)
    p_serve.add_argument("--state-dir", default="/workspace/state")
    p_serve.add_argument("--env-dir", default="/workspace/sandbox_env")
    p_serve.add_argument("--demo-seed", action="store_true", help="Seed synthetic inbox/RSS/log/git/sys environment")
    p_serve.add_argument("--no-default-sources", action="store_true", help="Do not seed built-in real AI/Tech RSS sources")
    p_serve.add_argument("--inbox", default=None, help="Read-only inbox directory path")
    p_serve.add_argument("--rss", action="append", default=[], help="RSS/Atom feed URL (repeatable)")
    p_serve.add_argument("--log", action="append", default=[], help="Dev log file path (repeatable)")
    p_serve.add_argument("--repo", default=None, help="Read-only local git repo path")
    p_serve.add_argument("--http", action="append", default=[], help="HTTP(S) endpoint URL to watch (repeatable)")
    p_serve.add_argument("--sys-metrics", action="store_true", help="Enable container/system resource pressure sensor")
    p_serve.add_argument("--interval", type=float, default=15.0, help="Sensor poll interval seconds")
    p_serve.add_argument("--evolve-every", type=int, default=2, help="Run stem evolution every N polls")
    p_serve.add_argument("--paused", action="store_true", help="Start with background loop paused")
    p_serve.add_argument("--driver", default="auto", choices=drivers)
    p_serve.add_argument("--model", default=None)
    p_serve.add_argument("--hourly-llm-limit", type=int, default=default_hourly_limit, help="Optional max LLM calls per rolling hour (0=governed by dollar budget; FreeLLM=unlimited)")
    p_serve.add_argument("--daily-usd-budget", type=float, default=default_daily_budget, help="24h USD budget; hourly limit is daily_usd_budget/24 (0=unlimited; FreeLLM ignored)")
    p_serve.add_argument("--goal", default=DEFAULT_GOAL)
    p_serve.set_defaults(func=cmd_serve)

    p_ins = sub.add_parser("inspect", help="Inspect cells, lineage, and outputs")
    p_ins.add_argument("--state-dir", default="/workspace/state")
    p_ins.set_defaults(func=cmd_inspect)

    p_fb = sub.add_parser("feedback", help="Submit +1/-1 user feedback for an output")
    p_fb.add_argument("--state-dir", default="/workspace/state")
    p_fb.add_argument("output_id")
    p_fb.add_argument("score", type=int, choices=[-1, 1])
    p_fb.add_argument("note", nargs="?", default="")
    p_fb.set_defaults(func=cmd_feedback)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
