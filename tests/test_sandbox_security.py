from __future__ import annotations

import unittest

from smart_cell.sandbox import run_cell_in_sandbox, validate_cell_code, verify_smoke_tests


SAMPLE_SIGNAL = {
    "id": "s1",
    "topic": "env.test",
    "source": "test",
    "payload": {"text": "hello world"},
    "ts": 0.0,
    "depth": 0,
    "trace_id": "t1",
}


class SandboxSecurityTests(unittest.TestCase):
    def test_blocks_forbidden_imports_and_builtins(self) -> None:
        bad_cases = [
            "import os\ndef handle(signal):\n    return []\n",
            "from subprocess import run\ndef handle(signal):\n    return []\n",
            "import urllib.request\ndef handle(signal):\n    return []\n",
            "def handle(signal):\n    open('/etc/passwd').read()\n    return []\n",
            "def handle(signal):\n    eval('1+1')\n    return []\n",
            "def handle(signal):\n    x = ().__class__.__bases__[0].__subclasses__()\n    return []\n",
            "def handle(signal):\n    return getattr(signal, '__class__')\n",
        ]
        for code in bad_cases:
            ok, err = validate_cell_code(code)
            self.assertFalse(ok, f"Should have rejected: {code}")
            self.assertIsNotNone(err)
            res = run_cell_in_sandbox(code, SAMPLE_SIGNAL)
            self.assertFalse(res.ok)

    def test_allows_safe_pure_compute_and_returns_events(self) -> None:
        code = (
            "import re\n"
            "from urllib.parse import urlparse\n"
            "def handle(signal):\n"
            "    txt = signal['payload']['text']\n"
            "    host = urlparse('https://example.org/a').netloc\n"
            "    if re.search(r'hello', txt):\n"
            "        return [{'topic': 'out.greet', 'payload': {'host': host}}]\n"
            "    return []\n"
        )
        res = run_cell_in_sandbox(code, SAMPLE_SIGNAL)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.events, [{"topic": "out.greet", "payload": {"host": "example.org"}}])

    def test_enforces_timeout_on_infinite_loop(self) -> None:
        code = "def handle(signal):\n    while True:\n        pass\n"
        res = run_cell_in_sandbox(code, SAMPLE_SIGNAL, timeout_s=0.5)
        self.assertFalse(res.ok)
        self.assertIn("timeout", res.error or "")

    def test_enforces_max_events_limit(self) -> None:
        code = (
            "def handle(signal):\n"
            "    return [{'topic': 'x', 'payload': {'i': i}} for i in range(30)]\n"
        )
        res = run_cell_in_sandbox(code, SAMPLE_SIGNAL)
        self.assertFalse(res.ok)
        self.assertIn("too many", (res.error or "").lower())

    def test_smoke_test_gate_catches_mismatch(self) -> None:
        code = "def handle(signal):\n    return [{'topic': 'wrong.topic', 'payload': {}}]\n"
        ok, err = verify_smoke_tests(
            code,
            [{"signal": SAMPLE_SIGNAL, "expect_topics": ["right.topic"]}],
        )
        self.assertFalse(ok)
        self.assertIn("topic_mismatch", err or "")

    def test_stateful_handle_and_8kb_state_cap(self) -> None:
        code_ok = (
            "def handle(signal, state):\n"
            "    seen = state.get('count', 0) + 1\n"
            "    new_state = {'count': seen}\n"
            "    return ([{'topic': 'cell.mem', 'payload': {'count': seen}}], new_state)\n"
        )
        r1 = run_cell_in_sandbox(code_ok, SAMPLE_SIGNAL, state={})
        self.assertTrue(r1.ok, r1.error)
        self.assertEqual(r1.events[0]["payload"]["count"], 1)
        self.assertEqual(r1.state, {"count": 1})

        r2 = run_cell_in_sandbox(code_ok, SAMPLE_SIGNAL, state=r1.state)
        self.assertTrue(r2.ok, r2.error)
        self.assertEqual(r2.events[0]["payload"]["count"], 2)
        self.assertEqual(r2.state, {"count": 2})

        code_bloat = (
            "def handle(signal, state):\n"
            "    return ([], {'blob': 'x' * 9000})\n"
        )
        r_bad = run_cell_in_sandbox(code_bloat, SAMPLE_SIGNAL, state={})
        self.assertFalse(r_bad.ok)
        self.assertIn("state_exceeded_8kb_limit", r_bad.error or "")


if __name__ == "__main__":
    unittest.main()
