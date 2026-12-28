"""The "Mail check" button: POST /__smart and GET /__smart/status in
tools/serve_dashboard.py.

One run at a time (the lock of the script counts, also for runs from the terminal),
only low/medium/high as effort, and other websites must not trigger the endpoint. A
dummy script runs instead of Claude (SMART_UPDATE_SCRIPT).
"""
import http.client
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("serve_dashboard", REPO / "tools" / "serve_dashboard.py")
sd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sd)


class SmartStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.marker = Path(self.root) / "ran.txt"
        script = Path(self.root) / "fake.sh"
        script.write_text('echo "$@" > "%s"\n' % self.marker, encoding="utf-8")
        os.environ["SMART_UPDATE_SCRIPT"] = str(script)
        sd._smart_proc = None

    def tearDown(self):
        if sd._smart_proc is not None:
            sd._smart_proc.wait(timeout=5)
        sd._smart_proc = None
        os.environ.pop("SMART_UPDATE_SCRIPT", None)
        self.tmp.cleanup()

    def lock(self, pid):
        d = Path(self.root) / sd.SMART_LOCK
        d.mkdir(parents=True)
        (d / "pid").write_text(str(pid), encoding="utf-8")

    def test_starts_script_with_effort(self):
        code, payload = sd.start_smart("high", root=self.root)
        self.assertEqual(code, 202)
        self.assertEqual(payload["effort"], "high")
        sd._smart_proc.wait(timeout=5)
        self.assertEqual(self.marker.read_text(encoding="utf-8").split(), ["--effort", "high"])

    def test_rejects_unknown_effort(self):
        code, _ = sd.start_smart("max; rm -rf /", root=self.root)
        self.assertEqual(code, 400)
        self.assertIsNone(sd._smart_proc)

    def test_live_lock_blocks_a_second_run(self):
        self.lock(os.getpid())  # this process is alive for sure
        code, _ = sd.start_smart("medium", root=self.root)
        self.assertEqual(code, 409)
        self.assertTrue(sd.smart_status(self.root)["running"])

    def test_stale_lock_of_a_dead_process_does_not_block(self):
        self.lock(99999999)
        self.assertFalse(sd.smart_running(self.root))
        code, _ = sd.start_smart("medium", root=self.root)
        self.assertEqual(code, 202)

    def test_status_merges_the_status_file(self):
        status = Path(self.root) / sd.SMART_STATUS
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text(json.dumps({"ok": True, "summary": "Mail check: 2 new"}), encoding="utf-8")
        data = sd.smart_status(self.root)
        self.assertEqual(data["summary"], "Mail check: 2 new")
        self.assertFalse(data["running"])

    def test_running_hides_the_finished_run_the_file_still_shows(self):
        # Between the click and the first status write the file still holds the previous run.
        status = Path(self.root) / sd.SMART_STATUS
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text(json.dumps({"run": "20261030-120000", "started": "2026-10-30T12:00:00",
                                      "finished": "2026-10-30T12:05:00", "ok": True,
                                      "summary": "old", "effort": "medium"}), encoding="utf-8")
        self.lock(os.getpid())
        data = sd.smart_status(self.root)
        self.assertTrue(data["running"])
        self.assertNotIn("started", data)
        self.assertNotIn("summary", data)
        self.assertEqual(data["effort"], "medium")

    def test_running_keeps_the_status_of_the_run_in_progress(self):
        status = Path(self.root) / sd.SMART_STATUS
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text(json.dumps({"run": "20261103-130000", "started": "2026-11-03T13:00:00",
                                      "finished": None, "step": "reading mail"}), encoding="utf-8")
        self.lock(os.getpid())
        data = sd.smart_status(self.root)
        self.assertEqual(data["started"], "2026-11-03T13:00:00")
        self.assertEqual(data["step"], "reading mail")

    def test_broken_status_file_still_answers(self):
        status = Path(self.root) / sd.SMART_STATUS
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text("{half", encoding="utf-8")
        self.assertEqual(sd.smart_status(self.root), {"running": False})


class SmartOverHttp(unittest.TestCase):
    """The origin check holds for this endpoint too."""

    @classmethod
    def setUpClass(cls):
        cls.srv = sd.http.server.ThreadingHTTPServer(("127.0.0.1", 0), sd.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def request(self, method, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, headers=headers or {})
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, body

    def test_foreign_origin_cannot_start_a_run(self):
        sd._smart_proc = None
        status, _ = self.request("POST", "/__smart", {"Origin": "https://evil.example"})
        self.assertEqual(status, 404)
        self.assertIsNone(sd._smart_proc)

    def test_status_endpoint_returns_json(self):
        status, body = self.request("GET", "/__smart/status")
        self.assertEqual(status, 200)
        self.assertIn("running", json.loads(body))


if __name__ == "__main__":
    unittest.main()


class TodoDone(unittest.TestCase):
    """The tick in the agenda: exactly one entry becomes done, nothing is deleted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.path = Path(self.root) / "todos.json"
        self.data = {"_info": "x", "todos": [{"what": "A", "due": "2026-10-26"}, {"what": "B – ü"}]}
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_ticks_exactly_the_matching_entry(self):
        code, payload = sd.set_todo_done("1", "B – ü", root=self.root)
        self.assertEqual((code, payload), (200, {"ok": True}))
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["todos"], [{"what": "A", "due": "2026-10-26"}, {"what": "B – ü", "done": True}])
        self.assertEqual(data["_info"], "x")
        self.assertIn("B – ü", self.path.read_text(encoding="utf-8"), "no ASCII escaping")

    def test_refuses_a_moved_or_bad_entry(self):
        before = self.path.read_text(encoding="utf-8")
        self.assertEqual(sd.set_todo_done("0", "B – ü", root=self.root)[0], 409)
        self.assertEqual(sd.set_todo_done("7", "A", root=self.root)[0], 409)
        self.assertEqual(sd.set_todo_done("x", "A", root=self.root)[0], 400)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_waits_while_smart_update_runs(self):
        lock = Path(self.root) / "logs" / "smart-update.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text(str(os.getpid()), encoding="utf-8")
        self.assertEqual(sd.set_todo_done("0", "A", root=self.root)[0], 409)
