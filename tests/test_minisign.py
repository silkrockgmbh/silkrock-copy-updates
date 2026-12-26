"""scripts/minisign.py, the updater's signature."""

import base64
import json
import subprocess

from box import APP, TEST_KEY, TEST_PUBLIC_KEY, Box, python_with_scrypt

# What `tauri signer sign` (Tauri 1.6.3) wrote with the test key for a file of this name and text.
FILE, TEXT = "silkrock copy.app.tar.gz", "an update\n"
TAURIS = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVRQUh4bVY1VDYzaEY3YkJGbFJmZ3VEc0RkNVVQb1dXTmxrNDh5NUdtRy9lT0dhbEMwWGhzbmwra0oza0UwNUxBY2V1Nk8vZlN3T0JtRDgyaFRiWXVwaXAyM3NuTmFmaUFzPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4MTk3NzkyCWZpbGU6c2lsa3JvY2sgY29weS5hcHAudGFyLmd6ClVqSnJHU1lZM2ZKS2Z2OHVoY1VRUUtaakEyMjlXa0hvYlk1WDVhbUMyKzJ5VGUzWENsejJQcnp0cmtKdTlpdWtTeElmd2xqWWJzbU1lTXFZOWxBUEFBPT0K"


class Minisign(Box):
    def ask(self, code, *args):
        """Python code beside minisign.py (as m)."""
        head = f"import json, sys\nsys.path.insert(0, {str(self.root / 'scripts')!r})\nimport minisign as m\nargs = sys.argv[1:]\n"
        done = subprocess.run([python_with_scrypt(), "-B", "-c", head + code, *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        return json.loads(done.stdout)

    def test_accepts_what_tauri_signed_and_writes_the_same_with_version_and_processor(self):
        file = self.t / FILE
        file.write_text(TEXT)
        said = self.ask(
            """key = m.secret_key(args[0] + "%\\n")
ours, other = m.sign(key, args[2], "2.3.0", "x64"), m.digest("/dev/null")
print(json.dumps([(key[0], m.ed25519_sign(key[1], b"")[0]) == m.public_key(args[1]), ours] + [m.verify(args[1], s, d) for s in (args[3], ours) for d in (m.digest(args[2]), other)]))""",
            TEST_KEY, TEST_PUBLIC_KEY, file, TAURIS,
        )
        self.assertEqual([said[0], *said[2:]], [True, True, False, True, False])
        ours, theirs = (base64.b64decode(sig).decode().split("\n") for sig in (said[1], TAURIS))
        more = "\tversion:2.3.0\tarch:x64"
        self.assertEqual([len(line) for line in ours], [len(line) + (len(more) if i == 2 else 0) for i, line in enumerate(theirs)])
        self.assertEqual(ours[0], theirs[0])
        self.assertRegex(ours[2], rf"^trusted comment: timestamp:\d+\tfile:silkrock copy\.app\.tar\.gz{more}$")

    def test_nobody_changes_what_the_comment_says(self):
        file = self.t / FILE
        file.write_text(TEXT)
        sign = lambda *args: self.run_script("minisign.py", "sign", *args, python=python_with_scrypt(), TAURI_PRIVATE_KEY=TEST_KEY)
        for wrong in ((file,), ("2.3.0", file), ("2.3", "x64", file), ("2.3.0\tarch:aarch64", "x64", file), ("2.3.0", "intel", file), ("2.3.0", "x64", file, file)):
            self.assertEqual(sign(*wrong).returncode, 2, wrong)
        self.assertEqual(list(self.t.glob("*.sig")), [])
        self.assertEqual(sign("2.3.0", "x64", file).returncode, 0)
        ours = (self.t / f"{FILE}.sig").read_text()
        text = base64.b64decode(ours).decode()
        changed = [base64.b64encode(text.replace(old, new).encode()).decode() for old, new in (("2.3.0", "9.3.0"), ("x64", "aarch64"), ("\tversion:2.3.0\tarch:x64", ""))]
        said = self.ask("print(json.dumps([[m.verify(args[0], s, m.digest(args[1])), m.says(s).get('version'), m.says(s).get('arch')] for s in args[2:]]))", TEST_PUBLIC_KEY, file, ours, TAURIS, *changed)
        self.assertEqual(said, [[True, "2.3.0", "x64"], [True, None, None], [False, "9.3.0", "x64"], [False, "2.3.0", "aarch64"], [False, None, None]])

    def test_signs_as_rfc_8032_does(self):
        said = self.ask('print(json.dumps([x.hex() for x in m.ed25519_sign(bytes.fromhex(args[0]), b"\\x72")]))', "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        self.assertEqual(said, [
            "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
        ])

    def test_says_what_is_wrong_with_a_key(self):
        key = lambda value: self.run_script("minisign.py", "check-key", python=python_with_scrypt(), TAURI_PRIVATE_KEY=value)
        self.assertEqual(key(TEST_KEY).returncode, 0)
        # The same key with a flipped checksum opens no better than one with a password.
        comment, body = base64.b64decode(TEST_KEY).decode().split("\n")[:2]
        raw = bytearray(base64.b64decode(body))
        raw[-1] ^= 1
        locked = base64.b64encode(f"{comment}\n{base64.b64encode(raw).decode()}\n".encode()).decode()
        for value, why in (("", "is no key of `tauri signer generate`"), (locked, "does not open with an empty password")):
            done = key(value)
            self.assertEqual(done.returncode, 1)
            self.assertIn(why, done.stdout)
        # The key that installed apps really trust is another one.
        self.app(key=APP["key"])
        done = key(TEST_KEY)
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not the one installed apps trust", done.stdout)
