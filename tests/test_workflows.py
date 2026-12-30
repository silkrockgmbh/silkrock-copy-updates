"""What must stay true of the workflows and of this repository's files, read as text; and what every job of a release looks at first."""

import plistlib
import re
import subprocess
import textwrap
import unittest

from box import APP, REPO, REPOSITORY, Box, script

RELEASE = (REPO / ".github/workflows/release.yml").read_text(encoding="utf-8")
TESTS = (REPO / ".github/workflows/tests.yml").read_text(encoding="utf-8")
KEYS = {"APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_SIGNING_IDENTITY", "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID", "TAURI_PRIVATE_KEY"}
ASKED = {"TAG": "version", "DRY_RUN": "dry_run", "REQUEST": "request", "FILES": "files", "LIST": "list", "SIGNATURE": "signature"}
# Every job's first step, and the sign job's four, in this order.
FIRST = "Refuse an old commit, an old run, and a log that says too much"
HIDES = "Keep the name of the build's files out of the log"
ASKS, FETCHES, SIGNS = "Require the build's signature under what is asked for, and a version newer than every published one", "Take from the build exactly the files of its list", "Sign, notarize and staple both (scripts/sign-release.sh)"


# The one kind of GitHub's Macs for all of it (free for a public repository; the ones called large cost).
MAC = "macos-26-intel"


def without_comments(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def jobs(text):
    """{job: {step's name, or "" for the job's own settings: text}}"""
    found = {}
    code = without_comments(text).split("\njobs:\n")[1]
    # The first step is written out once.
    if first := re.search(r"            - &first\n              (name: .*?\n\n)", code, re.S):
        code = code.replace(first[0], "            - *first\n\n").replace("            - *first\n\n", f"            - {first[1]}")
    for part in re.split(r"(?m)^    (?=\w+:$)", code)[1:]:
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
            self.assertRegex(steps[""], r"(?m)^        if: github\.ref == 'refs/heads/main'( && [^|\n]+)?$", name)
            self.assertRegex(steps[""], r"(?m)^        runs-on: " + ("ubuntu-latest" if name == "publish" else MAC) + "$", name)
        self.assertIn("    group: release\n    cancel-in-progress: false\n", code)

    def test_whoever_starts_it_finds_its_run_by_its_name_and_goes_by_the_job_publish(self):
        # What the build's side asks GitHub for: "<version> (<request>)" in the run's name, and this job's good end. Only that says that this run published.
        self.assertIn("\nrun-name: Release ${{ inputs.version }} (${{ inputs.request }})\n", RELEASE)
        self.assertEqual([job for job, steps in jobs(RELEASE).items() if re.search(r"(?m)^        name: Publish$", steps[""])], ["publish"])

    def test_the_keys_reach_the_one_step_that_signs_and_no_token_with_them(self):
        for job, steps in jobs(RELEASE).items():
            self.assertEqual("environment: sign\n" in steps[""], job == "sign")
            for name, step in steps.items():
                secrets = set(re.findall(r"secrets\.(\w+)", step))
                if name == FIRST:  # (No keys: only whether these two are set.)
                    self.assertEqual(sorted(re.findall(r"secrets\.[^|}]*", step)), ["secrets.ACTIONS_RUNNER_DEBUG != '' ", "secrets.ACTIONS_STEP_DEBUG != '' "])
                    continue
                self.assertEqual(secrets, KEYS if name == SIGNS else set(), name)
                self.assertFalse(secrets and "github.token" in step)
                self.assertNotIn("secrets[", step)
        self.assertNotIn("secrets", without_comments(TESTS))
        # The build's signature is asked for first, and only its files come to the keys.
        order = list(jobs(RELEASE)["sign"])
        self.assertEqual(order[3:7], [HIDES, ASKS, FETCHES, SIGNS])

    def test_the_log_shows_no_name_of_the_builds_files(self):
        steps = jobs(RELEASE)["sign"]
        # Before the first step with the name in its settings. The step with the files needs no token of GitHub's.
        self.assertIn("run: python3 -B scripts/release.py quiet\n", steps[HIDES])
        self.assertNotIn("env:", steps[HIDES])
        self.assertEqual([name for name, step in steps.items() if "FILES:" in step], [ASKS, FETCHES])
        self.assertNotIn("token", steps[FETCHES].lower())
        # Nor does it go on to another job, where nothing hides it.
        self.assertEqual(re.findall(r"(?m)^ *(\w+): .*outputs\.files\b", without_comments(RELEASE)), ["FILES"])

    def test_every_job_looks_first_whether_it_may_go_on(self):
        first = jobs(RELEASE)["sign"][FIRST]
        self.assertNotIn("github.token", first)
        for job, steps in jobs(RELEASE).items():
            self.assertEqual(list(steps)[1], FIRST, job)
            self.assertEqual(steps[FIRST], first, job)
            self.assertNotIn("env:", steps[""])
        self.assertNotIn("\nenv:", without_comments(RELEASE))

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

    def test_the_tests_run_on_the_kind_of_mac_that_signs(self):
        self.assertEqual(re.findall(r"runs-on: (.*)", without_comments(TESTS)), [MAC])

    def test_a_pull_request_may_only_read(self):
        code = without_comments(TESTS)
        self.assertNotIn("pull_request_target", code)
        self.assertEqual(re.findall(r"(?m)^ *permissions:\n((?: +\w+: \w+\n)+)", code), ["    contents: read\n"])


class First(Box):
    def test_only_mains_newest_commit_goes_on_once_and_only_with_a_quiet_log(self):
        does = textwrap.dedent(jobs(RELEASE)["sign"][FIRST].split("              run: |\n")[1])
        mine, other, asked = "a" * 40, "b" * 40, self.t / "asked"
        # MAIN: what GitHub says is main. SILENT: so often it says nothing before.
        script(self.tools / "git", f'#!/bin/bash\necho "$*" >> "{asked}"\n[ "$(wc -l < "{asked}")" -gt "${{SILENT:-0}}" ] || exit 128\nprintf \'%s\\trefs/heads/main\\n\' "$MAIN"\n')
        script(self.tools / "sleep", "#!/bin/bash\n")

        def look(**env):
            asked.write_text("")
            env = {"DEBUG_LOG": "false", "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_SHA": mine, "GITHUB_RUN_ATTEMPT": "1", "MAIN": mine, **env}
            done = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", does], env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            return done.returncode, done.stdout, asked.read_text().splitlines()

        question = f"ls-remote https://github.com/{REPOSITORY} refs/heads/main"
        self.assertEqual(look(), (0, "", [question]))
        code, _, questions = look(SILENT="4")
        self.assertEqual([code, questions], [0, [question] * 5])
        for why, env in (
            (f"this run is of commit {mine}, but main is {other}. Start a new one.", {"MAIN": other}),
            (f"but main is {mine}\n{other}.", {"MAIN": f"{mine}\trefs/heads/main\n{other}"}),
            ("but main is not known. Start a new one.", {"SILENT": "5"}),
            ("but main is not known. Start a new one.", {"MAIN": ""}),
            ('a run is not started again, the build\'s files are gone by now. "Re-run failed jobs" of the run that started this one starts a new one.', {"GITHUB_RUN_ATTEMPT": "2"}),
            ("debug logging is on", {"DEBUG_LOG": "true"}),
            ("debug logging is on", {"DEBUG_LOG": ""}),
            ("debug logging is on", {"RUNNER_DEBUG": "1"}),
            ("debug logging is on", {"ACTIONS_STEP_DEBUG": "true"}),
            ("debug logging is on", {"ACTIONS_RUNNER_DEBUG": "true"}),
        ):
            with self.subTest(env):
                code, said, _ = look(**env)
                self.assertEqual(code, 1)
                self.assertIn("::error::Release refused: ", said)
                self.assertIn(why, said)


class Files(unittest.TestCase):
    def test_the_signers_line_names_a_key_and_nobodys_computer(self):
        text = (REPO / "release-signer.pub").read_text()
        # Until the key is there, a comment, which verifies nothing.
        self.assertRegex(text, r'\A(#[^\n]*|silkrock-copy-build namespaces="silkrock-copy-release" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43})\n\Z')

    def test_app_json_says_what_the_scripts_ask(self):
        self.assertEqual(set(APP), {"name", "id", "macos", "sdk", "libraries", "team", "key", "endpoints"})
        self.assertEqual(APP["endpoints"], ["https://github.com/silkrockgmbh/silkrock-copy-updates/releases/latest/download/latest.json"])
        self.assertTrue(plistlib.loads((REPO / "entitlements.plist").read_bytes()))
