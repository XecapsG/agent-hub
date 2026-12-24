"""Local dictation boundary. A fake recognizer on a temporary socket, no model and no audio kept."""
import base64
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from controller import gateway, speech
from controller.gateway import Gateway
from hub import machine
from hub.store import Problem
import ground

SOUND = base64.b64encode(b"\x01\x02"*800).decode()


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"speech.sock"
        self.enterContext(patch.object(speech, "SOCKET", self.path))
        self.received = []

    def serve(self, answer):
        server = self.enterContext(socket.socket(socket.AF_UNIX))
        server.bind(str(self.path))
        server.listen(1)

        def once():
            link, _ = server.accept()
            with link, link.makefile("rb") as data:
                size, = struct.unpack(">I", data.read(4))
                self.received.append(data.read(size))
                link.sendall(answer)
        thread = threading.Thread(target=once)
        thread.start()
        self.addCleanup(thread.join, 5)

    @unittest.skipUnless(machine.SOCKETS, ground.LINUX_ONLY)
    def test_words_come_back_for_exactly_the_sent_audio(self):
        self.serve(json.dumps({"text": "Hello there"}).encode()+b"\n")
        self.assertEqual(speech.transcribe(SOUND), "Hello there")
        self.assertEqual(self.received, [b"\x01\x02"*800])

    def test_repeated_instruction_is_not_speech(self):
        for echo in (speech.PROMPT, speech.PROMPT[:90], speech.TERMS, "Claude, Opus, Codex, Gemini, Agent, Sonnet, Tailscale."):
            self.assertEqual(speech.spoken(echo), "", echo)
        self.assertEqual(speech.spoken(f"{speech.PROMPT} Put the temperature into the top bar."), "Put the temperature into the top bar.")
        for said in ("Show Claude, Gemini and Codex.", "Take out the words Claude, Opus, Codex, Gemini, Agent and add the temperature.", "GPU"):
            self.assertEqual(speech.spoken(said), said)

    def test_stopped_or_broken_recognizer_is_explained(self):
        if not machine.SOCKETS:
            # At once and with what helps there. The page would wait for a recognizer that is only restarting.
            with self.assertRaisesRegex(Problem, r"Win \+ H") as refused:
                speech.transcribe(SOUND)
            self.assertEqual(refused.exception.status, 400)
            return
        with self.assertRaisesRegex(Problem, "does not respond"):
            speech.transcribe(SOUND)
        self.serve(b"")
        with self.assertRaisesRegex(Problem, "does not respond"):
            speech.transcribe(SOUND)

    def test_only_short_plain_audio_is_accepted(self):
        for bad in ("", "***", base64.b64encode(b"abc").decode(), base64.b64encode(bytes(speech.LIMIT+2)).decode()):
            with self.assertRaises(Problem):
                speech.transcribe(bad)

    def test_page_needs_a_live_ticket_and_reaches_no_controller(self):
        calls = []

        def run(payload):
            calls.append(payload)
            yield {"thread": "seat", "state": "idle"}
        web = Gateway(run)
        body = {"ticket": web.status("owner")["ticket"], "audio": SOUND}
        with patch.object(gateway.speech, "transcribe", return_value="Good") as local:
            self.assertEqual(web.voice("owner", body), {"text": "Good"})
            for actor, bad in (("other", body), ("owner", {**body, "ticket": "x"}), ("owner", {**body, "path": "/"}),
                               ("owner", {**body, "audio": 1})):
                with self.assertRaises(Problem):
                    web.voice(actor, bad)
            with self.assertRaisesRegex(Problem, "refresh"):
                web.voice("owner", {"ticket": "x", "sdp": "v=0"})
            self.assertEqual(local.call_count, 1)
        self.assertEqual(calls, [{}])

    def test_words_become_english_under_the_same_ticket(self):
        web = Gateway(lambda payload: iter([{"thread": "seat", "state": "idle"}]))
        body = {"ticket": web.status("owner")["ticket"], "text": "Good", "about": "host"}
        with patch.object(gateway.english, "prompt", return_value={"text": "Good", "by": "x"}) as turn:
            self.assertEqual(web.voice("owner", body, True)["text"], "Good")
            self.assertEqual(turn.call_args.args[:3], ("Good", True, False))
            for actor, bad in (("other", body), ("owner", {**body, "ticket": "x"}), ("owner", {**body, "audio": SOUND}), ("owner", {**body, "text": 1})):
                with self.assertRaises(Problem):
                    web.voice(actor, bad)
            # Words without a chat are never taken for the host's.
            with self.assertRaises(Problem) as refused:
                web.voice("owner", {k: v for k, v in body.items() if k != "about"})
            self.assertEqual((refused.exception.status, turn.call_count), (400, 1))
            # An answer on a card, by the host's gateway: the chat that asked decides who may read it.
            with patch.dict(gateway.english.SETTINGS, claude_only=["diary"]):
                for about, private in (("diary", True), ("host", False)):
                    web.voice("owner", {**body, "about": about})
                    self.assertEqual(turn.call_args.args[:3], ("Good", private, False))
                    web.voice("owner", {**body, "about": about, "spoken": "yes"})
                    self.assertEqual(turn.call_args.args[:3], ("Good", private, True))

    def test_report_is_one_line_of_numbers_and_a_device_name(self):
        good = {"outcome": "silent", "device": "Mic\nx", "seconds": 4, "peak": 0.0, "frames": 9, "pieces": 0, "inputs": 2,
                "muted": True, "switched": False, "known": True, "held": 0, "english": "off"}
        line = speech.report(good)
        self.assertNotIn("\n", line)
        self.assertEqual(json.loads(line)["peak"], 0.0)
        self.assertEqual(json.loads(speech.report({k: v for k, v in good.items() if k != "english"}))["english"], "unknown")
        for bad in ({**good, "text": "x"}, {**good, "outcome": "spoken words"}, {**good, "english": "spoken words"}, {**good, "peak": float("nan")},
                    {**good, "pieces": True}, {**good, "device": "x"*81}, []):
            with self.assertRaises(Problem):
                speech.report(bad)


if __name__ == "__main__":
    unittest.main()
