"""scripts/release.py beside a stand-in for GitHub: a release from what is asked for to what installed apps find, and everything somebody could try who may start one, or write here."""

import hashlib
import io
import json
import subprocess
import unittest
import zipfile

from box import NAME, REPO, REPOSITORY, Box, GitHub

SEVEN = ["latest.json", "silkrock.copy_2.3.0_aarch64.dmg", "silkrock.copy_2.3.0_x64.dmg", "silkrock.copy_aarch64.app.tar.gz", "silkrock.copy_aarch64.app.tar.gz.sig", "silkrock.copy_x64.app.tar.gz", "silkrock.copy_x64.app.tar.gz.sig"]
NOTES = '- "Sicherer" für Karten.\n- Faster `touch ran` $(touch ran).\n'
TOKEN = "a-token-of-this-job"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Release(Box):
    def setUp(self):
        super().setUp()
        self.github = GitHub(self)
        self.app(endpoints=[f"{self.github.url}/{REPOSITORY}/releases/latest/download/latest.json"])
        self.env.update(GITHUB_API_URL=self.github.url, GITHUB_OUTPUT=str(self.t / "output"), GITHUB_SHA="main-2", TAG="v2.3.0", DRY_RUN="false", REQUEST="0123456789abcdef" * 2, FILES=NAME)
        self.edit('"https://copy.silkrock.de/handed-over-{}.zip"', f'"{self.github.url}/handed-over-{{}}.zip"')
        self.key = self.new_key("key")
        (self.root / "release-signer.pub").write_text(self.line(self.key))
        for tag in ("v1.9.3", "v2.0.2"):
            self.github.release(tag)
        self.live = self.github.release("v2.1.0", latest=True)
        self.github.put(self.live, "latest.json", b"{}")
        self.github.release("v2.2.0", draft=True)  # somebody's draft of another version

    def edit(self, old, new):
        """Changes the copy's release.py."""
        script = self.root / "scripts/release.py"
        text = script.read_text()
        self.assertEqual(text.count(old), 1, old)
        script.write_text(text.replace(old, new))

    # ---- The build's side

    def new_key(self, name):
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(self.t / name)], check=True)
        return self.t / name

    def line(self, key):
        return f'silkrock-copy-build namespaces="silkrock-copy-release" {" ".join(key.with_suffix(".pub").read_text().split()[:2])}\n'

    def hand_over(self, tag="v2.3.0", dry=False, key=None, purpose="silkrock-copy-release", listed=None, **change):
        """What the build leaves, and its signed list among what is asked for. `listed`: what is signed instead of the list; the rest: other files than those that were signed."""
        files = {"app-aarch64.tar": b"arm", "app-x64.tar": b"intel", "notes.md": NOTES.encode()}
        text = f"silkrock copy {tag}{' dry run' if dry else ''}\n" + "".join(f"{sha256(files[name])}  {name}\n" for name in files)
        text = listed(text) if listed else text
        path = self.t / "release.txt"
        path.write_bytes(text.encode())
        (self.t / "release.txt.sig").unlink(missing_ok=True)
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-Y", "sign", "-f", str(key or self.key), "-n", purpose, str(path)], check=True, stderr=subprocess.DEVNULL)
        self.env.update(LIST=text, SIGNATURE=(self.t / "release.txt.sig").read_text())
        self.files = {**files, "release.txt": text.encode(), **{name.replace("_", "."): data for name, data in change.items()}}
        self.leave(self.files.items())

    def leave(self, files, how=zipfile.ZIP_DEFLATED):
        """The build's files on the web space, and no others."""
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", how) as archive:
            for entry, data in files:
                archive.writestr(entry, data)
        self.github.left = {f"handed-over-{NAME}.zip": packed.getvalue()}

    # ---- The workflow's

    def step(self, *args, **env):
        done = self.run_script("release.py", *args, **env)
        # Nor where the build's files wait: only the one line that has GitHub hide it.
        for secret in (TOKEN, NAME, self.github.url, "/storage/"):
            self.assertNotIn(secret, done.stdout.replace(f"::add-mask::{NAME}\n", ""))
        self.assertNotIn("Traceback", done.stdout)
        return done

    def good_one(self, done):
        self.assertEqual(done.returncode, 0, done.stdout)

    def good(self, *args, **env):
        self.good_one(self.step(*args, **env))

    def refused(self, done, why):
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("::error::Release refused: ", done.stdout)
        self.assertIn(why, done.stdout)

    def ask(self):
        return self.step("asked", GH_TOKEN=TOKEN)

    def fetch(self, **env):
        subprocess.run(["rm", "-rf", str(self.t / "handed-over"), str(self.t / "apps")])
        return self.step("fetch", self.t / "handed-over", self.t / "apps", **env)

    @property
    def draft(self):
        """The version's release, if there is one."""
        return next((r for r in self.github.releases if r["name"] == f"silkrock copy {self.env['TAG']}"), None)

    def signed(self):
        """The sign job, with what the signing script would have made."""
        self.good_one(self.ask())
        self.good_one(self.fetch(LIST=self.output()["list"], FILES=self.output()["files"]))
        files = self.t / "files"
        subprocess.run(["rm", "-rf", str(files)])
        files.mkdir()
        for name in SEVEN[1:]:
            (files / name).write_bytes(b"signature of " + name.encode() if name.endswith(".sig") else name.encode().ljust(10_000_000, b"\0"))
        self.good("write", files, self.t / "handed-over/notes.md")
        self.env["SUMS"] = self.output()["sums"]
        self.good("put", files, GH_TOKEN=TOKEN)
        self.env["DRAFT"] = self.output()["draft"]

    def publish(self):
        return self.step("publish", GH_TOKEN=TOKEN)

    def names(self, release):
        return sorted(a["name"] for a in release["assets"])

    def nothing_published(self, latest=None):
        self.assertEqual(self.github.latest, (latest or self.live)["id"])
        self.assertTrue(self.draft is None or self.draft["draft"])

    # ---- A release

    def test_a_release_from_what_is_asked_for_to_what_installed_apps_find(self):
        self.hand_over()
        self.env["LIST"] = self.env["LIST"].rstrip("\n")  # lost on its way here
        # GitHub answers now and then with nothing or an error, also when it did what was asked.
        self.github.fails = [("GET", 502, {}), ("releases/latest", 200, {}), ("/handed-over-", 503, {}), ("/storage/", 503, {}), ("releases/assets/", 500, {}), ("POST /uploads", 502, {}), ("PATCH", 503, {}), ("DELETE", 500, {})]
        self.github.loses = [f"POST /repos/{REPOSITORY}/releases", "POST /uploads", "DELETE"]
        self.github.breaks = ["/handed-over-", "/storage/"]
        self.signed()
        self.assertEqual(sorted(p.name for p in (self.t / "apps").iterdir()), ["app-aarch64.tar", "app-x64.tar"])
        self.assertEqual(self.output()["list"], self.files["release.txt"].decode())
        out = self.output()
        self.assertEqual([out["draft"], out["before"], out["publish"]], [str(self.draft["id"]), "v2.1.0", "true"])
        self.assertEqual([line.split("  ")[1] for line in out["sums"].splitlines()], SEVEN)
        self.assertEqual(self.names(self.draft), SEVEN)
        self.assertEqual(sum(r["draft"] for r in self.github.releases), 2)  # with the one of another version
        self.good("take-signed", self.t / "taken", GH_TOKEN=TOKEN)
        self.assertEqual(sorted(p.name for p in (self.t / "taken").iterdir()), SEVEN)

        # Not at once: GitHub needs a moment.
        self.github.hides = 3
        done = self.publish()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("Installed apps find v2.3.0.", done.stdout)
        self.assertEqual(self.github.latest, self.draft["id"])
        self.assertEqual(self.names(self.draft), SEVEN)
        self.assertEqual({k: self.draft[k] for k in ("tag_name", "name", "draft", "prerelease", "body")}, {"tag_name": "v2.3.0", "name": "silkrock copy v2.3.0", "draft": False, "prerelease": False, "body": NOTES.rstrip("\n")})
        self.assertEqual(self.github.tags["v2.3.0"], {"type": "commit", "sha": "main-2"})
        self.assertEqual(self.github.fails + self.github.loses + self.github.breaks, [])

        # As Tauri 1.8.3's updater reads it: notes and pub_date.
        latest = json.loads(next(a["data"] for a in self.draft["assets"] if a["name"] == "latest.json"))
        self.assertRegex(latest["pub_date"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        page = f"{self.github.url}/{REPOSITORY}/releases/download/v2.3.0"
        self.assertEqual(latest, {
            "version": "2.3.0", "notes": NOTES.rstrip("\n"), "pub_date": latest["pub_date"], "body": NOTES.rstrip("\n"), "date": latest["pub_date"],
            "platforms": {
                "darwin-aarch64": {"signature": "signature of silkrock.copy_aarch64.app.tar.gz.sig", "url": f"{page}/silkrock.copy_aarch64.app.tar.gz"},
                "darwin-x86_64": {"signature": "signature of silkrock.copy_x64.app.tar.gz.sig", "url": f"{page}/silkrock.copy_x64.app.tar.gz"},
            },
        })
        # The token goes to GitHub alone: not on to where GitHub sends us, not to the web space, nor with what installed apps ask.
        for _, path, token in self.github.asked:
            self.assertEqual(token, None if path.startswith(("/storage/", "/handed-over-", f"/{REPOSITORY}/")) else f"Bearer {TOKEN}", path)
        self.assertEqual(list(self.t.rglob("ran")), [])

        # Once: also after somebody took it back, neither its own job nor another run puts it there again.
        for latest in (self.draft, self.live):
            self.github.latest = latest["id"]
            for done in (self.publish(), self.ask()):
                self.refused(done, "v2.3.0 is not newer than v2.3.0, which was published already.")
            self.assertEqual(self.github.latest, latest["id"])

    def test_a_dry_run_is_signed_but_never_published(self):
        self.env["DRY_RUN"] = "true"
        self.hand_over(dry=True)
        self.signed()
        self.assertEqual(self.output()["publish"], "false")
        self.nothing_published()
        self.assertEqual(self.names(self.draft), SEVEN)
        # The next run of that version uses the draft again, and nothing that lies in it.
        draft = self.draft
        self.github.put(draft, "app-x64.tar", b"evil")
        self.env["DRY_RUN"] = "false"
        self.hand_over()
        self.signed()
        self.assertEqual(self.output()["publish"], "true")
        self.assertEqual(self.env["DRAFT"], str(draft["id"]))
        self.assertEqual(self.names(draft), SEVEN)

    def test_what_is_asked_for_has_one_form(self):
        self.hand_over()
        for change in (
            {"TAG": "2.3.0"}, {"TAG": "v2.3"}, {"TAG": "v2.3.0-beta"}, {"TAG": "v2.03.0"}, {"TAG": "main"}, {"TAG": ""}, {"TAG": "v2.3.0\n::warning::x"}, {"TAG": "v2.3.0; touch ran"}, {"TAG": "v" + "9" * 5000 + ".0.0"},
            {"DRY_RUN": ""}, {"DRY_RUN": "Object"}, {"DRY_RUN": "false\n"}, {"DRY_RUN": "1"}, {"DRY_RUN": '"false"'}, {"DRY_RUN": "null"},
            {"REQUEST": ""}, {"REQUEST": "0123456789ABCDEF" * 2}, {"REQUEST": "0" * 33}, {"REQUEST": "0" * 32 + "\n"},
            {"FILES": ""}, {"FILES": NAME.upper()}, {"FILES": NAME[1:]}, {"FILES": NAME + "0"}, {"FILES": NAME + "\n"}, {"FILES": "../" + NAME[3:]}, {"FILES": "\u0661" * 64},
            {"LIST": ""}, {"LIST": "silkrock copy v2.3.0\n"}, {"LIST": self.env["LIST"] + "more\n"}, {"LIST": self.env["LIST"] + "\n"}, {"LIST": self.env["LIST"].replace("\n", "\r\n")}, {"LIST": self.env["LIST"].replace("v2.3.0", "v2." + "3" * 60_000)}, {"LIST": "$(touch ran)\udcff"},
            {"SIGNATURE": ""}, {"SIGNATURE": "x"}, {"SIGNATURE": self.env["SIGNATURE"] + "\n"}, {"SIGNATURE": "x" + self.env["SIGNATURE"]}, {"SIGNATURE": self.env["SIGNATURE"].replace("\n-----END", "\n" + ("A" * 70 + "\n") * 1000 + "-----END")}, {"SIGNATURE": self.env["SIGNATURE"].replace("\n", "\r\n")},
        ):
            with self.subTest(change):
                done = self.step("asked", GH_TOKEN=TOKEN, **change)
                self.refused(done, "does not have its one form." if {"LIST", "SIGNATURE"} & set(change) else "")
                self.assertEqual(done.stdout.count("\n"), 1)
        self.assertEqual([self.output(), self.github.asked], [{}, []])

    # ---- Somebody who may start this and write a draft, but has neither the build's key nor main

    def test_nothing_is_fetched_without_the_builds_signature_under_this_list(self):
        other = self.new_key("other")
        self.hand_over()
        for why, change, env in (
            ("the build did not sign this list.", {"key": other}, {}),
            ("the build did not sign this list.", {"purpose": "file"}, {}),
            ("the build did not sign this list.", {}, {"LIST": self.env["LIST"].replace("v2.3.0", "v2.3.1")}),
            ("the build did not sign this list.", {}, {"SIGNATURE": self.env["SIGNATURE"].replace("U1NIU0lH", "U1NIU0lI")}),
            # Only a missing last line end is mended.
            ("the build did not sign this list.", {"listed": lambda text: text.rstrip("\n")}, {}),
            ("the build signed this list for v2.2.0, not for v2.3.0.", {"tag": "v2.2.0"}, {}),
            ("the build signed this list for a dry run, but a release was asked for.", {"dry": True}, {}),
            ("the build signed this list for a release, but a dry run was asked for.", {}, {"DRY_RUN": "true"}),
            # Signed by the build, but not in the one form.
            ("the list does not have its one form.", {"listed": lambda text: text + "more\n"}, {}),
            ("the list does not have its one form.", {"listed": lambda text: text + "\n"}, {}),
            ("the list does not have its one form.", {"listed": lambda text: text.replace("\n", "\r\n")}, {}),
            ("the list does not have its one form.", {"listed": lambda text: "\n".join([text.split("\n")[0], *reversed(text.split("\n")[1:4])]) + "\n"}, {}),
        ):
            with self.subTest(why, change=list(change), env=env):
                self.hand_over(**change)
                self.refused(self.step("asked", GH_TOKEN=TOKEN, **env), why)
        self.assertEqual([self.output(), self.github.asked], [{}, []])

    def test_only_the_files_the_build_signed_reach_the_step_with_the_keys(self):
        self.hand_over()
        link = zipfile.ZipInfo("app-x64.tar")
        link.external_attr = 0o120777 << 16
        with_x64 = lambda name, data=b"intel": [(name if n == "app-x64.tar" else n, data if n == "app-x64.tar" else d) for n, d in self.files.items()]
        whole = "the build did not leave exactly the files app-aarch64.tar, app-x64.tar, notes.md, release.txt."
        for why, files in (
            ("app-x64.tar is not the file the build signed.", with_x64("app-x64.tar", b"evil")),
            ("notes.md is not the file the build signed.", {**self.files, "notes.md": b"evil"}.items()),
            ("the build's release.txt is not the list that was asked for.", {**self.files, "release.txt": b"evil"}.items()),
            ("release.txt is bigger than it can be.", {**self.files, "release.txt": b"\0" * 10_000_000}.items()),
            (whole, [*self.files.items(), ("app-x64.tar", b"evil")]),
            (whole, list(self.files.items())[1:]),
            (whole, [*self.files.items(), ("more", b"")]),
            (whole, [*self.files.items(), ("more/", b"")]),
            (whole, with_x64("../app-x64.tar")), (whole, with_x64("/app-x64.tar")), (whole, with_x64("apps/app-x64.tar")),
            (whole, with_x64(link)),
        ):
            with self.subTest(why, files=[str(name) for name, _ in files]):
                self.leave(files)
                self.refused(self.fetch(), why)
                # (Its size stands in the zip: then it is not unpacked at all.)
                self.assertFalse("bigger" in why and (self.t / "handed-over/release.txt").exists())
        self.leave(self.files.items(), zipfile.ZIP_BZIP2)
        self.refused(self.fetch(), whole)
        zipped, = self.github.left
        self.github.left[zipped] = b"evil"
        self.refused(self.fetch(), "the build's files cannot be read (BadZipFile).")
        # One that says less than what comes out: counted while it is unpacked.
        self.leave({**self.files, "release.txt": b"\0" * 10_000_000}.items())
        self.github.left[zipped] = self.github.left[zipped].replace((10_000_000).to_bytes(4, "little"), (10).to_bytes(4, "little"))
        self.refused(self.fetch(), "the build's files cannot be read (BadZipFile).")
        # No more is taken than an app can weigh.
        self.edit("\nPACKED = 400 * MB\n", "\nPACKED = 100\n")
        self.leave(self.files.items())
        self.refused(self.fetch(), "apps.zip is bigger than it can be.")

    def test_says_nothing_of_where_the_files_wait_when_they_cannot_be_reached(self):
        self.hand_over()
        # (The step looks at no name's form: only what asked has let through comes here. That none of them shows it is looked at in step.)
        self.github.fails = [("/handed-over-", 403, {})] * 5
        self.refused(self.fetch(), "The web space does not give the build's files (error 403). Later, start again.")
        self.github.breaks = ["/handed-over-"] * 5
        self.refused(self.fetch(), "The web space does not give the build's files (an answer with nothing in it). Later, start again.")
        # It goes nowhere else for them, also when the right ones lie there.
        (name, packed), = self.github.left.items()
        self.github.left = {name: f"{self.github.url}/elsewhere.zip", "elsewhere.zip": packed}
        self.refused(self.fetch(), "The web space does not give the build's files (error 302). Later, start again.")
        self.assertNotIn("/elsewhere.zip", [path for _, path, _ in self.github.asked])
        self.github.left = {}
        self.refused(self.fetch(), "The web space does not give the build's files (error 404). Later, start again.")

    def test_has_github_hide_the_files_name_and_nothing_else(self):
        event = self.t / "event.json"
        self.env["GITHUB_EVENT_PATH"] = str(event)
        event.write_text(json.dumps({"inputs": {"files": NAME}}))
        done = self.step("quiet")
        self.assertEqual([done.returncode, done.stdout], [0, f"::add-mask::{NAME}\n"])
        # Whoever starts it cannot have a line of his own read as an order to GitHub.
        for wrong in ({"files": f"{NAME}\n::warning::x"}, {"files": NAME + "\n"}, {"files": NAME[1:]}, {"files": 5}, {"files": None}, {}, None):
            with self.subTest(wrong):
                event.write_text(json.dumps({"inputs": wrong}))
                done = self.step("quiet")
                self.refused(done, "the files' name is no number of 64 small hex digits.")
                self.assertEqual(done.stdout.count("\n"), 1)
        event.unlink()
        self.refused(self.step("quiet"), "the files' name is no number of 64 small hex digits.")

    def test_an_old_signed_list_is_not_used_again(self):
        self.env["TAG"] = "v2.0.3"
        self.hand_over("v2.0.3")
        self.refused(self.ask(), "v2.0.3 is not newer than v2.1.0, which was published already.")
        # Nor when somebody makes an older release the latest one.
        self.github.latest = next(r["id"] for r in self.github.releases if r["tag_name"] == "v1.9.3")
        self.refused(self.ask(), "v2.0.3 is not newer than v2.1.0, which was published already.")

    def test_without_the_signers_key_nothing_is_signed(self):
        self.hand_over()
        good = self.line(self.key)
        for text in ((REPO / "release-signer.pub").read_text() if "ssh-ed25519 <key>" in (REPO / "release-signer.pub").read_text() else "# none\n", "", good.strip(), good + self.line(self.new_key("second")), good.replace(' namespaces="silkrock-copy-release"', ""), good.strip() + " somebody@a-computer\n"):
            with self.subTest(text):
                (self.root / "release-signer.pub").write_text(text)
                self.refused(self.ask(), "release-signer.pub does not hold the one line with the key of the build's signer.")

    def test_two_drafts_of_a_version_are_refused(self):
        self.hand_over()
        self.signed()
        # (By its name or by its tag: GitHub gives a draft either.)
        self.github.release("v2.3.0", draft=True, name="mine")
        self.refused(self.ask(), "there are 2 drafts of v2.3.0, and nobody could say which one counts.")
        # Also when the second one came while the apps were signed.
        self.refused(self.step("put", self.t / "files", GH_TOKEN=TOKEN), "there are 2 drafts of v2.3.0, and nobody could say which one counts.")
        self.nothing_published()

    def test_only_the_signed_files_are_checked_and_published(self):
        self.hand_over()
        self.signed()
        app = "silkrock.copy_x64.app.tar.gz"
        mine = dict(next(a for a in self.draft["assets"] if a["name"] == app))
        self.github.put(self.draft, app, b"evil".ljust(10_000_000, b"\0"))
        self.refused(self.step("take-signed", self.t / "taken", GH_TOKEN=TOKEN), f"{app} is not the file that was signed.")
        self.refused(self.publish(), "the draft does not hold exactly the seven files that were signed and checked.")
        self.nothing_published()
        self.github.put(self.draft, app, mine["data"])
        self.github.put(self.draft, "more.dmg", b"evil")
        self.refused(self.publish(), "the draft does not hold exactly the seven signed files.")
        self.draft["assets"] = [a for a in self.draft["assets"] if a["name"] not in ("more.dmg", app)]
        self.refused(self.publish(), "the draft does not hold exactly the seven signed files.")
        self.github.put(self.draft, app, mine["data"])
        # Sums that are not the seven files', as another job could not name them.
        lines = self.env["SUMS"].splitlines()
        for sums in ("", "\n".join(lines[1:]), "\n".join([*lines, f"{'0' * 64}  more"]), self.env["SUMS"].replace("2.3.0", "2.4.0")):
            self.refused(self.step("publish", GH_TOKEN=TOKEN, SUMS=sums), "these are not the sums of the files of v2.3.0.")
        self.nothing_published()

    def test_a_file_changed_while_it_goes_live_takes_the_release_back(self):
        self.hand_over()
        self.signed()
        done = []

        def change(method, path):
            if method == "PATCH" and not done:
                done.append(path)
                self.github.put(self.draft, "silkrock.copy_2.3.0_x64.dmg", b"evil")

        self.github.after = change
        self.refused(self.publish(), "the release does not hold exactly the seven files that were signed and checked. The latest release is v2.1.0 again, and v2.3.0 a draft.")
        self.nothing_published()

    def test_goes_back_when_installed_apps_do_not_find_it(self):
        self.hand_over()
        self.signed()
        self.github.hides = 10_000
        self.refused(self.publish(), "installed apps did not find v2.3.0 within two minutes. The latest release is v2.1.0 again, and v2.3.0 a draft.")
        self.nothing_published()
        # The next try uses the draft again.
        self.github.hides = 0
        self.signed()
        self.assertEqual(self.publish().returncode, 0)

    def test_says_what_is_really_so_when_a_published_release_cannot_be_a_draft_again(self):
        self.hand_over()
        self.signed()
        # As where the repository's releases are immutable.
        self.github.immutable = True
        self.github.hides = 10_000
        self.refused(self.publish(), "installed apps did not find v2.3.0 within two minutes. The latest release is v2.1.0 again, but v2.3.0 stays published. Leave it there, and raise the version.")
        self.assertEqual(self.github.latest, self.live["id"])
        # And a release goes live there as elsewhere.
        self.github.releases.remove(self.draft)
        self.github.hides = 0
        self.signed()
        self.assertEqual(self.publish().returncode, 0)

    def test_publishes_nothing_older_than_what_went_live_meanwhile(self):
        self.hand_over()
        self.signed()
        newer = self.github.release("v2.4.0", latest=True)
        self.refused(self.publish(), "v2.3.0 is not newer than v2.4.0")
        self.nothing_published(newer)

    def test_the_versions_tag_must_be_on_main(self):
        self.hand_over()
        self.signed()
        self.github.fails = [("/compare/", 502, {}), ("/compare/", 200, {})]
        for tag in ({"type": "commit", "sha": "somebodys-branch"}, {"type": "commit", "sha": "of-another-history"}, {"type": "tag", "sha": "main-1"}):
            self.github.tags["v2.3.0"] = tag
            self.refused(self.publish(), "the tag v2.3.0 is there already, on something that is not on main.")
        self.assertEqual(self.github.fails, [])
        self.nothing_published()
        # Nor does a tag that is called main itself make a commit one of main.
        foreign = {"type": "commit", "sha": "somebodys-branch"}
        self.github.tags = {"main": foreign, "v2.3.0": foreign}
        self.refused(self.publish(), "the tag v2.3.0 is there already, on something that is not on main. Remove it, then start again.\n")
        self.nothing_published()

        # Somebody sets it while the version goes live.
        def at_once(method, path):
            if method == "PATCH":
                self.github.tags["v2.3.0"] = foreign

        self.github.tags, self.github.before = {}, at_once
        self.refused(self.publish(), "Remove it, then start again. The latest release is v2.1.0 again, and v2.3.0 a draft.\n")
        self.github.before = lambda method, path: None
        self.nothing_published()
        self.github.tags = {"v2.3.0": {"type": "commit", "sha": "main-1"}, "v2.3.0-x": {"type": "commit", "sha": "somebodys-branch"}}
        self.assertEqual(self.publish().returncode, 0)

    def test_the_versions_tag_is_made_from_the_commit_that_ran_and_not_from_a_tag_called_main(self):
        self.hand_over()
        self.github.tags = {"main": {"type": "commit", "sha": "somebodys-branch"}}
        self.signed()
        done = self.publish()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.github.tags["v2.3.0"], {"type": "commit", "sha": "main-2"})

    def test_gives_up_when_github_does_not_answer(self):
        self.hand_over()
        self.github.fails = [("releases/latest", 500, {})] * 5
        self.refused(self.ask(), "GitHub does not answer GET releases/latest (error 500). Later, start again.")


if __name__ == "__main__":
    unittest.main()
