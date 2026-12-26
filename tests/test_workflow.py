""".github/workflows/release.yml: what every job looks at first, and which step gets which secret."""

import json
import re
import subprocess
import unittest

from box import REPO, REPOSITORY, Box, script

KEYS = {"APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_SIGNING_IDENTITY", "APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID", "TAURI_PRIVATE_KEY"}


def workflow():
    # (Python cannot read YAML by itself, macOS's ruby can.)
    text = (REPO / ".github/workflows/release.yml").read_text(encoding="utf-8")
    done = subprocess.run(["/usr/bin/ruby", "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.load(STDIN.read))"], input=text, stdout=subprocess.PIPE, text=True, check=True)
    return json.loads(done.stdout)


class Workflow(Box):
    def setUp(self):
        super().setUp()
        self.flow = workflow()
        self.jobs = self.flow["jobs"]
        self.first = self.jobs["sign"]["steps"][0]

    def test_runs_only_when_somebody_starts_it_on_main(self):
        self.assertEqual(list(self.flow["true"]), ["workflow_dispatch"])  # (ruby reads `on` as true)
        for name, job in self.jobs.items():
            with self.subTest(name):
                self.assertRegex(job["if"], r"^github\.ref == 'refs/heads/main'( && [^|]+)?$")
                self.assertRegex(job["runs-on"], "^(macos|ubuntu)-latest$")

    def test_every_job_looks_first_whether_it_may_go_on(self):
        for name, job in self.jobs.items():
            with self.subTest(name):
                self.assertEqual(job["steps"][0], self.first)
                self.assertNotIn("env", job)
        self.assertNotIn("env", self.flow)
        # Neither a key nor a token: only whether two words are set.
        self.assertEqual(list(self.first["env"]), ["DEBUG_LOG"])
        self.assertEqual(set(re.findall(r"secrets\.\w+(?: != '')?", self.first["env"]["DEBUG_LOG"])), {"secrets.ACTIONS_STEP_DEBUG != ''", "secrets.ACTIONS_RUNNER_DEBUG != ''"})

    def test_only_mains_newest_commit_goes_on_once_and_only_with_a_quiet_log(self):
        mine, other, asked = "a" * 40, "b" * 40, self.t / "asked"
        # MAIN: what GitHub says is main. SILENT: so often it says nothing before.
        script(self.tools / "git", f'#!/bin/bash\necho "$*" >> "{asked}"\n[ "$(wc -l < "{asked}")" -gt "${{SILENT:-0}}" ] || exit 128\nprintf \'%s\\trefs/heads/main\\n\' "$MAIN"\n')
        script(self.tools / "sleep", "#!/bin/bash\n")

        def look(**env):
            asked.write_text("")
            env = {"DEBUG_LOG": "false", "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_SHA": mine, "GITHUB_RUN_ATTEMPT": "1", "MAIN": mine, **env}
            done = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", self.first["run"]], env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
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
            ("a run is not started again. Start a new one, with the same inputs.", {"GITHUB_RUN_ATTEMPT": "2"}),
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

    def test_the_keys_and_what_reads_the_build_never_meet(self):
        held = {}
        for name, job in self.jobs.items():
            for step in job["steps"][1:]:
                found = set(re.findall(r"secrets\.(\w+)", json.dumps(step)))
                if found:
                    held[name, step["name"]] = found
                # What was asked for is never written into a command.
                self.assertNotIn("${{", step.get("run", ""))
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^actions/\w+@[0-9a-f]{40}$")
        self.assertEqual(held, {
            ("sign", "Take from the build exactly the files of its list"): {"BUILD_REPO", "BUILD_READ_TOKEN"},
            ("sign", "Sign, notarize and staple both (scripts/sign-release.sh)"): KEYS,
        })
        self.assertEqual([name for name, job in self.jobs.items() if "environment" in job], ["sign"])


if __name__ == "__main__":
    unittest.main()
