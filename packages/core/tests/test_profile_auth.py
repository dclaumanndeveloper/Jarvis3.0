import io
import json
import os
import subprocess
import sys
from pathlib import Path

from jarvis_core import profile_auth
from jarvis_core.profile_auth import AuthError, check_lock, handle, make_lock, verify
from regression_helpers import OfflineCase

SOURCE = Path(profile_auth.__file__).resolve().parents[1]


class ProfileAuthTests(OfflineCase):
    def test_the_lock_holds_a_salted_hash_and_never_the_password(self):
        lock = make_lock("senha-correta-1")
        self.assertEqual(set(lock), {"alg", "n", "r", "p", "salt", "hash"})
        self.assertNotIn("senha-correta-1", json.dumps(lock))
        self.assertNotEqual(make_lock("senha-correta-1")["salt"], lock["salt"])
        self.assertTrue(verify("senha-correta-1", lock))
        for wrong in ("senha-correta-2", "", "Senha-correta-1", "x" * 300, None):
            self.assertFalse(verify(wrong, lock))

    def test_weak_or_odd_passwords_and_tampered_locks_are_refused(self):
        for bad in ("curta", "x" * 257, "tem\x00controle", 12345678):
            with self.assertRaises(AuthError):
                make_lock(bad)
        lock = make_lock("senha-correta-1")
        for change in (
            {"alg": "md5"},
            {"n": 1024},
            {"n": 2**15 + 1},
            {"r": 1},
            {"salt": "!!!"},
            {"hash": lock["salt"]},
            {"extra": 1},
        ):
            with self.assertRaises(AuthError):
                check_lock({**lock, **change})

    def test_requests_have_an_exact_shape(self):
        lock = handle({"op": "hash", "password": "senha-correta-1"})["lock"]
        self.assertEqual(
            handle({"op": "verify", "password": "senha-correta-1", "lock": lock}),
            {"ok": True, "match": True},
        )
        for bad in ([], {"op": "hash"}, {"op": "hash", "password": "x" * 9, "log": True}):
            with self.assertRaises(AuthError):
                handle(bad)

    def test_the_worker_answers_one_line_and_never_echoes_the_password(self):
        out = io.StringIO()
        profile_auth.main(io.BytesIO(b'{"op": "hash", "password": "outra-senha-9"}'), out)
        answer = json.loads(out.getvalue())
        self.assertTrue(answer["ok"])
        self.assertNotIn("outra-senha-9", out.getvalue())
        out = io.StringIO()
        profile_auth.main(io.BytesIO(b"nao e json"), out)
        self.assertEqual(json.loads(out.getvalue()), {"ok": False, "error": "Pedido inválido."})
        environment = {**os.environ, "PYTHONPATH": str(SOURCE)}
        request = json.dumps({"op": "verify", "password": "outra-senha-9", "lock": answer["lock"]})
        result = subprocess.run(
            [sys.executable, "-m", "jarvis_core.profile_auth"],
            input=request.encode(),
            capture_output=True,
            env=environment,
            timeout=60,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout), {"ok": True, "match": True})
        self.assertNotIn(b"outra-senha-9", result.stdout + result.stderr)
