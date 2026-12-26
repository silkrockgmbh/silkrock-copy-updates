"""What must stay true of the workflows and of this repository's files, read as text."""

import plistlib
import re
import unittest

from box import APP, REPO

RELEASE = (REPO / ".github/workflows/release.yml").read_text(encoding="utf-8")
TESTS = (REPO / ".github/workflows/tests.yml").read_text(encoding="utf-8")
KEYS = {"APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_SIGNING_IDENTITY", "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID", "TAURI_PRIVATE_KEY"}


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
    def test_a_release_starts_only_by_its_event_and_runs_only_on_main(self):
        code = without_comments(RELEASE)
        self.assertIn("\non:\n    repository_dispatch:\n        types: [release]\n\npermissions: {}\n", code)
        self.assertNotRegex(code, "pull_request|workflow_dispatch|workflow_run|push:")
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
                signs = name == "Sign, notarize and staple both (scripts/sign-release.sh)"
                self.assertEqual(secrets, KEYS if signs else set(), name)
                self.assertFalse(signs and "github.token" in step)
                self.assertNotIn("secrets[", step)
        self.assertNotIn("secrets", without_comments(TESTS))
        # The build's signature is asked for before that.
        order = list(jobs(RELEASE)["sign"])
        self.assertLess(order.index("Require the build's signature under exactly these files"), order.index("Sign, notarize and staple both (scripts/sign-release.sh)"))

    def test_what_the_event_says_stands_in_no_command(self):
        for text in (RELEASE, TESTS):
            code = without_comments(text)
            for run in re.findall(r"(?m)^ +run: (.*(?:\n {18,}.*)*)", code):
                self.assertNotIn("${{", run)
        # Beside the run's name it reaches the step that checks its form, and the condition of publish.
        places = re.findall(r"(?m)^ *([\w-]+): .*client_payload", without_comments(RELEASE))
        self.assertEqual(places, ["run-name", "TAG", "DRY_RUN", "REQUEST", "if"])
        # As JSON: the word "false" comes with its quotes, is no false, and nothing is signed for it.
        self.assertIn("DRY_RUN: ${{ toJSON(github.event.client_payload.dry_run) }}\n", RELEASE)

    def test_only_a_release_is_published_and_only_after_the_check(self):
        publish = jobs(RELEASE)["publish"][""]
        self.assertIn("needs: [sign, check]\n", publish)
        self.assertIn("if: github.ref == 'refs/heads/main' && needs.sign.outputs.publish == 'true' && github.event.client_payload.dry_run == false\n", publish)
        self.assertIn("publish: ${{ steps.verified.outputs.publish }}\n", jobs(RELEASE)["sign"][""])

    def test_ends_within_the_hour_and_a_half_the_start_waits(self):
        limits = {job: int(re.search(r"(?m)^        timeout-minutes: (\d+)$", steps[""])[1]) for job, steps in jobs(RELEASE).items()}
        self.assertLessEqual(sum(limits.values()), 90)
        step = int(re.search(r"timeout-minutes: (\d+)", jobs(RELEASE)["sign"]["Sign, notarize and staple both (scripts/sign-release.sh)"])[1])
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
