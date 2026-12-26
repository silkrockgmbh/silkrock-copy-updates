"""scripts/release.py beside a stand-in for GitHub: a release from the event to what installed apps find, and everything somebody with a right to write here could try."""

import hashlib
import json
import subprocess
import unittest

from box import REPO, REPOSITORY, Box, GitHub

SEVEN = ["latest.json", "silkrock.copy_2.3.0_aarch64.dmg", "silkrock.copy_2.3.0_x64.dmg", "silkrock.copy_aarch64.app.tar.gz", "silkrock.copy_aarch64.app.tar.gz.sig", "silkrock.copy_x64.app.tar.gz", "silkrock.copy_x64.app.tar.gz.sig"]
FIVE = ["app-aarch64.tar", "app-x64.tar", "notes.md", "release.txt", "release.txt.sig"]
NOTES = '- "Sicherer" für Karten.\n- Faster `touch ran` $(touch ran).\n'
TOKEN = "a-token-of-this-job"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Release(Box):
    def setUp(self):
        super().setUp()
        self.github = GitHub(self)
        self.app(endpoints=[f"{self.github.url}/{REPOSITORY}/releases/latest/download/latest.json"])
        self.env.update(GITHUB_API_URL=self.github.url, GITHUB_OUTPUT=str(self.t / "output"), TAG="v2.3.0", DRY_RUN="false", REQUEST="0123456789abcdef" * 2)
        self.key = self.new_key("key")
        (self.root / "release-signer.pub").write_text(self.line(self.key))
        for tag in ("v1.9.3", "v2.0.2"):
            self.github.release(tag)
        self.live = self.github.release("v2.1.0", latest=True)
        self.github.put(self.live, "latest.json", b"{}")
        self.github.release("v2.2.0", draft=True)  # somebody's draft of another version

    # ---- The build's side

    def new_key(self, name):
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(self.t / name)], check=True)
        return self.t / name

    def line(self, key):
        return f'silkrock-copy-build namespaces="silkrock-copy-release" {" ".join(key.with_suffix(".pub").read_text().split()[:2])}\n'

    def hand_over(self, tag="v2.3.0", dry=False, key=None, purpose="silkrock-copy-release", listed=None, **change):
        """The five files in a draft. `listed`: what is signed instead of the list; the rest: other files than those that were signed."""
        files = {"app-aarch64.tar": b"arm", "app-x64.tar": b"intel", "notes.md": NOTES.encode()}
        text = f"silkrock copy {tag}{' dry run' if dry else ''}\n" + "".join(f"{sha256(files[name])}  {name}\n" for name in files)
        text = listed(text) if listed else text
        path = self.t / "release.txt"
        path.write_bytes(text.encode())
        (self.t / "release.txt.sig").unlink(missing_ok=True)
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-Y", "sign", "-f", str(key or self.key), "-n", purpose, str(path)], check=True, stderr=subprocess.DEVNULL)
        files.update({"release.txt": path.read_bytes(), "release.txt.sig": (self.t / "release.txt.sig").read_bytes()})
        self.draft = next((r for r in self.github.releases if r["draft"] and r["name"] == f"silkrock copy {self.env['TAG']}"), None) or self.github.release(self.env["TAG"], draft=True)
        self.draft["assets"] = []
        for name, data in {**files, **{name.replace("_", "."): data for name, data in change.items()}}.items():
            self.github.put(self.draft, name, data)

    # ---- The workflow's

    def step(self, *args, **env):
        done = self.run_script("release.py", *args, **env)
        self.assertNotIn(TOKEN, done.stdout)
        self.assertNotIn("Traceback", done.stdout)
        return done

    def good(self, *args, **env):
        done = self.step(*args, **env)
        self.assertEqual(done.returncode, 0, done.stdout)
        return done

    def refused(self, done, why):
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("::error::Release refused: ", done.stdout)
        self.assertIn(why, done.stdout)

    def take(self):
        """The sign job up to the keys; False when it stops."""
        for name in ("handed-over", "apps"):
            subprocess.run(["rm", "-rf", str(self.t / name)])
        self.said = self.step("take", self.t / "handed-over", GH_TOKEN=TOKEN)
        if self.said.returncode == 0:
            self.said = self.step("verify", self.t / "handed-over", self.t / "apps")
        return self.said.returncode == 0

    def signed(self):
        """The rest of the sign job, with what the signing script would have made."""
        self.assertTrue(self.take(), self.said.stdout)
        files = self.t / "files"
        subprocess.run(["rm", "-rf", str(files)])
        files.mkdir()
        for name in SEVEN[1:]:
            (files / name).write_bytes(b"signature of " + name.encode() if name.endswith(".sig") else name.encode().ljust(10_000_000, b"\0"))
        self.good("write", files, self.t / "handed-over/notes.md")
        out = self.output()
        self.env.update(DRAFT=out["draft"], SUMS=out["sums"])
        self.good("put", files, GH_TOKEN=TOKEN)

    def publish(self):
        return self.step("publish", GH_TOKEN=TOKEN)

    def names(self, release):
        return sorted(a["name"] for a in release["assets"])

    def nothing_published(self, latest=None):
        self.assertEqual(self.github.latest, (latest or self.live)["id"])
        self.assertTrue(self.draft["draft"])

    # ---- A release

    def test_a_release_from_the_event_to_what_installed_apps_find(self):
        self.good("asked")
        self.assertEqual({k: self.output()[k] for k in ("tag", "dry_run")}, {"tag": "v2.3.0", "dry_run": "false"})
        self.hand_over()
        # GitHub answers now and then with nothing or an error.
        self.github.fails = [("GET", 502, {}), ("releases/latest", 200, {}), ("releases/assets/", 500, {}), ("POST /uploads", 502, {}), ("PATCH", 503, {}), ("DELETE", 500, {})]
        self.signed()
        self.assertEqual(sorted(p.name for p in (self.t / "apps").iterdir()), ["app-aarch64.tar", "app-x64.tar"])
        out = self.output()
        self.assertEqual([out["draft"], out["before"], out["publish"]], [str(self.draft["id"]), "v2.1.0", "true"])
        self.assertEqual([line.split("  ")[1] for line in out["sums"].splitlines()], SEVEN)
        self.assertEqual(self.names(self.draft), sorted(FIVE + SEVEN))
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
        self.assertEqual(self.github.fails, [])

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
        # The token goes to GitHub, never on to where it sends us, nor with what installed apps ask.
        for _, path, token in self.github.asked:
            self.assertEqual(token, None if path.startswith(("/storage/", f"/{REPOSITORY}/")) else f"Bearer {TOKEN}", path)
        self.assertEqual(list(self.t.rglob("ran")), [])

        # The run broke off after that: started again, it finishes its own release. No other one of that version.
        self.assertEqual(self.publish().returncode, 0)
        self.hand_over()
        self.assertFalse(self.take())
        self.refused(self.said, "v2.3.0 is not newer than v2.3.0, which was published already.")

    def test_a_dry_run_is_signed_but_never_published(self):
        self.env["DRY_RUN"] = "true"
        self.hand_over(dry=True)
        self.signed()
        self.assertEqual(self.output()["publish"], "false")
        self.nothing_published()
        self.assertEqual(self.names(self.draft), sorted(FIVE + SEVEN))
        # The next run of that version uses the draft again.
        self.env["DRY_RUN"] = "false"
        self.hand_over()
        self.signed()
        self.assertEqual(self.output()["publish"], "true")

    def test_the_event_has_one_form(self):
        for change in (
            {"TAG": "2.3.0"}, {"TAG": "v2.3"}, {"TAG": "v2.3.0-beta"}, {"TAG": "v2.03.0"}, {"TAG": "main"}, {"TAG": ""}, {"TAG": "v2.3.0\n::warning::x"}, {"TAG": "v2.3.0; touch ran"}, {"TAG": "v" + "9" * 5000 + ".0.0"},
            {"DRY_RUN": ""}, {"DRY_RUN": "Object"}, {"DRY_RUN": "false\n"}, {"DRY_RUN": "1"}, {"DRY_RUN": '"false"'}, {"DRY_RUN": "null"},
            {"REQUEST": ""}, {"REQUEST": "0123456789ABCDEF" * 2}, {"REQUEST": "0" * 33}, {"REQUEST": "0" * 32 + "\n"},
        ):
            with self.subTest(change):
                done = self.step("asked", **change)
                self.refused(done, "")
                self.assertEqual(done.stdout.count("\n"), 1)
        self.assertEqual(self.output(), {})

    # ---- Somebody who can write a draft and send the event, but has neither the build's key nor main

    def test_nothing_is_signed_without_the_builds_signature_under_exactly_these_files(self):
        other = self.new_key("other")
        good = lambda text: text
        for why, change in (
            ("the build did not sign this release.txt.", {"key": other}),
            ("the build did not sign this release.txt.", {"purpose": "file"}),
            ("the build did not sign this release.txt.", {"release_txt": b"silkrock copy v2.3.0\n"}),
            ("the build did not sign this release.txt.", {"release.txt_sig": b"x"}),
            ("app-x64.tar is not the file the build signed.", {"app-x64_tar": b"evil"}),
            ("app-aarch64.tar is not the file the build signed.", {"app-aarch64_tar": b"evil"}),
            ("notes.md is not the file the build signed.", {"notes_md": b"evil"}),
            ("the build signed these files for v2.2.0, not for v2.3.0.", {"tag": "v2.2.0"}),
            ("the build signed these files for a dry run, but a release was asked for.", {"dry": True}),
            # Signed by the build, but not in the one form.
            ("release.txt does not have its one form.", {"listed": lambda text: text + "more\n"}),
            ("release.txt does not have its one form.", {"listed": lambda text: text.replace("\n", "\r\n")}),
            ("release.txt does not have its one form.", {"listed": lambda text: text.rstrip("\n")}),
            ("release.txt does not have its one form.", {"listed": lambda text: "\n".join([text.split("\n")[0], *reversed(text.split("\n")[1:4])]) + "\n"}),
            ("release.txt.sig is bigger than it can be.", {"release.txt_sig": b"x" * 5000}),
        ):
            with self.subTest(why, change=list(change)):
                self.hand_over(**{"listed": good, **change})
                self.assertFalse(self.take())
                self.refused(self.said, why)
                self.assertFalse((self.t / "apps").exists())
        self.nothing_published()

    def test_a_list_signed_for_a_release_is_no_dry_run(self):
        self.hand_over()
        self.env["DRY_RUN"] = "true"
        self.assertFalse(self.take())
        self.refused(self.said, "the build signed these files for a release, but a dry run was asked for.")

    def test_an_old_signed_list_is_not_used_again(self):
        self.env["TAG"] = "v2.0.3"
        self.hand_over("v2.0.3")
        self.assertFalse(self.take())
        self.refused(self.said, "v2.0.3 is not newer than v2.1.0, which was published already.")
        # Nor when somebody makes an older release the latest one.
        self.github.latest = next(r["id"] for r in self.github.releases if r["tag_name"] == "v1.9.3")
        self.assertFalse(self.take())
        self.refused(self.said, "v2.0.3 is not newer than v2.1.0, which was published already.")

    def test_without_the_signers_key_nothing_is_signed(self):
        self.hand_over()
        good = self.line(self.key)
        for text in ((REPO / "release-signer.pub").read_text() if "ssh-ed25519 <key>" in (REPO / "release-signer.pub").read_text() else "# none\n", "", good.strip(), good + self.line(self.new_key("second")), good.replace(' namespaces="silkrock-copy-release"', ""), good.strip() + " somebody@a-computer\n"):
            with self.subTest(text):
                (self.root / "release-signer.pub").write_text(text)
                self.assertFalse(self.take())
                self.refused(self.said, "release-signer.pub does not hold the one line with the key of the build's signer.")

    def test_stops_when_there_is_no_draft_or_two_or_a_file_is_missing(self):
        done = self.step("take", self.t / "handed-over", GH_TOKEN=TOKEN)
        self.refused(done, "there are 0 drafts of v2.3.0, not one.")
        self.hand_over()
        self.draft["assets"] = [a for a in self.draft["assets"] if a["name"] != "release.txt.sig"]
        self.assertFalse(self.take())
        self.refused(self.said, "the draft holds no release.txt.sig.")
        # (By its name or by its tag: GitHub gives a draft either.)
        self.github.release("v2.3.0", draft=True, name="mine")
        self.assertFalse(self.take())
        self.refused(self.said, "there are 2 drafts of v2.3.0, not one.")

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
        self.refused(self.publish(), "holds others (1) that nobody handed over.")
        self.draft["assets"] = [a for a in self.draft["assets"] if a["name"] not in ("more.dmg", app)]
        self.refused(self.publish(), "the draft does not hold the seven signed files")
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
        self.hand_over()
        self.signed()
        self.assertEqual(self.publish().returncode, 0)

    def test_says_what_is_really_so_when_a_published_release_cannot_be_a_draft_again(self):
        self.hand_over()
        self.signed()
        # As where the repository's releases are immutable.
        self.github.immutable = True
        self.github.hides = 10_000
        self.refused(self.publish(), "installed apps did not find v2.3.0 within two minutes. The latest release is v2.1.0 again, but v2.3.0 stays published. Delete it by hand, and raise the version.")
        self.assertEqual(self.github.latest, self.live["id"])
        # And a release goes live there as elsewhere.
        self.github.releases.remove(self.draft)
        self.github.hides = 0
        self.hand_over()
        self.signed()
        self.assertEqual(self.publish().returncode, 0)

    def test_publishes_nothing_older_than_what_went_live_meanwhile(self):
        self.hand_over()
        self.signed()
        newer = self.github.release("v2.4.0", latest=True)
        self.refused(self.publish(), "v2.3.0 is not newer than v2.4.0")
        self.nothing_published(newer)
        # Also in the last moment.
        self.github.releases.remove(newer)
        self.github.latest = self.live["id"]

        def release(method, path):
            if method == "DELETE" and not any(r["tag_name"] == "v2.4.0" for r in self.github.releases):
                self.github.release("v2.4.0", latest=True)

        self.github.after = release
        self.refused(self.publish(), "v2.3.0 is not newer than v2.4.0")
        self.assertTrue(self.draft["draft"])

    def test_the_versions_tag_must_be_on_main(self):
        self.hand_over()
        self.signed()
        for tag in ({"type": "commit", "sha": "somebodys-branch"}, {"type": "tag", "sha": "main-1"}):
            self.github.tags["v2.3.0"] = tag
            self.refused(self.publish(), "the tag v2.3.0 is there already, on something that is not on main.")
        self.nothing_published()
        self.github.tags = {"v2.3.0": {"type": "commit", "sha": "main-1"}, "v2.3.0-x": {"type": "commit", "sha": "somebodys-branch"}}
        self.assertEqual(self.publish().returncode, 0)

    def test_gives_up_when_github_does_not_answer(self):
        self.hand_over()
        self.github.fails = [("releases/latest", 500, {})] * 5
        self.assertFalse(self.take())
        self.refused(self.said, "GitHub does not answer GET releases/latest (error 500). Later, start again.")


if __name__ == "__main__":
    unittest.main()
