"""What must stay true of the workflows and of this repository's files, read as text."""

import plistlib
import re
import unittest

from box import APP, REPO

RELEASE = (REPO / ".github/workflows/release.yml").read_text(encoding="utf-8")
TESTS = (REPO / ".github/workflows/tests.yml").read_text(encoding="utf-8")
KEYS = {"APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_SIGNING_IDENTITY", "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID", "TAURI_PRIVATE_KEY"}
ASKED = {"TAG": "version", "DRY_RUN": "dry_run", "REQUEST": "request", "BUILD": "build", "LIST": "list", "SIGNATURE": "signature"}
# The sign job's three steps, in this order.
ASKS, FETCHES, SIGNS = "Require the build's signature under what is asked for, and a version newer than every published one", "Take from the build exactly the files of its list", "Sign, notarize and staple both (scripts/sign-release.sh)"


def without_comments(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def jobs(text):
    """{job: {step's name, or "" for the job's own settings: text}}"""
    found = {}
    for part in re.split(r"(?m)^    (?=\w+:$)", without_comments(text).split("\njobs:\n")[1])[1:]:
        head, *steps = part.split("            - name: ")
        found[part.split(":")[0]] = {"": head, **{step.split("\n")[0]: step for step in steps}}
    return found


class Workflows(unittest.TestCase):
    def test_a_release_starts_only_when_it_is_asked_for_and_runs_only_on_main(self):
        code = without_comments(RELEASE)
        starts = code.split("\non:\n")[1].split("\npermissions: {}\n")[0]
        self.assertEqual(re.findall(r"(?m)^    (\w+):", starts), ["workflow_dispatch"])
        # All of it text: true and false would come as something else in one place than in the other.
        self.assertEqual(re.findall(r"(?m)^            (\w+):\n                description: \".+\"\n                required: true\n                type: string$", starts), list(ASKED.values()))
        self.assertEqual(len(re.findall(r"(?m)^            \w+:$", starts)), len(ASKED))
        self.assertEqual(list(jobs(RELEASE)), ["sign", "check", "publish"])
        for name, steps in jobs(RELEASE).items():
            self.assertRegex(steps[""], r"(?m)^        if: github\.ref == 'refs/heads/main'", name)
            self.assertRegex(steps[""], r"(?m)^        runs-on: (macos|ubuntu)-latest$", name)
        self.assertIn("    group: release\n    cancel-in-progress: false\n", code)

    def test_the_keys_reach_the_one_step_that_signs_and_no_token_with_them(self):
        for job, steps in jobs(RELEASE).items():
            self.assertEqual("environment: sign\n" in steps[""], job == "sign")
            for name, step in steps.items():
                secrets = set(re.findall(r"secrets\.(\w+)", step))
                self.assertEqual(secrets, {SIGNS: KEYS, FETCHES: {"BUILD_REPO", "BUILD_READ_TOKEN"}}.get(name, set()), name)
                self.assertFalse(secrets and "github.token" in step)
                self.assertNotIn("secrets[", step)
        self.assertNotIn("secrets", without_comments(TESTS))
        # The build's signature is asked for first, and only its files come to the keys.
        order = list(jobs(RELEASE)["sign"])
        self.assertEqual(order[2:5], [ASKS, FETCHES, SIGNS])

    def test_what_is_asked_for_stands_in_no_command(self):
        for text in (RELEASE, TESTS):
            code = without_comments(text)
            for run in re.findall(r"(?m)^ +run: (.*(?:\n {18,}.*)*)", code):
                self.assertNotIn("${{", run)
        # Beside the run's name it reaches the step that looks at its form, and the condition of publish.
        places = re.findall(r"(?m)^ *([\w-]+): .*\binputs\.", without_comments(RELEASE))
        self.assertEqual(places, ["run-name", *ASKED, "if"])
        for name, asked in ASKED.items():
            self.assertIn(f"{name}: ${{{{ inputs.{asked} }}}}\n", jobs(RELEASE)["sign"][ASKS])

    def test_only_a_release_is_published_and_only_after_the_check(self):
        publish = jobs(RELEASE)["publish"][""]
        self.assertIn("needs: [sign, check]\n", publish)
        self.assertIn("if: github.ref == 'refs/heads/main' && needs.sign.outputs.publish == 'true' && inputs.dry_run == 'false'\n", publish)
        self.assertIn("publish: ${{ steps.asked.outputs.publish }}\n", jobs(RELEASE)["sign"][""])

    def test_ends_within_the_hour_and_a_half_the_start_waits(self):
        limits = {job: int(re.search(r"(?m)^        timeout-minutes: (\d+)$", steps[""])[1]) for job, steps in jobs(RELEASE).items()}
        self.assertLessEqual(sum(limits.values()), 90)
        step = int(re.search(r"timeout-minutes: (\d+)", jobs(RELEASE)["sign"][SIGNS])[1])
        self.assertLess(step, limits["sign"])
        apple = int(re.search(r"(?m)^APPLE_MINUTES=(\d+)$", (REPO / "scripts/sign-release.sh").read_text())[1])
        self.assertLess(2 * apple, step)

    def test_no_file_of_a_run_can_be_taken_by_anybody_and_every_action_is_pinned(self):
        for text in (RELEASE, TESTS):
            self.assertNotRegex(without_comments(text), "artifact|cache")
            for action in re.findall(r"uses: (.*)", text):
                self.assertRegex(action, r"^actions/checkout@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
            self.assertEqual(text.count("uses:"), text.count("persist-credentials: false"))

    def test_a_pull_request_may_only_read(self):
        code = without_comments(TESTS)
        self.assertNotIn("pull_request_target", code)
        self.assertEqual(re.findall(r"(?m)^ *permissions:\n((?: +\w+: \w+\n)+)", code), ["    contents: read\n"])


class Files(unittest.TestCase):
    def test_the_signers_line_names_a_key_and_nobodys_computer(self):
        text = (REPO / "release-signer.pub").read_text()
        # Until the key is there, a comment, which verifies nothing.
        self.assertRegex(text, r'\A(#[^\n]*|silkrock-copy-build namespaces="silkrock-copy-release" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43})\n\Z')

    def test_app_json_says_what_the_scripts_ask(self):
        self.assertEqual(set(APP), {"name", "id", "macos", "sdk", "libraries", "team", "key", "endpoints"})
        self.assertEqual(APP["endpoints"], ["https://github.com/silkrockgmbh/silkrock-copy-updates/releases/latest/download/latest.json"])
        self.assertTrue(plistlib.loads((REPO / "entitlements.plist").read_bytes()))
