"""Voice queue tests: stdlib only, no model, no audio device.  python -m unittest test_voiced"""

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

os.environ.setdefault("VOICED_DATA", tempfile.mkdtemp())
import voiced  # noqa: E402


class FakePlayer:
    log: list = []
    live = 0
    max_live = 0
    lock = threading.Lock()

    def __init__(self, wav, secs=0.15):
        self.text = Path(wav).read_text(encoding="utf-8")
        self.secs, self.elapsed, self.playing, self.ended = secs, 0.0, False, False
        with FakePlayer.lock:
            FakePlayer.live += 1
            FakePlayer.max_live = max(FakePlayer.max_live, FakePlayer.live)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self.ended and self.elapsed < 5:
            time.sleep(0.01)
            if self.playing:
                self.elapsed += 0.01
                if self.elapsed >= self.secs:
                    self.ended = True
                    FakePlayer.log.append(self.text)

    def play(self): self.playing = True
    def pause(self): self.playing = False
    position = property(lambda s: s.elapsed)
    duration = property(lambda s: s.secs)

    def close(self):
        self.ended = True
        with FakePlayer.lock:
            FakePlayer.live -= 1


def fake_synth(text):
    fd, p = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    Path(p).write_text(text, encoding="utf-8")
    return p


def wait(pred, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class QueueTests(unittest.TestCase):
    def setUp(self):
        FakePlayer.log, FakePlayer.live, FakePlayer.max_live = [], 0, 0
        self.dir = Path(tempfile.mkdtemp())
        self.h = voiced.History(self.dir / "history.jsonl")
        self.vq = voiced.VoiceQueue(self.h, fake_synth, FakePlayer)
        threading.Thread(target=self.vq.run, daemon=True).start()

    def tearDown(self):
        self.vq.stop()

    def test_fifo_one_at_a_time_with_source(self):
        for i in range(3):
            self.vq.say(f"reply {i}", cwd=str(self.dir), entrypoint="cli")
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 3))
        self.assertEqual(FakePlayer.max_live, 1)  # never two voices at once
        self.assertEqual([t.split(". ", 1)[1] for t in FakePlayer.log], ["reply 0", "reply 1", "reply 2"])
        self.assertTrue(FakePlayer.log[0].startswith("From "))
        self.assertTrue(wait(lambda: all(r["status"] == "spoken" for r in self.h.recent())))

    def test_headless_is_logged_not_spoken(self):
        it = self.vq.say("Can't open settings. Headless run.", cwd="C:/x/Temp/pytest-of-y/pytest-1/v",
                         session_id="abc", entrypoint="sdk-cli")
        self.assertEqual(it["status"], "not spoken: headless run")
        self.assertEqual(it["project"], "pytest run")
        time.sleep(0.2)
        self.assertEqual(FakePlayer.log, [])
        self.assertEqual(self.h.recent()[0]["session_id"], "abc")

    def test_pause_holds_queue_and_skip_moves_on(self):
        self.vq.pause()
        self.vq.say("first one", entrypoint="cli")
        self.vq.say("second one", entrypoint="cli")
        time.sleep(0.3)
        self.assertEqual(FakePlayer.log, [])
        self.assertEqual(len(self.vq.state()["queue"]), 2)
        self.vq.resume()
        self.assertTrue(wait(lambda: self.vq.state()["current"] is not None))
        self.vq.skip()
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 1))
        self.assertIn("second one", FakePlayer.log[0])
        statuses = {r["text"]: r["status"] for r in self.h.recent()}
        self.assertTrue(wait(lambda: {r["text"]: r["status"] for r in self.h.recent()}["first one"] == "skipped"))

    def test_mute_drops_queue_into_history(self):
        self.vq.pause()
        self.vq.say("a", entrypoint="cli")
        self.vq.set_muted(True)
        b = self.vq.say("b", entrypoint="cli")
        self.assertEqual(b["status"], "not spoken: muted")
        self.assertEqual(self.vq.state()["queue"], [])
        self.vq.set_muted(False)
        self.vq.resume()
        self.vq.say("c", entrypoint="cli")
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 1))
        self.assertIn("c", FakePlayer.log[0])

    def test_replay_jumps_the_queue(self):
        first = self.vq.say("old news", entrypoint="cli")
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 1))
        self.vq.pause()
        self.vq.say("newer", entrypoint="cli")
        self.vq.replay(first["id"])
        self.vq.resume()
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 3))
        self.assertIn("old news", FakePlayer.log[1])
        self.assertEqual(len(self.h.recent()), 2)  # a replay is not a new history row

    def test_history_keeps_seven_days(self):
        p = self.dir / "old.jsonl"
        now = time.time()
        rows = [{"id": "a", "ts": now - 8 * 86400, "text": "old"}, {"id": "b", "ts": now - 86400, "text": "new"},
                {"id": "b", "status": "spoken"}]
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        h = voiced.History(p)
        self.assertEqual([(r["id"], r.get("status")) for r in h.recent()], [("b", "spoken")])
        self.assertTrue(h.flush())                                  # the writer thread compacts the file
        self.assertEqual(len(p.read_text(encoding="utf-8").splitlines()), 1)


class SourceTests(unittest.TestCase):
    def test_git_root_name(self):
        d = Path(tempfile.mkdtemp()) / "agentic-os-v2"
        (d / ".git").mkdir(parents=True)
        (d / "bridge").mkdir()
        s = voiced.source_of(str(d / "bridge"), "cli")
        self.assertEqual((s["project"], s["headless"]), ("agentic-os-v2", False))
        self.assertEqual(voiced.spoken_text({"spoken": s["spoken"], "text": "Done."}), "From agentic os v2. Done.")

    def test_headless_and_temp(self):
        self.assertTrue(voiced.source_of("C:/a", "sdk-cli")["headless"])
        self.assertEqual(voiced.source_of(r"C:\Users\example\AppData\Local\Temp\x")["project"], "temp folder")


class WorktreeNameTests(unittest.TestCase):
    def test_worktree_named_after_main_repo(self):
        root = Path(tempfile.mkdtemp())
        main = root / "real-estate"
        wt = main / ".claude" / "worktrees" / "distracted-torvalds-b502be"
        (main / ".git" / "worktrees" / "distracted-torvalds-b502be").mkdir(parents=True)
        wt.mkdir(parents=True)
        gitdir = main / ".git" / "worktrees" / "distracted-torvalds-b502be"
        (wt / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
        self.assertEqual(voiced.source_of(str(wt / "src"))["project"], "real-estate")
        # the worktree folder is gone: the path alone still maps to the main repository
        gone = r"C:\nowhere\shop-app\.claude\worktrees\happy-lamport-1a2b3c"
        self.assertEqual(voiced.source_of(gone)["project"], "shop-app")

    def test_old_history_rows_renamed(self):
        path = Path(tempfile.mkdtemp()) / "h.jsonl"
        row = {"id": "a", "ts": time.time(), "project": "distracted-torvalds-b502be",
               "cwd": r"C:\nowhere\shop-app\.claude\worktrees\distracted-torvalds-b502be", "text": "x"}
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.assertEqual(voiced.History(path).get("a")["project"], "shop-app")


class ApiTests(unittest.TestCase):
    def test_local_api(self):
        h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        vq = voiced.VoiceQueue(h, fake_synth, FakePlayer)
        srv = voiced.make_server(vq, 0)
        self.assertEqual(srv.server_address[0], "127.0.0.1")
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def post(path, body, headers=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json", **(headers or {})})
            try:
                with urllib.request.urlopen(req, timeout=2) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        try:
            self.assertEqual(post("/say", {"text": "hi there", "entrypoint": "cli"})[0], 200)
            self.assertEqual(post("/say", {"text": "x"}, {"origin": "https://evil.example"})[0], 403)
            self.assertEqual(post("/control", {"action": "pause"})[1]["paused"], True)
            self.assertEqual(post("/control", {"action": "bogus"})[0], 400)
            self.assertEqual(post("/show", {})[0], 200)
            self.assertTrue(vq.show_requested)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/history", timeout=2) as r:
                self.assertEqual(json.loads(r.read())[0]["text"], "hi there")
        finally:
            srv.shutdown()
            vq.stop()


class PushTests(unittest.TestCase):
    def test_push_upsert_speak_done_and_restart(self):
        path = Path(tempfile.mkdtemp()) / "h.jsonl"
        vq = voiced.VoiceQueue(voiced.History(path), fake_synth, FakePlayer)
        srv = voiced.make_server(vq, 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def post(p, body):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{p}", data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=2) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        try:
            body = {"id": "poc-1", "project": "Ember OS HomeLab", "thread": "Voice panel", "source": "cloud",
                    "question": "how should threads reach the player?", "options": ["Push", "Leave out"],
                    "url": "https://claude.ai/project/x"}
            st, it = post("/calls/push", body)
            self.assertEqual(st, 200)
            self.assertEqual(it["decision"]["options"], ["Push", "Leave out"])
            self.assertEqual(it["decision"]["question"], "How should threads reach the player?")
            self.assertIn(it["id"], [q["id"] for q in vq.queue])                 # spoken like a reply
            st, it2 = post("/calls/push", {**body, "question": "Newer?", "url": "https://evil.example/x"})
            self.assertEqual(it2["url"], "")                                     # only links into Claude
            open_ = [r for r in vq.history.recent(50) if r.get("push_id") == "poc-1"
                     and not r.get("dismissed") and not r.get("answer")]
            self.assertEqual([r["id"] for r in open_], [it2["id"]])              # upsert by id
            self.assertEqual(post("/calls/push", {"id": "x"})[0], 400)
            self.assertTrue(vq.history.flush())
            again = voiced.History(path)                                          # survives a restart
            self.assertEqual(again.get(it2["id"])["push_id"], "poc-1")
            self.assertTrue(post("/calls/push/poc-1/done", {})[1]["ok"])
            self.assertEqual(vq.history.get(it2["id"])["answer"], "Done in the Claude app")
            self.assertFalse(post("/calls/push/poc-1/done", {})[1]["ok"])
            vq.set_muted(True)
            st, it3 = post("/calls/push", {**body, "id": "poc-2"})
            self.assertEqual(it3["status"], "not spoken: muted")                 # mute applies
        finally:
            srv.shutdown()
            vq.stop()


class RemoteSessionTests(unittest.TestCase):
    def test_project_origin_reads_the_newest_wake(self):
        root = Path(tempfile.mkdtemp())
        d = root / "C--x-proj"
        d.mkdir()
        wake = lambda t: json.dumps({"type": "user", "message": {"content":
            f'<wake reason="mention"><project id="chan_SAMPLE0001" type="project">\n  <thread ts="{t}">hi'}})
        (d / "sid-1.jsonl").write_text("\n".join([wake("cmsg_SAMPLE0001AAAA"), '{"type": "assistant"}',
                                                  wake("cmsg_SAMPLE0001BBBB")]) + "\n")
        old = voiced.transcript_path
        voiced.transcript_path = lambda cwd, sid, root=None: d / f"{sid}.jsonl"
        try:
            self.assertEqual(voiced.project_origin("sid-1"),
                             {"project_id": "chan_SAMPLE0001", "thread_id": "cmsg_SAMPLE0001BBBB"})
        finally:
            voiced.transcript_path = old
            voiced._ORIGIN.pop("sid-1", None)

    def test_project_sessions_show_quietly(self):
        root = Path(tempfile.mkdtemp())
        d = root / "a" / "b"
        d.mkdir(parents=True)
        base = {"cwd": "C:/x/proj", "lastActivityAt": time.time() * 1000 - 120000, "isArchived": False}
        (d / "local_1.json").write_text(json.dumps({"cliSessionId": "11111111-2222-3333-4444-555555555555", **base,
                                                    "remoteControlSpawn": {"ccrSessionId": "cse_x", "rcChild": True,
                                                                           "projectThreadChild": True}}))
        (d / "local_2.json").write_text(json.dumps({"cliSessionId": "66666666-7777-8888-9999-000000000000", **base}))
        # started by the user himself with Remote Control on: a normal session
        (d / "local_3.json").write_text(json.dumps({"cliSessionId": "77777777-7777-8888-9999-000000000000", **base,
                                                    "remoteControlSpawn": {"ccrSessionId": "cse_y", "rcChild": False,
                                                                           "createdByProgram": False}}))
        self.assertTrue(voiced.remote_spawned("11111111-2222-3333-4444-555555555555", root))
        self.assertFalse(voiced.remote_spawned("66666666-7777-8888-9999-000000000000", root))
        self.assertFalse(voiced.remote_spawned("77777777-7777-8888-9999-000000000000", root))
        self.assertFalse(voiced.remote_spawned("", root))
        old, old_origin = voiced.remote_spawned, voiced.project_origin
        voiced.remote_spawned = lambda sid, root=None, ttl=300: sid.startswith("1111")
        voiced.project_origin = lambda sid, cwd="": {"project_id": "chan_SAMPLE0001", "thread_id": "cmsg_SAMPLE0001AAAA"}
        try:
            st = voiced.Settings()
            st.update(summaries=False)
            vq = voiced.VoiceQueue(voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl"), fake_synth, FakePlayer,
                                   settings=st)
            vq.history.add({"id": "push1", "ts": time.time() - 60, "kind": "project", "project": "Sample Project",
                            "url": "claude://code/project/chan_SAMPLE0001?thread=cmsg_SAMPLE0001AAAA",
                            "thread_id": "cmsg_SAMPLE0001AAAA", "thread": "Sample thread", "answer": "done"})
            it = vq.say("Should I?", "C:/x/proj", "11111111-2222-3333-4444-555555555555")
            self.assertEqual(it["status"], "not spoken: project session")    # shown, not spoken
            self.assertEqual((it["project"], it["thread"], it["via_thread"]), ("Sample Project", "Sample thread", True))
            self.assertEqual(it["url"], "claude://code/project/chan_SAMPLE0001?thread=cmsg_SAMPLE0001AAAA")
            self.assertIn("project session", vq.QUIET_CALLS)                  # its questions still become a call
            voiced.project_origin = lambda sid, cwd="": {"asked": "Sample question from the owner"}  # ids redacted
            it2 = vq.say("Push it?", "C:/x/proj", "11111111-2222-3333-4444-555555555555")
            self.assertEqual((it2["project"], it2["thread"], it2["url"], it2["via_thread"], it2["project_session"]),
                             ("proj (project session)", "Sample question from the owner", "", False, True))
            voiced.project_origin = lambda sid, cwd="": {"project_id": "chan_SAMPLE0001", "thread_id": "cmsg_SAMPLE0001AAAA"}
            self.assertIsNone(vq.add_waiting("11111111-2222-3333-4444-555555555555", "C:/x/proj", "Claude needs your permission"))
            self.assertEqual(vq.say("Done.", "C:/x/proj", "66666666-7777-8888-9999-000000000000")["status"], "queued")
            old_call = {"id": "oc1", "ts": time.time(), "session_id": "11111111-2222-3333-4444-555555555555",
                        "project": "p", "decision": {"question": "Q?", "options": []}}
            vq.history.add(old_call)
            vq._close_remote(vq.history.recent(10))
            self.assertTrue(vq.history.get("oc1")["dismissed"])           # stale project-session calls close
            self.assertFalse(vq.history.get(it["id"]).get("dismissed"))   # the labeled ones stay
            st.update(speak_remote_sessions=True)                        # the setting brings them back
            again = vq.say("Again?", "C:/x/proj", "11111111-2222-3333-4444-555555555555")
            self.assertEqual((again["status"], again["project"]), ("queued", "Sample Project"))
            vq.stop()
        finally:
            voiced.remote_spawned, voiced.project_origin = old, old_origin


class OpenSessionTests(unittest.TestCase):
    def setUp(self):
        self.opened, self.focused = [], []
        self._saved = (voiced.os.startfile if hasattr(voiced.os, "startfile") else None,
                       voiced.desktop_session_id, voiced.focus_pid)
        voiced.os.startfile = lambda u: self.opened.append(u)
        voiced.desktop_session_id = lambda sid, root=None: {"cli-desk": "local_abc"}.get(sid, "")
        voiced.focus_pid = lambda pid, hint="": self.focused.append(pid) or True

    def tearDown(self):
        sf, voiced.desktop_session_id, voiced.focus_pid = self._saved
        if sf:
            voiced.os.startfile = sf

    def test_each_kind_opens_its_target(self):
        r = voiced.open_session({"session_id": "cli-desk", "host": {"kind": "desktop"}, "project": "p · thread"})
        self.assertEqual(self.opened[-1], "claude://code/continue?session=local_abc&source=desktop_action")
        self.assertEqual(r, "Opened in Claude")                                  # desktop thread, any display name
        voiced.open_session({"session_id": "cli-desk", "host": {}, "scan_key": "x"})  # scanner call, no host
        self.assertEqual(self.opened[-1], "claude://code/continue?session=local_abc&source=desktop_action")
        voiced.open_session({"session_id": "gone", "host": {"kind": "desktop"}})
        self.assertIn("needs-input", self.opened[-1])                            # app session not on disk
        n = len(self.opened)
        r = voiced.open_session({"session_id": "child", "host": {"kind": "desktop"}, "headless": True})
        self.assertEqual(len(self.opened), n)                                    # a background run: nothing to open
        self.assertIn("background run", r)
        r = voiced.open_session({"session_id": "t1", "host": {"kind": "terminal", "pid": 42}, "project": "x"})
        self.assertEqual(self.focused, [42])                                     # terminal session: focus its window
        self.assertIn("Switched to", r)

    def test_project_call_opens_the_apps_project_link(self):
        cm = "cmsg_01GhD8RUjuvoUnecntcx3GwmXP4rkPi1XmARRrdKRKbM7q"
        r = voiced.open_session({"kind": "project", "session_id": f"cloud:{cm}", "push_id": cm, "url": "", "host": {}})
        self.assertEqual(self.opened[-1], f"claude://code/project/chan_01GhD8RUjuvoUnecntcx3Gwm?msg={cm}")
        self.assertIn("project", r)
        voiced.open_session({"kind": "project", "push_id": "poc-1", "url": ""})   # no project id to link: the app
        self.assertEqual(self.opened[-1], "claude://")
        self.assertEqual(voiced.project_link(cm, "chan_abcdef123", "session_01Abc123"),
                         f"claude://code/project/chan_abcdef123?thread=session_01Abc123&msg={cm}")
        self.assertEqual(voiced.project_link("x", "chan_abcdef123", "bad id&x=1"), "claude://code/project/chan_abcdef123")


class DecisionsBlockTests(unittest.TestCase):
    def test_parse_decisions_block(self):
        t = ("Inbox monitor found one message.\n\n**Decisions**\n\n1. **Grid footer total**\n"
             "   - A. Build it now as a portal PR. (Recommended)\n   - B. Wait for Gareth's email.\n"
             "2. \"Spans months\" flag\n   - A. Drop it from the roadmap.\n   - B. Keep it.\n")
        d = voiced.parse_decisions(t)
        self.assertEqual([x["question"] for x in d], ["Grid footer total", '"Spans months" flag'])
        self.assertEqual(d[0]["options"], ["A. Build it now as a portal PR.", "B. Wait for Gareth's email."])
        self.assertEqual((d[0]["recommended"], d[1]["recommended"]), (0, None))
        self.assertEqual(voiced.parse_decisions("No questions here. 1. a list\n2. b"), [])
        row = {"message": t, "decision": {"question": "summary", "options": []}}
        self.assertEqual(len(voiced.call_decisions(row)), 2)                    # the block beats the summary
        self.assertEqual(voiced.call_decisions({"message": "x", "decision": {"question": "q", "options": []}})[0]["question"], "q")


class AnswerPathTests(unittest.TestCase):
    def test_answer_queue_long_poll_and_ack(self):
        path = Path(tempfile.mkdtemp()) / "h.jsonl"
        vq = voiced.VoiceQueue(voiced.History(path), fake_synth, FakePlayer)
        srv = voiced.make_server(vq, 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            it = vq.push_call("c1", "Ember OS HomeLab", "Ember OS Design", "What is CIG?", ["Client", "Venture"])
            got = {}
            t = threading.Thread(target=lambda: got.update(
                r=urllib.request.urlopen(f"http://127.0.0.1:{port}/calls/answers/next?timeout=5", timeout=10)))
            t.start()
            time.sleep(0.3)
            vq.answer_push(it, "Venture")                                        # the click wakes the long poll
            t.join(8)
            self.assertEqual(got["r"].status, 200)
            a = json.loads(got["r"].read())
            self.assertEqual((a["id"], a["answer"], a["thread"]), ("c1", "Venture", "Ember OS Design"))
            self.assertEqual(vq.history.get(it["id"])["sent_answer"], "Venture")   # the call stays, marked sent
            self.assertFalse(vq.history.get(it["id"]).get("answer"))
            self.assertTrue(vq.history.flush())
            again = voiced.VoiceQueue(voiced.History(path), fake_synth, FakePlayer)
            self.assertEqual(again.next_answer(0)["answer"], "Venture")          # persisted until acked
            again.stop()
            req = urllib.request.Request(f"http://127.0.0.1:{port}/calls/answers/c1/ack", data=b"{}",
                                         headers={"content-type": "application/json"})
            self.assertTrue(json.loads(urllib.request.urlopen(req, timeout=2).read())["ok"])
            r = urllib.request.urlopen(f"http://127.0.0.1:{port}/calls/answers/next?timeout=0.2", timeout=5)
            self.assertEqual(r.status, 204)                                      # nothing left
            self.assertIsNone(vq.answer_push({"id": "z"}, "x"))                  # not a pushed call
        finally:
            srv.shutdown()
            vq.stop()

    def test_answer_delivery_states(self):
        vq = voiced.VoiceQueue(voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl"), fake_synth, FakePlayer)
        vq.muted = True
        long = "A non-recommended choice " * 4
        it = vq.push_call("c2", "Sample Project", "Sample thread", "Which?", ["First (recommended)", long])
        self.assertEqual(it["decision"]["options"][1], long.strip())     # the exact label, not cut at 60
        first = vq.answer_push(it, "First (recommended)")
        self.assertEqual(vq.answer_push(it, "First (recommended)")["at"], first["at"])  # repeat clicks: one answer
        seen = vq.next_answer(0)
        vq.answer_push(it, long + "\n\nAlso: more")                      # a new pick before the relay is confirmed
        self.assertFalse(vq.ack_answer("c2", seen["at"]))                 # the old ack must not drop the new pick
        a = vq.next_answer(0)
        self.assertEqual(a["answer"], long.strip() + "\n\nAlso: more")
        self.assertFalse(vq.history.get(it["id"]).get("relayed_at"))
        self.assertTrue(vq.ack_answer("c2", a["at"]))
        self.assertTrue(vq.history.get(it["id"])["relayed_at"])
        self.assertIsNone(vq.next_answer(0))
        vq.stop()

    @unittest.skipUnless(os.name == "nt", "Claude app files are Windows only")
    def test_app_thread_found_for_waiting_and_resumed_calls(self):
        root = Path(tempfile.mkdtemp())
        (root / "a" / "b").mkdir(parents=True)
        f = root / "a" / "b" / "local_resumed.json"
        old, new = "11111111-0f5c-47a9-8666-0123456789ab", "22222222-0f5c-47a9-8666-0123456789ab"
        f.write_text(json.dumps({"cliSessionId": old}), encoding="utf-8")
        self.assertEqual(voiced.desktop_session_id(old, root), "local_resumed")
        f.write_text(json.dumps({"cliSessionId": new}), encoding="utf-8")
        self.assertEqual(voiced.desktop_session_id(new, root), "local_resumed")  # the same thread, resumed
        self.assertEqual(voiced.desktop_app_id({"host": {}, "session_id": new}), "local_resumed")  # found waiting
        self.assertEqual(voiced.desktop_app_id({"host": {"kind": "terminal"}, "session_id": new}), "")


class WatchAnswersTests(unittest.TestCase):
    def test_multi_question_call_answered_in_thread_closes(self):
        import datetime as dt
        h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        vq = voiced.VoiceQueue(h, fake_synth, FakePlayer)
        call_ts = time.time() - 60
        t = Path(tempfile.mkdtemp()) / "abc.jsonl"
        iso = dt.datetime.fromtimestamp(call_ts + 20, dt.timezone.utc).isoformat().replace("+00:00", "Z")
        t.write_text(json.dumps({"type": "user", "timestamp": iso,
                                 "message": {"content": [{"type": "text", "text": "1A, 2B"}]}}) + chr(10),
                     encoding="utf-8")
        decs = [{"question": "A or B?", "options": ["A", "B"]}, {"question": "C or D?", "options": ["C", "D"]}]
        h.add({"id": "multi1", "ts": call_ts, "cwd": "C:/x", "session_id": "abc", "text": "two questions",
               "decisions": decs})
        old = voiced.transcript_path
        voiced.transcript_path = lambda cwd, sid, *a: t
        try:
            threading.Thread(target=vq.watch_answers, kwargs={"every": 0.05}, daemon=True).start()
            self.assertTrue(wait(lambda: any(r["id"] == "multi1" and r.get("answered_in") == "thread"
                                             for r in h.recent(10))))
        finally:
            voiced.transcript_path = old
            vq.stop()


class WaitingScanTests(unittest.TestCase):
    """Sessions that wait on the user become calls even when no Stop hook made one."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.tdir = Path(tempfile.mkdtemp())
        self.h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        self.vq = voiced.VoiceQueue(self.h, fake_synth, FakePlayer)
        self._tp = voiced.transcript_path
        voiced.transcript_path = lambda cwd, sid, *a: (self.tdir / f"{sid}.jsonl") if (self.tdir / f"{sid}.jsonl").exists() else None
        self.repo = Path(tempfile.mkdtemp()) / "shop-app"
        (self.repo / ".git").mkdir(parents=True)

    def tearDown(self):
        voiced.transcript_path = self._tp
        self.vq.stop()

    def session(self, sid, ago=600, summary=None, archived=False, cwd=None, uuid="u1"):
        d = self.root / "a" / "b"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"local_{sid}.json").write_text(json.dumps({
            "cliSessionId": sid, "cwd": str(cwd or self.repo), "title": f"Thread {sid}", "isArchived": archived,
            "lastActivityAt": (time.time() - ago) * 1000, "lastAssistantUuid": uuid,
            "postTurnSummary": summary or {}}), encoding="utf-8")

    def ask(self, sid, answered=False):
        q = {"questions": [{"question": "Which logo?", "header": "Taste: Logo",
                            "options": [{"label": "Mark only (Recommended)"}, {"label": "Wordmark"}]}]}
        rows = [{"type": "assistant", "uuid": "a1", "message": {"content": [
            {"type": "tool_use", "id": "tu1", "name": "AskUserQuestion", "input": q}]}}]
        if answered:
            rows.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1"}]}})
        (self.tdir / f"{sid}.jsonl").write_text("".join(json.dumps(r) + chr(10) for r in rows), encoding="utf-8")

    def scan(self):
        self.vq.watch_waiting(root=self.root, once=True, cli_root=False)
        return [r for r in self.h.recent(50) if r.get("scan_key")]

    def cli(self, sid, text, entry="cli", cwd=None, ask=False, ago=600):
        import datetime as dt
        d = self.cli_root / "proj"
        d.mkdir(parents=True, exist_ok=True)
        iso = dt.datetime.fromtimestamp(time.time() - ago, dt.timezone.utc).isoformat().replace("+00:00", "Z")
        content = ([{"type": "tool_use", "id": "tu9", "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Ship it?", "options": [{"label": "Yes"}, {"label": "No"}]}]}}] if ask
                   else [{"type": "text", "text": text}])
        rows = [{"type": "user", "entrypoint": entry, "cwd": str(cwd or self.repo), "timestamp": iso,
                 "message": {"content": "go"}},
                {"type": "assistant", "uuid": f"{sid}-a", "entrypoint": entry, "cwd": str(cwd or self.repo),
                 "timestamp": iso, "message": {"content": content}}]
        f = d / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(r) + chr(10) for r in rows), encoding="utf-8")
        os.utime(f, (time.time() - ago, time.time() - ago))
        return f

    def test_terminal_sessions(self):
        self.cli_root = Path(tempfile.mkdtemp())
        self.cli("c1", "", ask=True)                                  # open question: a call with its options
        self.cli("c2", "Plan A or plan B, which one should I build?")  # a question the hook never reported
        self.cli("c3", "All done, tests pass.")                         # nothing to ask
        self.cli("c4", "Should I push?", entry="sdk-cli")               # headless
        self.cli("c5", "Should I push?", ago=5)                         # still being written
        said = []
        self.vq.say = lambda *a, **k: said.append((a, k))
        self.vq.watch_waiting(root=self.root, once=True, cli_root=self.cli_root)
        rows = {r["session_id"]: r for r in self.h.recent(50) if r.get("scan_key")}
        self.assertEqual(set(rows), {"c1"})
        self.assertEqual(rows["c1"]["decision"]["options"], ["Yes", "No"])
        self.assertEqual([a[2] for a, k in said], ["c2"])               # summarized silently, then a call
        self.assertEqual(said[0][1]["silent"], "found waiting")

    def test_permission_prompt_call_and_close_on_move_on(self):
        it = self.vq.add_waiting("p1", str(self.repo), "Claude needs your permission to use Bash")
        self.assertEqual(it["decision"]["options"], ["Open"])
        self.assertEqual(it["kind"], "approve")
        it2 = self.vq.add_waiting("p1", str(self.repo), "Claude needs your permission to use Edit")
        self.assertTrue(self.h.get(it["id"]).get("dismissed"))       # one call per session: the newest
        import datetime as dt
        iso = dt.datetime.fromtimestamp(time.time() + 30, dt.timezone.utc).isoformat().replace("+00:00", "Z")
        (self.tdir / "p1.jsonl").write_text(json.dumps({"type": "user", "timestamp": iso, "message": {
            "content": [{"type": "tool_result", "tool_use_id": "x"}]}}) + chr(10), encoding="utf-8")
        self.scan()
        self.assertEqual(self.h.get(it2["id"])["answered_in"], "thread")

    def test_muted_reply_still_becomes_a_silent_call(self):
        self.vq._summarizer = lambda item: {"speak": True, "summary": "Pick one.",
                                            "decision": {"question": "A or B?", "options": ["A", "B"]}}
        self.vq.settings.update(summaries=True)
        self.vq.set_muted(True)
        threading.Thread(target=self.vq.summarize_loop, daemon=True).start()
        item = self.vq.say("A or B?", str(self.repo), "m1")
        self.assertTrue(wait(lambda: (self.h.get(item["id"]) or {}).get("decision")))
        self.assertEqual(self.h.get(item["id"])["status"], "not spoken: muted")
        self.assertNotIn(item, list(self.vq.queue))

    def test_open_ask_and_blocked_summary_become_calls_once(self):
        self.ask("s1")
        self.session("s1")
        blocked = {"status_category": "blocked", "needs_action": "refund the test charge", "summarizes_uuid": "u2"}
        self.session("s2", summary=blocked, uuid="u2")
        rows = self.scan()
        by = {r["session_id"]: r for r in rows}
        self.assertEqual(set(by), {"s1", "s2"})
        self.assertEqual(by["s1"]["decision"]["options"], ["Mark only", "Wordmark"])
        self.assertEqual(by["s1"]["decision"]["recommended"], 0)
        self.assertEqual(by["s1"]["project"], "shop-app")
        self.assertEqual(by["s2"]["decision"]["question"], "Refund the test charge")
        self.assertEqual(len(self.scan()), 2)  # the same turn never makes a second call

    def test_review_ready_becomes_a_call(self):
        self.session("rv", summary={"status_category": "review_ready", "status_detail": "PR 12 is open",
                                    "summarizes_uuid": "u1"})
        rows = self.scan()
        self.assertEqual(rows[0]["decision"]["question"], "Ready for your review: PR 12 is open")

    def test_history_since_is_by_age(self):
        for i in range(300):
            self.h.add({"id": f"n{i}", "ts": time.time() - i, "text": "x"})
        self.h.add({"id": "old", "ts": time.time() - 5 * 86400, "text": "x"})
        self.assertIn("old", [r["id"] for r in self.h.since(time.time() - 6 * 86400)])
        self.assertNotIn("old", [r["id"] for r in self.h.since(time.time() - 4 * 86400)])

    def test_skips_answered_running_archived_and_own_runs(self):
        self.ask("a1", answered=True)
        self.session("a1")
        blocked = {"status_category": "blocked", "needs_action": "check it", "summarizes_uuid": "u1"}
        self.session("r1", ago=5, summary=blocked)                       # still working
        self.session("x1", summary=blocked, archived=True)
        self.session("o1", summary=blocked, cwd=voiced.data_dir())        # the summarizer's own folder
        self.session("t1", summary=blocked, cwd=Path(tempfile.gettempdir()) / "pytest-of-y" / "t")
        self.session("old", summary={**blocked, "summarizes_uuid": "u0"})  # summary is about an older turn
        self.assertEqual(self.scan(), [])

    def test_open_hook_call_wins_and_new_turn_replaces(self):
        blocked = {"status_category": "blocked", "needs_action": "pick a plan", "summarizes_uuid": "u1"}
        self.session("s3", summary=blocked)
        self.h.add({"id": "hook1", "ts": time.time() - 500, "session_id": "s3", "cwd": str(self.repo), "text": "x",
                    "decision": {"question": "Plan A or B?", "options": ["A", "B"]}})
        self.assertEqual(self.scan(), [])
        self.h.update("hook1", answer="A")
        self.session("s3", summary={**blocked, "summarizes_uuid": "u9"}, uuid="u9")
        rows = self.scan()
        self.assertEqual(len(rows), 1)
        self.assertGreater(rows[0]["ts"], self.h.get("hook1")["ts"])


class ThreadNameTests(unittest.TestCase):
    def test_desktop_title_rename_generic_and_cli_summary(self):
        root = Path(tempfile.mkdtemp())
        d = root / "a" / "b"
        d.mkdir(parents=True)
        f = d / "local_1.json"
        sid = "11111111-2222-3333-4444-555555555555"
        f.write_text(json.dumps({"cliSessionId": sid, "title": "Design System"}), encoding="utf-8")
        self.assertEqual(voiced.thread_title(sid, root=root), "Design System")
        f.write_text(json.dumps({"cliSessionId": sid, "title": "Design System v2"}), encoding="utf-8")
        self.assertEqual(voiced.thread_title(sid, root=root), "Design System v2")    # a rename shows
        f.write_text(json.dumps({"cliSessionId": sid, "title": "Local session (from a project)"}), encoding="utf-8")
        self.assertEqual(voiced.thread_title(sid, root=root), "")                    # generic names: none
        tdir = Path(tempfile.mkdtemp())
        (tdir / "cli9.jsonl").write_text(json.dumps({"type": "summary", "summary": "Fix the \"login\" bug"}) + chr(10),
                                         encoding="utf-8")
        old = voiced.transcript_path
        voiced.transcript_path = lambda cwd, s, *a: tdir / f"{s}.jsonl"
        try:
            self.assertEqual(voiced.thread_title("cli9", root=root), 'Fix the "login" bug')
        finally:
            voiced.transcript_path = old

    def test_spoken_prefix_names_the_thread(self):
        item = {"project": "acme.app", "thread": "Design System", "text": "Done."}
        self.assertEqual(voiced.spoken_text(item), "From Design System, in acme. Done.")
        self.assertEqual(voiced.spoken_text({**item, "thread": "Acme App"}), "From acme app. Done.")
        self.assertEqual(voiced.spoken_text(item, say_source=False), "Done.")


class PinTests(unittest.TestCase):
    def test_pins_persist(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        st = voiced.Settings(path)
        st.update(pinned_projects=["acme.app", "acme.app", "go-getter-bot"], pinned_threads=["s1"],
                  active_hours=4)
        again = voiced.Settings(path)
        self.assertEqual(again.get("pinned_projects"), ["acme.app", "go-getter-bot"])
        self.assertEqual(again.get("pinned_threads"), ["s1"])
        self.assertEqual(again.get("active_hours"), 4)
        again.get("pinned_projects").append("x")                       # a copy: the store is not changed
        self.assertEqual(again.get("pinned_projects"), ["acme.app", "go-getter-bot"])
        st.update(pinned_projects="not a list")
        self.assertEqual(voiced.Settings(path).get("pinned_projects"), ["acme.app", "go-getter-bot"])

    def test_pinned_replies_play_first(self):
        h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        st = voiced.Settings()
        st.update(pinned_projects=["star"], summaries=False)
        vq = voiced.VoiceQueue(h, fake_synth, FakePlayer, settings=st)
        vq.say("one", "C:/x/plain", "a")
        vq.say("two", "C:/x/star", "b")
        vq.say("three", "C:/x/plain2", "c")
        vq.say("four", "C:/x/star", "d")
        self.assertEqual([i["text"] for i in vq.queue], ["two", "four", "one", "three"])
        call = {"id": "z", "project": "star", "decision": {"question": "?"}, "session_id": "e"}
        with vq._cv:
            vq._enqueue(call)
        self.assertEqual(vq.queue[0]["id"], "z")                      # a pinned call goes before pinned replies
        vq.stop()

    def test_active_sessions(self):
        root = Path(tempfile.mkdtemp())
        d = root / "a" / "b"
        d.mkdir(parents=True)
        now = time.time() * 1000
        for n, (typed, focused) in enumerate(((now - 600e3, 0), (0, now - 1800e3), (now - 5 * 3600e3, 0))):
            (d / f"local_{n}.json").write_text(json.dumps({"cliSessionId": f"s{n}", "cwd": f"C:/x/p{n}",
                                                           "latestUserFrameAt": typed, "lastFocusedAt": focused}),
                                               encoding="utf-8")
        self.assertEqual(voiced.active_sessions(2, root=root), {"s0": "p0", "s1": "p1"})
        self.assertEqual(voiced.active_sessions(0, root=root), {})


class WriteErrorTests(unittest.TestCase):
    """A data file that cannot be written leaves a trace (write-errors.txt, the counter, /state), never silence."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        old = os.environ.get("VOICED_DATA")
        os.environ["VOICED_DATA"] = str(self.d)
        self.addCleanup(lambda: os.environ.__setitem__("VOICED_DATA", old) if old else os.environ.pop("VOICED_DATA"))
        self.n = voiced.WRITE_ERRORS["count"]
        voiced._WRITE_NOTED.clear()  # each test sees its first note

    def errors(self):
        f = self.d / "write-errors.txt"
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def test_history_write_failure_is_recorded_and_rows_stay(self):
        bad = self.d / "h.jsonl"
        bad.mkdir()                                        # a folder where the file should be: every write fails
        h = voiced.History(bad)
        h.add({"id": "a", "ts": time.time(), "text": "kept"})
        h.update("a", status="spoken")
        self.assertEqual(h.get("a")["status"], "spoken")  # still in memory for the player
        h.flush()
        self.assertGreaterEqual(voiced.WRITE_ERRORS["count"] - self.n, 2)   # the read, then the appends (one batch or two)
        self.assertIn("could not write h.jsonl", self.errors())

    def test_log_failure_is_recorded(self):
        (self.d / "voiced.log").mkdir()
        voiced.log("hello there")
        self.assertIn("could not write voiced.log", self.errors())
        self.assertIn("lost: hello there", self.errors())
        self.assertIn("voiced.log", voiced.WRITE_ERRORS["last"])

    def test_settings_failure_is_recorded_and_the_change_holds(self):
        bad = self.d / "settings.json"
        bad.mkdir()
        st = voiced.Settings(bad)
        st.update(summaries=False)
        self.assertIs(st.get("summaries"), False)
        self.assertIn("could not write settings.json", self.errors())

    def test_one_torn_line_costs_only_that_line(self):
        p = self.d / "h.jsonl"
        good = [{"id": "a", "ts": time.time() - 9, "text": "one"}, {"id": "b", "ts": time.time(), "text": "two"}]
        p.write_text(json.dumps(good[0]) + "\n" + '{"id": "torn", "ts' + "\n" + json.dumps(good[1]) + "\n",
                     encoding="utf-8")
        h = voiced.History(p)
        self.assertEqual([r["id"] for r in h.items], ["a", "b"])
        self.assertTrue(h.flush())
        self.assertEqual(len(voiced.History(p).items), 2)            # the rewrite kept both
        self.assertIn("h.jsonl line 2 unreadable", (self.d / "voiced.log").read_text(encoding="utf-8"))

    def test_a_lost_row_is_written_back_by_the_next_write(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        real = voiced.Path.open
        fail = [True]

        def flaky(path, *a, **k):
            if fail[0] and path == p and a[:1] == ("a",):
                raise PermissionError("locked")
            return real(path, *a, **k)
        self.assertTrue(h.flush())                                 # the start-up rewrite is done
        voiced.Path.open = flaky
        try:
            h.add({"id": "a", "ts": time.time(), "text": "lost once"})
            for _ in range(200):                                   # the writer tries the append (and fails)
                if voiced.WRITE_ERRORS["count"] > self.n:
                    break
                time.sleep(0.01)
            self.assertGreater(voiced.WRITE_ERRORS["count"], self.n)
        finally:
            voiced.Path.open = real
        h.add({"id": "b", "ts": time.time(), "text": "next"})
        self.assertTrue(h.flush())
        self.assertEqual([r["id"] for r in voiced.History(p).items], ["a", "b"])

    def test_an_unreadable_file_is_never_rewritten(self):
        p = self.d / "h.jsonl"
        p.write_text(json.dumps({"id": "old", "ts": time.time() - 5, "text": "keep me"}) + "\n", encoding="utf-8")
        real = voiced.Path.open
        voiced.Path.open = lambda path, *a, **k: (_ for _ in ()).throw(PermissionError("locked")) \
            if path == p and not a else real(path, *a, **k)
        try:
            h = voiced.History(p)                                  # a short lock at start: nothing read
        finally:
            voiced.Path.open = real
        h.add({"id": "new", "ts": time.time(), "text": "added"})
        h.prune()
        self.assertTrue(h.flush())
        self.assertEqual([r["id"] for r in voiced.History(p).items], ["old", "new"])

    def test_a_slow_rewrite_does_not_block_readers(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        h.add({"id": "old", "ts": time.time() - 30 * 86400, "text": "gone by prune"})
        h.add({"id": "keep", "ts": time.time(), "text": "kept"})
        self.assertTrue(h.flush())
        tmp = p.with_suffix(".tmp")
        entered, release = threading.Event(), threading.Event()
        real = voiced.Path.open

        def slow(path, *a, **k):
            if path == tmp:
                entered.set()
                release.wait(10)                                   # a disk that takes its time
            return real(path, *a, **k)
        voiced.Path.open = slow
        self.addCleanup(setattr, voiced.Path, "open", real)
        t0 = time.monotonic()
        h.prune()                                                  # prune owes a full rewrite: the writer does it
        self.assertTrue(entered.wait(5))
        self.assertEqual(h.get("keep")["text"], "kept")            # the Tk thread's reads do not wait
        self.assertEqual([r["id"] for r in h.since(0)], ["keep"])
        h.add({"id": "new", "ts": time.time(), "text": "while writing"})  # queued, written after the rewrite
        h.update("keep", status="spoken")
        self.assertLess(time.monotonic() - t0, 1)
        self.assertFalse(h.flush(timeout=0.2))                     # still writing: flush says so, it does not hang
        release.set()
        self.assertTrue(h.flush())
        again = voiced.History(p)
        self.assertEqual([r["id"] for r in again.items], ["keep", "new"])
        self.assertEqual(again.get("keep")["status"], "spoken")

    def test_failed_rewrites_retry_at_most_once_a_minute(self):
        p = self.d / "h.jsonl"
        tmp = p.with_suffix(".tmp")
        real = voiced.Path.open
        tries = []

        def no_tmp(path, *a, **k):
            if path == tmp:
                tries.append(time.time())
                raise PermissionError("locked")
            return real(path, *a, **k)
        voiced.Path.open = no_tmp
        self.addCleanup(setattr, voiced.Path, "open", real)
        real_failed = voiced.write_failed
        held = []
        voiced.write_failed = lambda *a, **k: (held.append(h_ref[0]._lock.locked() if h_ref else False),
                                               real_failed(*a, **k))
        self.addCleanup(setattr, voiced, "write_failed", real_failed)
        h_ref: list = []
        h = voiced.History(p)                                      # the start-up rewrite fails
        h_ref.append(h)
        self.assertTrue(wait(lambda: len(held) == 1))
        self.assertEqual(len(tries), 1)
        for n in range(5):
            h.add({"id": f"r{n}", "ts": time.time(), "text": "row"})
        self.assertTrue(wait(lambda: p.exists() and len(p.read_text(encoding="utf-8").splitlines()) == 5))
        self.assertEqual(len(tries), 1)                            # no rewrite per row within the minute
        h._rewrite_failed_at -= voiced.History.REWRITE_RETRY_S + 1   # a minute later
        h.add({"id": "r5", "ts": time.time(), "text": "row"})
        self.assertTrue(wait(lambda: len(held) == 2))
        self.assertEqual(len(tries), 2)                            # one more try
        self.assertFalse(any(held))                                # write_failed never ran under History._lock

    def test_a_failed_rewrite_still_appends_the_rows_it_took(self):
        p = self.d / "h.jsonl"
        tmp = p.with_suffix(".tmp")
        h = voiced.History(p)
        h.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertTrue(h.flush())
        real = voiced.Path.open
        in_append, c_queued = threading.Event(), threading.Event()

        def broken(path, *a, **k):
            if path == tmp:
                raise PermissionError("locked")                    # every full rewrite fails
            if path == p and a[:1] == ("a",) and not in_append.is_set():
                in_append.set()
                c_queued.wait(5)                                   # c is queued while b's append fails
                raise PermissionError("locked")                    # b is lost: the file owes a rewrite
            return real(path, *a, **k)
        voiced.Path.open = broken
        self.addCleanup(setattr, voiced.Path, "open", real)
        h.add({"id": "b", "ts": time.time(), "text": "two"})
        self.assertTrue(in_append.wait(5))
        h.add({"id": "c", "ts": time.time(), "text": "three"})     # taken with the next rewrite's snapshot
        c_queued.set()
        self.assertFalse(h.flush())                                # the rewrite is still owed: flush says so
        on_disk = [json.loads(line)["id"] for line in p.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(on_disk, ["a", "c"])                      # the failed rewrite did not take c with it
        voiced.Path.open = real
        self.assertTrue(h.flush())                                 # the disk is back: the rewrite catches up
        self.assertEqual([r["id"] for r in voiced.History(p).items], ["a", "b", "c"])

    def test_tk_thread_callers_never_touch_the_file(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        h.add({"id": "old", "ts": time.time() - 30 * 86400, "text": "pruned"})
        h.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertTrue(h.flush())
        real = voiced.Path.open
        opened = []

        def slow(path, *a, **k):
            if path in (p, p.with_suffix(".tmp")):
                opened.append(threading.current_thread())
                time.sleep(0.3)                                    # a slow disk
            return real(path, *a, **k)
        voiced.Path.open = slow
        self.addCleanup(setattr, voiced.Path, "open", real)
        t0 = time.monotonic()
        h.update("a", dismissed=True)                              # what player.py does on a click
        h.add({"id": "b", "ts": time.time(), "text": "two"})
        h.prune()
        h.update("b", answer="Yes")
        self.assertLess(time.monotonic() - t0, 0.2)                # none of them waited on the disk
        self.assertTrue(h.flush())
        self.assertTrue(opened)
        self.assertNotIn(threading.main_thread(), opened)
        self.assertEqual({t.name for t in opened}, {"history-writer"})
        again = voiced.History(p)
        self.assertEqual([r["id"] for r in again.items], ["a", "b"])
        self.assertEqual((again.get("a")["dismissed"], again.get("b")["answer"]), (True, "Yes"))

    def test_flush_waits_until_written(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        self.assertTrue(h.flush())
        real = voiced.Path.open

        def slow(path, *a, **k):
            if path == p:
                time.sleep(0.2)
            return real(path, *a, **k)
        voiced.Path.open = slow
        self.addCleanup(setattr, voiced.Path, "open", real)
        for n in range(3):
            h.add({"id": f"r{n}", "ts": time.time(), "text": "row"})
        self.assertTrue(h.flush(timeout=5))
        self.assertEqual(len(p.read_text(encoding="utf-8").splitlines()), 3)
        self.assertTrue(h.flush(timeout=0))                        # nothing left: returns at once

    def test_a_non_oserror_marks_the_file_behind(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        self.assertTrue(h.flush())
        real_json = voiced.json
        bad = [True]

        class J:
            loads = staticmethod(json.loads)

            @staticmethod
            def dumps(*a, **k):
                if bad[0] and isinstance(a[0], dict) and a[0].get("text") == "only once":  # other threads use json too
                    bad[0] = False
                    raise TypeError("Object of type X is not JSON serializable")
                return json.dumps(*a, **k)
        voiced.json = J
        self.addCleanup(setattr, voiced, "json", real_json)
        h.add({"id": "a", "ts": time.time(), "text": "only once"})  # its append raises TypeError
        self.assertTrue(wait(lambda: "TypeError" in self.errors()))  # recorded, not dropped silently
        self.assertTrue(h.flush())
        self.assertFalse(h._dirty)
        voiced.json = real_json
        again = voiced.History(p)
        self.assertEqual([r["id"] for r in again.items], ["a"])    # only a rewrite could have put it back
        self.assertTrue(again.flush())                             # its start-up compaction is done before b
        h.add({"id": "b", "ts": time.time(), "text": "two"})       # the writer is still alive
        self.assertTrue(h.flush())
        self.assertEqual([r["id"] for r in voiced.History(p).items], ["a", "b"])

    def test_a_brief_lock_at_start_is_retried(self):
        p = self.d / "h.jsonl"
        p.write_text(json.dumps({"id": "old", "ts": time.time() - 5, "text": "keep me"}) + "\n", encoding="utf-8")
        real = voiced.Path.open
        locked = [1]                                               # the first read fails, the second works

        def brief(path, *a, **k):
            if path == p and not a and locked[0]:
                locked[0] -= 1
                raise PermissionError("locked")
            return real(path, *a, **k)
        voiced.Path.open = brief
        self.addCleanup(setattr, voiced.Path, "open", real)
        h = voiced.History(p)
        self.assertEqual([r["id"] for r in h.items], ["old"])
        self.assertFalse(h._unread)
        self.assertNotIn("(read)", self.errors())

    def test_close_runs_even_when_the_window_raises(self):
        real = voiced.Path.open
        paths = []

        def slow(path, *a, **k):
            if path in paths and a[:1] == ("a",):
                time.sleep(0.3)                                    # rows are still queued when the window dies
            return real(path, *a, **k)
        voiced.Path.open = slow
        self.addCleanup(setattr, voiced.Path, "open", real)
        for stop_fails in (False, True):
            p = self.d / f"h{int(stop_fails)}.jsonl"
            paths.append(p)
            h = voiced.History(p)
            self.assertTrue(h.flush())
            calls = []

            def stop():
                calls.append("stop")
                if stop_fails:
                    raise OSError("stop failed too")
            vq = type("VQ", (), {"stop": staticmethod(stop)})()
            server = type("S", (), {"shutdown": staticmethod(lambda: calls.append("shutdown"))})()

            def run():
                for n in range(3):
                    h.add({"id": f"r{n}", "ts": time.time(), "text": "row"})
                raise RuntimeError("Tk loop died")
            with self.assertRaises(RuntimeError):                  # the window's error, not the later stop error
                voiced.run_then_close(run, vq, server, h)
            self.assertEqual(calls, ["stop", "shutdown"])          # each step runs even when the one before raised
            log = (self.d / "voiced.log").read_text(encoding="utf-8")
            self.assertIn("Tk loop died", log)                     # under pythonw only the log shows either
            self.assertEqual("vq.stop failed" in log, stop_fails)  # the stop error is recorded, not lost
            self.assertTrue(h._closed)                             # close ran last
            self.assertIsNone(h._writer)
            self.assertEqual([r["id"] for r in voiced.History(p).items], ["r0", "r1", "r2"])

    def test_without_a_window_error_the_first_shutdown_error_propagates(self):
        h = voiced.History(self.d / "h.jsonl")
        calls = []

        def fail(name):
            def f(**_):
                calls.append(name)
                raise OSError(name + " failed")
            return f
        vq = type("VQ", (), {"stop": staticmethod(fail("stop"))})()
        server = type("S", (), {"shutdown": staticmethod(fail("shutdown"))})()
        with self.assertRaisesRegex(OSError, "stop failed"):
            voiced.run_then_close(lambda: None, vq, server, h)
        self.assertEqual(calls, ["stop", "shutdown"])
        self.assertTrue(h._closed)
        log = (self.d / "voiced.log").read_text(encoding="utf-8")
        self.assertIn("vq.stop failed", log)
        self.assertIn("server.shutdown failed", log)

        h2 = voiced.History(self.d / "h2.jsonl")
        h2.close = fail("close")                                   # history.close raising is recorded too
        quiet = type("Q", (), {"stop": staticmethod(lambda: None), "shutdown": staticmethod(lambda: None)})()
        with self.assertRaisesRegex(OSError, "close failed"):
            voiced.run_then_close(lambda: None, quiet, quiet, h2)
        self.assertIn("history.close failed", (self.d / "voiced.log").read_text(encoding="utf-8"))

    def test_a_write_stuck_after_close_does_not_hang_close_or_flush(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        h.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertTrue(h.close())
        real = voiced.Path.open
        hold, entered, gate = [True], threading.Event(), threading.Event()

        def hung(path, *a, **k):
            if path == p and hold[0]:                              # the first write after close hangs (a dead share)
                hold[0] = False
                entered.set()
                gate.wait(10)
            return real(path, *a, **k)
        voiced.Path.open = hung
        self.addCleanup(setattr, voiced.Path, "open", real)
        self.addCleanup(gate.set)
        stuck = threading.Thread(target=h.add, args=({"id": "b", "ts": time.time(), "text": "two"},),
                                 name="watch_answers", daemon=True)
        stuck.start()
        self.assertTrue(entered.wait(5))
        t0 = time.monotonic()
        for row in ("c", "d"):                                     # other daemon threads queue and return
            t = threading.Thread(target=h.add, args=({"id": row, "ts": time.time(), "text": row},), daemon=True)
            t.start()
            t.join(1)
            self.assertFalse(t.is_alive())
        h.update("a", status="spoken")                             # the Tk thread too
        self.assertLess(time.monotonic() - t0, 0.5)
        t0 = time.monotonic()
        self.assertFalse(h.close(timeout=0.5))                     # the shutdown close: bounded, says so
        self.assertLess(time.monotonic() - t0, 1.0)
        t0 = time.monotonic()
        self.assertFalse(h.flush(timeout=0.5))
        self.assertLess(time.monotonic() - t0, 1.0)
        gate.set()                                                 # the disk comes back
        stuck.join(5)
        self.assertFalse(stuck.is_alive())
        self.assertTrue(h.flush(timeout=5))
        ids = [json.loads(line)["id"] for line in p.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(ids[-4:], ["b", "c", "d", "a"])           # file order = queue order
        again = voiced.History(p)
        self.assertEqual(again.items, h.items)

    def test_many_threads_writing_after_close_match_memory(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        self.assertTrue(h.close())

        def work(n):
            for i in range(25):
                rid = f"t{n}-{i}"
                h.add({"id": rid, "ts": time.time(), "text": rid})
                h.update(rid, status="spoken", n=i)
                if i % 5 == 0:
                    h.update(f"t{n}-0", last=i)
        threads = [threading.Thread(target=work, args=(n,), daemon=True) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        self.assertTrue(h.flush(timeout=5))
        again = voiced.History(p)
        self.assertEqual(len(h.items), 200)
        self.assertEqual(sorted(again.items, key=lambda r: r["id"]), sorted(h.items, key=lambda r: r["id"]))

    def test_rows_changed_after_close_are_written_by_their_caller(self):
        p = self.d / "h.jsonl"
        h = voiced.History(p)
        h.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertTrue(h.close())
        self.assertIsNone(h._writer)
        real = voiced.Path.open
        writers = []

        def spy(path, *a, **k):
            if path in (p, p.with_suffix(".tmp")):
                writers.append(threading.current_thread().name)
            return real(path, *a, **k)
        voiced.Path.open = spy
        self.addCleanup(setattr, voiced.Path, "open", real)

        def late():                                                # a daemon thread still at work after shutdown
            h.add({"id": "b", "ts": time.time(), "text": "two"})
            h.update("a", status="spoken")
        t = threading.Thread(target=late, name="watch_answers")
        t.start()
        t.join(5)
        self.assertEqual(set(writers), {"watch_answers"})          # on the caller's thread, no writer started
        self.assertIsNone(h._writer)
        again = voiced.History(p)                                  # on disk when add/update returned
        self.assertEqual([r["id"] for r in again.items], ["a", "b"])
        self.assertEqual(again.get("a")["status"], "spoken")
        self.assertTrue(h.flush(timeout=0))                        # nothing left; flush after close does not hang

    def test_flush_is_false_while_a_rewrite_is_owed(self):
        p = self.d / "h.jsonl"
        tmp = p.with_suffix(".tmp")
        real = voiced.Path.open
        down = [True]

        def no_tmp(path, *a, **k):
            if path == tmp and down[0]:
                raise PermissionError("locked")                    # every full rewrite fails
            return real(path, *a, **k)
        voiced.Path.open = no_tmp
        self.addCleanup(setattr, voiced.Path, "open", real)
        h = voiced.History(p)                                      # its start-up rewrite fails
        h.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertFalse(h.flush())                                # the one last try failed: still owed
        self.assertTrue(h._dirty)
        down[0] = False
        self.assertTrue(h.flush())                                 # the disk is back
        self.assertFalse(h._dirty)
        down[0] = True
        with h._lock:
            h._dirty = True
        self.assertFalse(h.close())                                # close says so as well
        down[0] = False
        self.assertTrue(h.flush())                                 # after close the caller writes it
        self.assertEqual([r["id"] for r in voiced.History(p).items], ["a"])

    def test_rewrite_retry_ignores_a_wall_clock_jump_back(self):
        p = self.d / "h.jsonl"
        tmp = p.with_suffix(".tmp")
        real = voiced.Path.open
        tries = []

        def first_fails(path, *a, **k):
            if path == tmp:
                tries.append(time.monotonic())
                if len(tries) == 1:
                    raise PermissionError("locked")
            return real(path, *a, **k)
        voiced.Path.open = first_fails
        self.addCleanup(setattr, voiced.Path, "open", real)
        real_time = voiced.time
        jumped = type("T", (), {"time": staticmethod(lambda: real_time.time() - 3600),  # the clock goes back 1 h
                                "monotonic": staticmethod(real_time.monotonic),
                                "sleep": staticmethod(real_time.sleep)})
        voiced.History.REWRITE_RETRY_S, old_retry = 0.5, voiced.History.REWRITE_RETRY_S
        self.addCleanup(setattr, voiced.History, "REWRITE_RETRY_S", old_retry)
        h = voiced.History(p)                                      # the start-up rewrite fails
        self.assertTrue(wait(lambda: len(tries) == 1))
        voiced.time = jumped
        self.addCleanup(setattr, voiced, "time", real_time)
        self.assertTrue(wait(lambda: len(tries) == 2, 3))          # retried on schedule, not an hour later
        self.assertGreaterEqual(tries[1] - tries[0], 0.45)
        self.assertTrue(wait(lambda: not h._dirty))
        voiced.time = type("T", (), {"time": staticmethod(real_time.time), "monotonic": staticmethod(lambda: 5.0),
                                     "sleep": staticmethod(real_time.sleep)})  # a machine booted seconds ago
        fresh = voiced.History(self.d / "fresh.jsonl")
        fresh.add({"id": "a", "ts": time.time(), "text": "one"})
        self.assertTrue(wait(lambda: not fresh._dirty and not fresh._pending and not fresh._busy))  # due at once
        voiced.time = real_time

    def test_notes_are_rate_limited_but_every_failure_counts(self):
        for _ in range(5):
            voiced.write_failed("busy.json", OSError("locked"))
        self.assertEqual(voiced.WRITE_ERRORS["count"] - self.n, 5)
        self.assertEqual(self.errors().count("busy.json"), 1)

    def test_state_shows_the_count(self):
        vq = voiced.VoiceQueue(voiced.History(self.d / "ok.jsonl"), fake_synth, FakePlayer, settings=voiced.Settings())
        self.addCleanup(vq.stop)
        voiced.write_failed("x.json", OSError("disk full"))
        self.assertEqual(vq.state()["write_errors"]["count"], voiced.WRITE_ERRORS["count"])
        self.assertIn("disk full", vq.state()["write_errors"]["last"])


SID = "11111111-2222-3333-4444-555555555555"


def slow_disk(test):
    """Every session-file lookup takes 0.5 s (a cold or busy disk), on a temp APPDATA with one session."""
    root = Path(tempfile.mkdtemp())
    d = root / "Claude" / "claude-code-sessions" / "a" / "b"
    d.mkdir(parents=True)
    (d / "local_1.json").write_text(json.dumps({"cliSessionId": SID, "cwd": "C:/x/p1", "title": "Slow Disk",
                                                "latestUserFrameAt": time.time() * 1000}), encoding="utf-8")
    old = os.environ.get("APPDATA"), voiced._desktop_files, voiced.source_of

    def reset():
        voiced._THREADS.clear()
        voiced._DESKTOP_MAP[:] = [0.0, {}]
        voiced._ACTIVE[:] = [0.0, 0.0, {}]

    def restore():
        settle(pump=getattr(test, "pump_once", None))
        os.environ["APPDATA"] = old[0] or ""
        voiced._desktop_files, voiced.source_of = old[1], old[2]
        reset()
    def files(*a, **k):  # slow when it reads the disk, not when it answers from its cache
        if time.time() - voiced._DESKTOP_MAP[0] >= 30:
            time.sleep(0.5)
        return old[1](*a, **k)

    def source(*a, **k):
        time.sleep(0.5)
        return old[2](*a, **k)
    os.environ["APPDATA"] = str(root)
    voiced._desktop_files, voiced.source_of = files, source
    reset()
    test.addCleanup(restore)


def settle(secs=5.0, pump=None):
    """Wait until the background lookups are done. With a window, pump its events meanwhile: a lookup thread
    that garbage-collects a Tk image waits for the window's loop to delete it."""
    end = time.time() + secs
    while voiced._LATER_KEYS and time.time() < end:
        (pump or (lambda: None))()
        time.sleep(0.02)
    return not voiced._LATER_KEYS


class OffThreadLookupTests(unittest.TestCase):
    """The player's window asks with wait=False: a slow disk delays a title, never the window (the 3 s freezes)."""

    def test_title_never_waits_for_the_disk(self):
        slow_disk(self)
        t0 = time.perf_counter()
        self.assertEqual(voiced.thread_title(SID, wait=False), "")
        self.assertLess(time.perf_counter() - t0, 0.1)
        self.assertTrue(settle())
        self.assertEqual(voiced.thread_title(SID, wait=False), "Slow Disk")  # the lookup landed in the cache

    def test_active_sessions_never_wait_for_the_disk(self):
        slow_disk(self)
        t0 = time.perf_counter()
        self.assertEqual(voiced.active_sessions(2, wait=False), {})
        voiced.active_sessions(2, wait=False)                                  # asked again: one lookup, not two
        self.assertLess(time.perf_counter() - t0, 0.1)
        self.assertTrue(settle())
        self.assertEqual(voiced.active_sessions(2, wait=False), {SID: "p1"})

    def test_a_bad_lookup_does_not_stop_the_next(self):
        voiced._later(("boom",), lambda: 1 / 0)
        self.assertTrue(settle())
        got = []
        voiced._later(("ok",), got.append, 1)
        self.assertTrue(settle())
        self.assertEqual(got, [1])


class SingleDaemonTests(unittest.TestCase):
    def test_second_daemon_cannot_bind(self):
        srv = voiced.make_server(None, 0)
        port = srv.server_address[1]
        try:
            with self.assertRaises(OSError):
                voiced.make_server(None, port)
        finally:
            srv.server_close()


class DesktopLinkTests(unittest.TestCase):
    def test_maps_cli_session_to_app_session(self):
        root = Path(tempfile.mkdtemp())
        d = root / "acct" / "org"
        d.mkdir(parents=True)
        (d / "local_aaaa1111-0000-0000-0000-000000000000.json").write_text(
            '{"sessionId":"local_aaaa1111-0000-0000-0000-000000000000",'
            '"cliSessionId":"12345678-0f5c-47a9-8666-0123456789ab","cwd":"C:\\\\x"}')
        voiced._DESKTOP_IDS.clear()
        self.assertEqual(voiced.desktop_session_id("12345678-0f5c-47a9-8666-0123456789ab", root),
                         "local_aaaa1111-0000-0000-0000-000000000000")
        self.assertEqual(voiced.desktop_session_id("99999999-0f5c-47a9-8666-0123456789ab", root), "")


class SettingsTests(unittest.TestCase):
    def test_saved_validated_and_applied(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        st = voiced.Settings(path)
        self.assertEqual(st.get("text_size"), 1.0)
        st.update(text_size=1.3, speed=7, voice="nope", say_source=False, bogus=1)
        again = voiced.Settings(path)
        self.assertEqual(again.get("text_size"), 1.3)
        self.assertEqual(again.get("speed"), 1.0)          # not an allowed value: ignored
        self.assertEqual(again.get("say_source"), False)
        self.assertEqual(voiced.spoken_text({"project": "x", "text": "Done."}, say_source=False), "Done.")
        again.reset()
        self.assertEqual(voiced.Settings(path).get("text_size"), 1.0)

    def test_appearance_settings(self):
        st = voiced.Settings(Path(tempfile.mkdtemp()) / "settings.json")
        self.assertEqual((st.get("player_width"), st.get("theme"), st.get("minimized")), (1.0, "ember", False))
        st.update(player_width=1.4, theme="daylight", minimized=True)
        self.assertEqual((st.get("player_width"), st.get("theme"), st.get("minimized")), (1.4, "daylight", True))
        st.update(player_width=3, theme="neon", minimized="yes")    # not allowed: ignored
        self.assertEqual((st.get("player_width"), st.get("theme"), st.get("minimized")), (1.4, "daylight", True))

    def test_themes_complete_and_readable(self):
        import player
        keys = set(player.THEMES["ember"])
        def lum(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        for name, t in player.THEMES.items():
            self.assertEqual(set(t) - set(player.OPTIONAL), keys, name)
            def ratio(x, y):
                a, b = sorted((lum(x), lum(y)))
                return (b + 0.05) / (a + 0.05)
            for fg, bg in (("FAINT", "CARD"), ("EMBER", "CARD")):
                self.assertGreaterEqual(ratio(t[fg], t[bg]), 4.5, (name, fg))
            for end in t["ACC"] + t["ACC_HI"]:              # text on the filled answer buttons
                self.assertGreaterEqual(ratio(t["ACC_INK"], end), 4.5, (name, end))
        self.assertEqual(sorted(player.THEMES), sorted(voiced.SETTINGS_SCHEMA["theme"][0]))

    def test_background_setting_speaks_headless(self):
        st = voiced.Settings()
        vq = voiced.VoiceQueue(voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl"), fake_synth, FakePlayer,
                               settings=st)
        self.assertEqual(vq.say("x", cwd="C:/a", headless=True)["status"], "not spoken: headless run")
        st.update(speak_background=True)
        self.assertEqual(vq.say("x", cwd="C:/a", headless=True)["status"], "queued")


class SpeechTests(unittest.TestCase):
    def test_machine_output_detected(self):
        self.assertTrue(voiced.looks_machine('{"messages":[{"sender":"Boris","to":"Matt"}]}'))
        self.assertTrue(voiced.looks_machine("Traceback (most recent call last):"))
        self.assertFalse(voiced.looks_machine("I sent the draft to Gmail. You only need to review it."))

    def test_plain_speech_strips_code(self):
        t = voiced.plain_speech("Done. Ran `pytest -q` in C:\\x\\y.py.\n```json\n{\"a\":1}\n```\nYou need to approve the PR.")
        self.assertNotIn("{", t)
        self.assertNotIn("pytest", t)
        self.assertIn("approve the PR", t)

    def test_parse_summary(self):
        raw = 'Here: {"speak": true, "summary": "I fixed the login. Pick a backup option.", "decision": ' \
              '{"question": "Which backup?", "options": ["Nightly to Mac", "NAS only"], "recommended": 0}}'
        d = voiced.parse_summary(raw)
        self.assertEqual(d["decision"]["options"], ["Nightly to Mac", "NAS only"])
        self.assertEqual(d["decision"]["recommended"], 0)
        self.assertIsNone(voiced.parse_summary("no json"))
        one = voiced.parse_summary('{"summary": "ok", "decision": {"question": "q", "options": ["one"], "recommended": 5}}')
        self.assertEqual(one["decision"], {"question": "q", "options": [], "context": "", "recommended": None})  # open
        none = voiced.parse_summary('{"summary": "ok", "decisions": []}')
        self.assertIsNone(none["decision"])
        self.assertEqual(none["decisions"], [])

    def test_parse_several_questions(self):
        raw = ('{"speak": true, "summary": "Three things need you.", "decisions": ['
               '{"question": "Which backup?", "options": ["Nightly", "NAS only"], "recommended": 0},'
               '{"question": "What should the bucket be called?", "options": []},'
               '{"question": "Ship today?", "options": ["Yes", "No", "After review"], "recommended": 2},'
               '{"question": "", "options": ["x", "y"]}]}')
        d = voiced.parse_summary(raw)
        self.assertEqual([x["question"] for x in d["decisions"]],
                         ["Which backup?", "What should the bucket be called?", "Ship today?"])
        self.assertEqual(d["decision"]["question"], "Which backup?")
        self.assertEqual(d["decisions"][1]["options"], [])
        self.assertEqual(d["decisions"][2]["recommended"], 2)

    def test_desktop_answers_setting(self):
        st = voiced.Settings(None)
        self.assertEqual(st.get("desktop_answers"), "send")
        st.update(desktop_answers="nonsense")
        self.assertEqual(st.get("desktop_answers"), "send")
        st.update(desktop_answers="background")
        self.assertEqual(st.get("desktop_answers"), "background")
        # only replies from a thread open in the Claude app get typed in; others keep the background resume
        self.assertEqual(voiced.desktop_app_id({"host": {"kind": "terminal"}, "session_id": "x"}), "")
        self.assertEqual(set(voiced.DESKTOP_RESULT), {0, 1, 3, 4, 5, 6})

    def test_combined_answer(self):
        decs = [{"question": "Which backup?", "options": ["Nightly", "NAS"]}, {"question": "Name?", "options": []},
                {"question": "Ship?", "options": ["Yes", "No"]}]
        msg = voiced.combined_answer(decs, ["Nightly", None, "Yes"])
        self.assertIn("1. Which backup?\n   Answer: Nightly", msg)
        self.assertIn("2. Name?\n   Answer: " + voiced.SKIPPED, msg)
        self.assertIn("3. Ship?\n   Answer: Yes", msg)
        self.assertEqual(voiced.combined_answer(decs[:1], ["NAS"]), "NAS")
        # the review step's note goes last, labeled; an empty or blank note changes nothing
        noted = voiced.combined_answer(decs, ["Nightly", None, "Yes"], "  Also back up the wiki.\nThen ping me. ")
        self.assertTrue(noted.startswith(msg))
        self.assertTrue(noted.endswith("\n\nAlso: Also back up the wiki.\nThen ping me."))
        self.assertEqual(voiced.combined_answer(decs, ["Nightly", None, "Yes"], "  \n "), msg)
        self.assertEqual(voiced.combined_answer(decs[:1], [None], "Use the NAS"), voiced.SKIPPED + "\n\nAlso: Use the NAS")
        # cloud groups answer call by call: the note rides on the last real answer, or on the last call
        self.assertEqual(voiced.answers_with_note(["A", "B", None], "more"), ["A", "B\n\nAlso: more", None])
        self.assertEqual(voiced.answers_with_note([None, None], "more"), [None, voiced.SKIPPED + "\n\nAlso: more"])
        self.assertEqual(voiced.answers_with_note(["A", None], ""), ["A", None])
        self.assertEqual(voiced.decisions_of({"decision": decs[0]}), decs[:1])
        self.assertEqual(voiced.decisions_of({"decisions": decs, "decision": decs[0]}), decs)


class SummaryQueueTests(unittest.TestCase):
    def setUp(self):
        FakePlayer.log, FakePlayer.live, FakePlayer.max_live = [], 0, 0
        self.h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        self.calls = []

        def summarize(item):
            self.calls.append(item["message"])
            time.sleep(0.05)
            if item["message"].startswith("{"):
                return {"speak": False, "summary": "Raw email data.", "decision": None}
            return {"speak": True, "summary": "Summary of " + item["message"][:10], "decision":
                    {"question": "Go?", "options": ["Yes", "No"], "recommended": 0} if "?" in item["message"] else None}
        self.vq = voiced.VoiceQueue(self.h, fake_synth, FakePlayer, summarizer=summarize)
        threading.Thread(target=self.vq.run, daemon=True).start()
        threading.Thread(target=self.vq.summarize_loop, daemon=True).start()

    def tearDown(self):
        self.vq.stop()

    def test_speaks_summary_not_raw(self):
        self.vq.say("raw blurb", cwd="C:/a", message="First reply with lots of detail", entrypoint="cli")
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 1))
        self.assertIn("Summary of First repl", FakePlayer.log[0])
        self.assertNotIn("raw blurb", FakePlayer.log[0])

    def test_machine_output_is_not_spoken(self):
        it = self.vq.say("x", cwd="C:/a", message='{"messages": []}', entrypoint="cli")
        self.vq.say("y", cwd="C:/b", message="A normal reply", entrypoint="cli")
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 1))
        self.assertIn("A normal r", FakePlayer.log[0])
        self.assertTrue(wait(lambda: self.h.get(it["id"])["status"] == "not spoken: nothing to say"))

    def test_decision_kept(self):
        it = self.vq.say("x", cwd="C:/a", message="Should I merge?", entrypoint="cli")
        self.assertTrue(wait(lambda: (self.h.get(it["id"]) or {}).get("decision") is not None))
        self.assertEqual(self.h.get(it["id"])["decision"]["options"], ["Yes", "No"])
        self.assertEqual(len(self.h.get(it["id"])["decisions"]), 1)

    def test_burst_from_one_folder_is_grouped(self):
        self.vq.pause()
        self.vq.speak_headless = True
        for i in range(8):
            self.vq.say("x", cwd="C:/p/_timelog", session_id=f"s{i}", message=f"Run {i} done", entrypoint="sdk-cli")
        self.assertEqual(len(self.vq.state()["queue"]), 3)
        last = self.vq.state()["queue"][-1]
        self.assertEqual(last["group_count"], 6)
        self.vq.resume()
        self.assertTrue(wait(lambda: len(FakePlayer.log) == 3, 5))
        self.assertIn("6 replies", FakePlayer.log[-1])

    def test_two_threads_in_one_folder_never_group(self):
        """Grouping across sessions sent an answer to the wrong thread: each live thread keeps its own item."""
        self.vq.pause()
        for i in range(6):
            self.vq.say("x", cwd="C:/job-seeker", session_id=f"thread{i % 2}", message=f"Reply {i}?",
                        entrypoint="claude-desktop")
        q = self.vq.state()["queue"]
        self.assertEqual(len(q), 2)  # the newest reply of each thread
        self.assertEqual(sorted(self.h.get(i["id"])["message"] for i in q), ["Reply 4?", "Reply 5?"])
        self.assertTrue(all(i.get("group_count", 1) == 1 for i in q))
        self.assertTrue(wait(lambda: all((self.h.get(i["id"]) or {}).get("decision") for i in q)))
        for i in q:  # every call answers back to the session that asked it
            self.assertIn(i["session_id"], ("thread0", "thread1"))
            self.assertEqual(self.h.get(i["id"])["session_id"], i["session_id"])

    def test_newer_reply_replaces_older_from_same_thread(self):
        self.vq.pause()
        a = self.vq.say("x", cwd="C:/g", session_id="T", message="Old status?", entrypoint="claude-desktop")
        b = self.vq.say("x", cwd="C:/g", session_id="U", message="Other thread", entrypoint="claude-desktop")
        c = self.vq.say("x", cwd="C:/g", session_id="T", message="Four questions?", entrypoint="claude-desktop")
        ids = [i["id"] for i in self.vq.state()["queue"]]
        self.assertNotIn(a["id"], ids)
        self.assertIn(b["id"], ids)
        self.assertIn(c["id"], ids)
        self.assertEqual(self.h.get(a["id"])["status"], "not spoken: newer reply")
        self.assertEqual(c.get("group_count", 1), 1)

    def test_stale_summary_is_dropped(self):
        """A summary of an older message never lands on an item whose message (and session) moved on."""
        gate = threading.Event()

        def slow(item):
            if item["message"].startswith("old"):
                gate.wait(2)
            return {"speak": True, "summary": "Summary of " + item["message"][:6], "decision": None, "decisions": []}
        self.vq.stop()
        h = voiced.History(Path(tempfile.mkdtemp()) / "h.jsonl")
        vq = voiced.VoiceQueue(h, fake_synth, FakePlayer, summarizer=slow)
        threading.Thread(target=vq.summarize_loop, daemon=True).start()
        vq.pause()
        it = vq.say("x", cwd="C:/a", session_id="A", message="old reply", entrypoint="cli")
        time.sleep(0.2)  # the old summary is running
        with vq._cv:
            it.update(message="new reply", session_id="A2")
            vq._todo.append(it)
            vq._cv.notify_all()
        gate.set()
        self.assertTrue(wait(lambda: it.get("text") == "Summary of new re", 3))
        vq.stop()

    def test_loudness_envelope(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")
        import wave
        sr = 24000
        t = np.arange(sr) / sr
        x = np.concatenate([np.zeros(sr // 2), 0.5 * np.sin(2 * np.pi * 220 * t[: sr // 2])])
        path = Path(tempfile.mkdtemp()) / "e.wav"
        with wave.open(str(path), "w") as wf:
            wf.setnchannels(1), wf.setsampwidth(2), wf.setframerate(sr)
            wf.writeframes((x * 32767).astype(np.int16).tobytes())
        env = voiced.loudness_envelope(str(path))
        self.assertEqual(len(env), 25)  # one second at 25 frames per second
        self.assertLess(max(env[:10]), 0.05)
        self.assertGreater(min(env[15:]), 0.9)

    def test_answer_typed_in_the_thread_closes_the_call(self):
        root = Path(tempfile.mkdtemp())
        cwd = "C:\\.Projects\\go-getter-bot"
        d = root / "C---Projects-go-getter-bot"
        d.mkdir()
        t = d / "abc.jsonl"
        import datetime as dt
        iso = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).isoformat().replace("+00:00", "Z")
        call_ts = time.time() - 60
        lines = [{"type": "user", "timestamp": iso(call_ts - 30), "message": {"content": "earlier"}},
                 {"type": "assistant", "timestamp": iso(call_ts - 5), "message": {"content": [{"type": "text", "text": "1. A or B?"}]}},
                 {"type": "user", "timestamp": iso(call_ts + 5), "message": {"content": [{"type": "tool_result", "content": "x"}]}},
                 {"type": "user", "timestamp": iso(call_ts + 6), "isMeta": True, "message": {"content": "meta"}},
                 {"type": "user", "timestamp": iso(call_ts + 7), "message": {"content": "<command-name>/x</command-name>"}}]
        t.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        self.assertEqual(voiced.transcript_path(cwd, "abc", root), t)
        self.assertEqual(voiced.user_turn_after(t, call_ts), 0.0)  # tool results, meta and commands don't count
        with t.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": iso(call_ts + 20),
                                "message": {"content": [{"type": "text", "text": "1A, 2B"}]}}) + "\n")
        self.assertAlmostEqual(voiced.user_turn_after(t, call_ts), call_ts + 20, delta=1)
        t.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        with t.open("a", encoding="utf-8") as f:  # a project-started session: the answer arrives as a wake
            f.write(json.dumps({"type": "user", "timestamp": iso(call_ts + 30), "message": {"content": [
                {"type": "text", "text": '<wake reason="mention"><message>1A</message></wake>'}]}}) + "\n")
        self.assertAlmostEqual(voiced.user_turn_after(t, call_ts), call_ts + 30, delta=1)

    def test_headless_flag_from_hook(self):
        it = self.vq.say("x", cwd="C:/a", message="hi there friend", entrypoint="claude-desktop", headless=True)
        self.assertEqual(it["status"], "not spoken: headless run")

    def test_call_plays_before_plain_updates(self):
        self.vq.pause()
        a = self.vq.say("x", cwd="C:/a", message="Build finished fine", entrypoint="cli")
        b = self.vq.say("x", cwd="C:/b", message="Tests all pass now", entrypoint="cli")
        c = self.vq.say("x", cwd="C:/c", message="Should I deploy now?", entrypoint="cli")
        self.assertTrue(wait(lambda: all(i.get("ready") for i in self.vq.state()["queue"])))
        self.assertEqual([i["id"] for i in self.vq.state()["queue"]], [c["id"], a["id"], b["id"]])

    def test_quiet_project_goes_to_history_only(self):
        self.vq.pause()
        a = self.vq.say("x", cwd="C:/noisy", message="First update here", entrypoint="cli")
        self.vq.quiet_project(a["project"], 3600)
        self.assertEqual(self.vq.state()["queue"], [])
        b = self.vq.say("x", cwd="C:/noisy", message="Second update here", entrypoint="cli")
        self.assertEqual(b["status"], "not spoken: project muted")
        self.assertEqual(self.h.get(a["id"])["status"], "not spoken: project muted")


if __name__ == "__main__":
    unittest.main()
