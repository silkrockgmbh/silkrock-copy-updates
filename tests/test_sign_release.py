"""scripts/sign-release.sh, and that what it makes passes scripts/check-update-files.py. Apple's tools that sign, ask Apple or mount are stand-ins."""

import base64
import json
import re
import subprocess
import time

from box import APP, CPU, PRODUCT, TEST_KEY, Box, python_with_scrypt, script

IDENTITY = "Developer ID Application: A Person (TEAM)"
# With everything a shell and `security` read otherwise.
CERTIFICATE_PASSWORD = 'certificate "pass\\word" $HOME `id`'
SIGNED = ["silkrock.copy_2.3.0_aarch64.dmg", "silkrock.copy_2.3.0_x64.dmg", "silkrock.copy_aarch64.app.tar.gz", "silkrock.copy_aarch64.app.tar.gz.sig", "silkrock.copy_x64.app.tar.gz", "silkrock.copy_x64.app.tar.gz.sig"]


class Sign(Box):
    def setUp(self):
        super().setUp()
        self.stand_ins()
        script(self.tools / "python3", f'#!/bin/bash\nexec "{python_with_scrypt()}" "$@"\n')
        self.temp, self.out = self.t / "runner-temp", self.t / "files"
        self.temp.mkdir()
        self.env.update(
            APPLE_CERTIFICATE=base64.b64encode(b"a certificate").decode(),
            APPLE_CERTIFICATE_PASSWORD=CERTIFICATE_PASSWORD,
            KEYCHAIN_PASSWORD="keychain-password",  # (else one is drawn)
            APPLE_SIGNING_IDENTITY=IDENTITY,
            APPLE_ID="apple@example.com",
            APPLE_PASSWORD="app-password",
            APPLE_TEAM_ID="TEAM",
            TAURI_PRIVATE_KEY=f"{TEST_KEY}%\n",  # with a terminal's stray '%' and a line end
            RUNNER_TEMP=str(self.temp),
        )
        self.keychain = self.temp / "silkrock-ci-build.keychain-db"

    def sign(self, apps=None, **env):
        return self.run_script("sign-release.sh", apps or self.built(), "2.3.0", self.out, **env)

    def work(self):
        """The calls, with the run's own folder as <work>."""
        return [re.sub(r"/\S*?/sign-release\.\w+", "<work>", call) for call in self.calls()]

    def left_nothing(self, done, why):
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(why, done.stdout)
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.temp.iterdir()), [])

    def touched_nothing(self, done, why):
        self.left_nothing(done, why)
        self.assertEqual([c for c in self.calls() if re.match("(security|codesign|xcrun|hdiutil) ", c)], [])

    def test_signs_notarizes_and_staples_both_and_installed_apps_can_take_them(self):
        done = self.sign(BUSY="1")
        self.assertEqual(done.returncode, 0, done.stdout)
        calls = self.work()
        sign = f"codesign --force -s {IDENTITY} --keychain {self.keychain} --timestamp --entitlements {self.root}/entitlements.plist"
        notary = f"--keychain-profile silkrock-copy-release --keychain {self.keychain} --wait --timeout 30m --output-format json"
        for arch in CPU:
            work = f"<work>/{arch}"
            app, dmg, volume = f"{work}/app/{PRODUCT}.app", f"{work}/{PRODUCT}_2.3.0_{arch}.dmg", f"{work}/volume"
            self.assertEqual([re.sub(r"-size \d+m", "-size <n>m", c) for c in calls if work in c], [
                f"xattr -crs {app}",
                *[f"{sign} {app}/Contents/Frameworks/{library}" for library in APP["libraries"]],
                f"{sign} --options runtime {app}/Contents/MacOS/{PRODUCT}",
                f"{sign} --options runtime {app}",
                f"codesign --verify --deep --strict --verbose=2 {app}",
                f"ditto -c -k --keepParent --sequesterRsrc {app} {work}/app.zip",
                f"xcrun notarytool submit {work}/app.zip {notary}",
                f"xcrun stapler staple -v {app}",
                f"xcrun stapler validate {app}",
                # The disk image holds the stapled app.
                f"hdiutil create -ov -size <n>m -fs HFS+ -volname {PRODUCT} {work}/writable.dmg",
                f"hdiutil attach -noverify -noautoopen -nobrowse -mountpoint {volume} {work}/writable.dmg",
                f"ditto {app} {volume}/{PRODUCT}.app",
                f"SetFile -c icnC {volume}/.VolumeIcon.icns",
                f"SetFile -a C {volume}",
                f"hdiutil detach {volume}",
                f"hdiutil detach {volume}",
                f"hdiutil convert {work}/writable.dmg -ov -format UDZO -imagekey zlib-level=9 -o {dmg}",
                f"{sign} {dmg}",
                f"xcrun notarytool submit {dmg} {notary}",
                f"xcrun stapler staple -v {dmg}",
                f"xcrun stapler validate {dmg}",
            ])
            entries = subprocess.run(["/usr/bin/tar", "-tzf", self.out / f"silkrock.copy_{arch}.app.tar.gz"], stdout=subprocess.PIPE, text=True).stdout.splitlines()
            self.assertEqual(entries[0], f"{PRODUCT}.app/")
            self.assertEqual([e for e in entries if not e.startswith(f"{PRODUCT}.app/") or "/._" in e], [])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), SIGNED)
        self.assertEqual([c for c in calls if c.startswith(("security ", "by stdin: ", "xcrun notarytool store", "on a terminal: "))], [
            "security -i",
            f'by stdin: "create-keychain" "-p" "keychain-password" "{self.keychain}" ',
            f"security default-keychain -s {self.keychain}",
            "security -i",
            f'by stdin: "unlock-keychain" "-p" "keychain-password" "{self.keychain}" ',
            f"security set-keychain-settings -t 3600 -u {self.keychain}",
            "security -i",
            f'by stdin: "import" "{self.temp}/ci-certificate.p12" "-k" "{self.keychain}" "-P" "certificate \\"pass\\\\word\\" $HOME `id`" "-T" "/usr/bin/codesign" "-T" "/usr/bin/pkgbuild" "-T" "/usr/bin/productbuild" ',
            "security -i",
            f'by stdin: "set-key-partition-list" "-S" "apple-tool:,apple:,codesign:" "-s" "-k" "keychain-password" "{self.keychain}" ',
            "security list-keychains -d user",
            f"security list-keychains -d user -s {self.keychain}",
            f"security find-identity -v -p codesigning {self.keychain}",
            f"xcrun notarytool store-credentials silkrock-copy-release --apple-id apple@example.com --team-id TEAM --keychain {self.keychain} --no-validate",
            "on a terminal: app-password",
            f"security delete-keychain {self.keychain}",
        ])
        # Every program on the computer can read a command line.
        for secret in ("pass\\word", "keychain-password", "app-password", TEST_KEY):
            self.assertEqual([c for c in calls if secret in c and not c.startswith(("by stdin: ", "on a terminal: "))], [])
        self.assertEqual(list(self.temp.iterdir()), [])
        # Everybody can read it.
        self.assertIn("1 valid identities found", done.stdout)
        for secret in ("A Person", "pass\\word", "password", "apple@example.com", TEST_KEY):
            self.assertNotIn(secret, done.stdout)

        # What installed apps would get.
        notes = self.t / "notes.md"
        notes.write_text("- Safer.\n")
        self.env["GITHUB_OUTPUT"] = str(self.t / "output")
        self.assertEqual(self.run_script("release.py", "write", self.out, notes, TAG="v2.3.0").returncode, 0)
        check = lambda version="2.3.0", before="v2.1.0", **env: self.run_script("check-update-files.py", self.out, "--from", before, "--version", version, **env)
        good = check()
        self.assertEqual(good.returncode, 0, good.stdout)
        self.assertIn("An installed 2.1.0 can take this update.", good.stdout)
        self.assertNotIn("WRONG", good.stdout)
        self.assertNotIn("A Person", good.stdout)
        for wrong, done in (
            ("latest.json is for 2.4.0", check("2.4.0")),
            ("it is newer than the installed 2.3.0", check(before="2.3.0")),
            (f"it is signed with the Developer ID of team {APP['team']}", check(TEAM="ANOTHER")),
            ("Gatekeeper accepts it", check(SOURCE="No Matching Rule")),
            ("its signature is whole", check(FAIL="codesign --verify *")),
            ("its notarization ticket is stapled", check(FAIL="xcrun stapler validate *.dmg")),
        ):
            self.assertEqual(done.returncode, 1)
            self.assertIn(f"WRONG {wrong}", done.stdout)
            self.assertNotIn("A Person", done.stdout)
        # A good signature of the right file, but for another version or processor, or as before 2.3.0 without either.
        update, script = self.out / "silkrock.copy_x64.app.tar.gz", self.root / "scripts/minisign.py"
        text, latest = script.read_text(), json.loads((self.out / "latest.json").read_text())
        for version, arch, code, said in (
            ("2.2.0", "x64", text, "2.2.0 on x64"),
            ("2.3.0", "aarch64", text, "2.3.0 on aarch64"),
            ("2.3.0", "x64", text.replace("\\tversion:{version}\\tarch:{arch}", ""), "None on None"),
            ("2.3.0", "x64", text, None),
        ):
            script.write_text(code)
            self.assertEqual(self.run_script("minisign.py", "sign", version, arch, update, python=python_with_scrypt()).returncode, 0)
            latest["platforms"]["darwin-x86_64"]["signature"] = (self.out / f"{update.name}.sig").read_text()
            (self.out / "latest.json").write_text(json.dumps(latest))
            done = check()
            self.assertEqual([line for line in done.stdout.splitlines() if line.startswith("WRONG")], [f"WRONG the signature is for 2.3.0 on this processor (it is for {said})"] if said else [])
            self.assertEqual(done.returncode, 1 if said else 0)
        self.app(key=APP["key"])
        self.assertIn("WRONG the key installed apps trust accepts the signature", check().stdout)

    def test_does_both_macs_at_the_same_time(self):
        self.assertEqual(self.sign(TAKES="2").returncode, 0)
        # Apple is asked about both apps before it has answered one of them.
        asked = [c for c in self.work() if re.match("xcrun (notarytool submit|stapler staple) ", c)]
        self.assertEqual(["app.zip" in c for c in asked[:3]], [True, True, False])

    def test_signs_nothing_it_should_not(self):
        nothing = "these are not the release's apps: nothing was signed."
        self.touched_nothing(self.sign(self.built(x64={"version": "2.2.0"})), nothing)
        self.touched_nothing(self.sign(self.built(aarch64={"cpu": CPU["x64"]})), nothing)
        self.touched_nothing(self.sign(APPLE_PASSWORD=""), "Error: APPLE_PASSWORD is not set.")
        self.app(key=APP["key"])
        self.touched_nothing(self.sign(), "is not the one installed apps trust")

    def test_stops_both_as_soon_as_apple_refuses_one(self):
        start = time.time()
        done = self.sign(REFUSED="x64", TAKES="25")
        self.assertLess(time.time() - start, 20)
        self.left_nothing(done, "Apple did not notarize app.zip (status: Invalid)")
        self.assertIn("why Apple refused it", done.stdout)
        self.assertEqual([c for c in self.work() if re.match("xcrun stapler|hdiutil", c)], [])
        self.assertIn(f"security delete-keychain {self.keychain}", self.calls())

    def test_says_how_to_go_on_when_apple_does_not_answer_in_time(self):
        going = '{"id":"an-id","status":"In Progress"}'
        for says, ends in ((going, "0"), (going, "124"), ("", "1")):
            with self.subTest(says=says, ends=ends):
                done = self.sign(SILENT="x64", SAYS=says, ENDS=ends, TAKES="25")
                self.left_nothing(done, f"no answer from Apple about app.zip within 30 minutes (notarytool: {says or 'nothing'}). Later, hand the same files over again")
                self.assertEqual([c for c in self.work() if re.match("xcrun (notarytool log|stapler)", c)], [])

    def test_signs_nothing_when_the_login_for_apple_cannot_be_kept(self):
        done = self.sign(FAIL="xcrun notarytool store-credentials *")
        self.left_nothing(done, "Error: notarytool did not keep the login: a stand-in failed")
        self.assertEqual([c for c in self.calls() if re.match("codesign |xcrun notarytool submit", c)], [])

    def test_stops_when_a_signature_fails(self):
        self.left_nothing(self.sign(FAIL="codesign --force *REDMetal.dylib"), "a stand-in failed")
        self.assertEqual([c for c in self.calls() if "REDOpenCL" in c or "notarytool submit" in c], [])

    def test_takes_only_its_three_arguments_and_a_version(self):
        done = self.run_script("sign-release.sh", self.built(), "2.3", self.out)
        self.touched_nothing(done, "the version is MAJOR.MINOR.PATCH, not '2.3'.")
        self.assertEqual(self.run_script("sign-release.sh", self.out).returncode, 2)
