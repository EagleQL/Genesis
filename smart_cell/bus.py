from __future__ import annotations

from collections import deque
import fnmatch
from typing import Callable

from .types import MAX_SIGNAL_DEPTH, Signal


Subscriber = Callable[[Signal], list[Signal]]


class SignalBus:
    """Typed pub/sub membrane bus with wildcard matching and loop depth guard."""

    def __init__(self, max_depth: int = MAX_SIGNAL_DEPTH) -> None:
        self.max_depth = max_depth
        # cell_id -> (topics, handler, pool_key)
        self._subscriptions: dict[str, tuple[list[str], Subscriber, str | None]] = {}
        self._rr: dict[str, int] = {}
        self._env_rr: dict[str, int] = {}
        self._queue: deque[Signal] = deque()

    def mount(
        self,
        cell_id: str,
        topics: list[str],
        handler: Subscriber,
        pool_key: str | None = None,
    ) -> None:
        self._subscriptions[cell_id] = (list(topics), handler, pool_key)

    def rewire(self, cell_id: str, topics: list[str]) -> None:
        if cell_id not in self._subscriptions:
            raise KeyError(f"cell {cell_id} is not mounted")
        _, handler, pool_key = self._subscriptions[cell_id]
        self._subscriptions[cell_id] = (list(topics), handler, pool_key)

    def unmount(self, cell_id: str) -> None:
        self._subscriptions.pop(cell_id, None)

    def subscribers_for(self, topic: str) -> list[str]:
        matched: list[str] = []
        for cell_id, (patterns, _, _) in self._subscriptions.items():
            if any(fnmatch.fnmatchcase(topic, pat) for pat in patterns):
                matched.append(cell_id)
        return matched

    def _select_dispatch_targets(self, topic: str, source: str) -> list[str]:
        """Distribute signals round-robin within identical replica pools while fanning out across distinct species."""
        pools: dict[str, list[str]] = {}
        order: list[tuple[str, str | None]] = []
        seen_pools: set[str] = set()
        for cell_id, (patterns, _, pool_key) in self._subscriptions.items():
            if cell_id == source:
                continue
            if not any(fnmatch.fnmatchcase(topic, pat) for pat in patterns):
                continue
            if pool_key is None:
                order.append((cell_id, None))
            else:
                pools.setdefault(pool_key, []).append(cell_id)
                if pool_key not in seen_pools:
                    seen_pools.add(pool_key)
                    order.append((cell_id, pool_key))

        targets: list[str] = []
        for cid, pool_key in order:
            if pool_key is None:
                targets.append(cid)
            else:
                members = pools[pool_key]
                idx = self._rr.get(pool_key, 0) % len(members)
                self._rr[pool_key] = idx + 1
                targets.append(members[idx])
        # Fair competitive scramble for exclusive external env.* food resources:
        # rotate first-mover advantage across distinct subscribing organisms/species on every signal!
        if topic.startswith("env.") and len(targets) > 1:
            rot = self._env_rr.get(topic, 0) % len(targets)
            self._env_rr[topic] = rot + 1
            targets = targets[rot:] + targets[:rot]
        return targets

    def publish(self, signal: Signal) -> bool:
        if signal.depth > self.max_depth:
            return False
        self._queue.append(signal)
        return True

    def drain(
        self,
        on_dispatch: Callable[[Signal, list[str]], None] | None = None,
        max_steps: int = 200,
    ) -> int:
        steps = 0
        while self._queue and steps < max_steps:
            sig = self._queue.popleft()
            steps += 1
            if sig.depth > self.max_depth:
                continue
            targets = self._select_dispatch_targets(sig.topic, sig.source)
            if on_dispatch is not None:
                on_dispatch(sig, targets)
            for cid in targets:
                entry = self._subscriptions.get(cid)
                if entry is None:
                    continue
                _, handler, _ = entry
                emitted = handler(sig)
                for child in emitted:
                    if child.depth <= self.max_depth:
                        self._queue.append(child)
        return steps
