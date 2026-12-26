"""scripts/check-update-files.py --built: what the build hands over, before it is signed. (Signed files: test_sign_release.py.)"""

import io
import subprocess
import tarfile

from box import APP, CPU, PRODUCT, REPO, Box

# The build's Mac may have macOS's own Python alone.
PYTHON = "/usr/bin/python3"


class Built(Box):
    def check(self, apps, version="2.3.0"):
        return self.run_script("check-update-files.py", "--built", apps, "--version", version, python=PYTHON)

    def refused(self, done, wrong):
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f"WRONG {wrong}", done.stdout)
        self.assertEqual(done.stdout.count("WRONG "), 1, done.stdout)

    def test_accepts_both_macs_apps(self):
        done = self.check(self.built())
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("Both apps can be signed.", done.stdout)
        self.assertIn(f"ok    its program starts on macOS {APP['macos']}", done.stdout)
        self.assertIn(f"ok    it is built with the SDK of macOS {APP['sdk']}", done.stdout)

    def test_refuses_an_app_that_is_not_the_releases(self):
        libraries = APP["libraries"]
        for change, wrong in (
            ({"version": "2.2.0"}, "its version is 2.3.0 (it is 2.2.0)"),
            ({"id": "com.example"}, "its bundle id is com.silkrock.copy (it is com.example)"),
            ({"cpu": CPU["x64"]}, "its program is built for this processor"),
            ({"oldest": 0x000C0000}, "its program starts on macOS 11.0"),
            ({"sdk": 0x001C0100}, "it is built with the SDK of macOS 27 (it is macOS 28.1's: the build's Xcode has changed."),
            ({"libraries": libraries[1:]}, "it holds RED's 4 libraries"),
            ({"libraries": [*libraries, "more.dylib"]}, "it holds RED's 4 libraries"),
            ({"question": ""}, "macOS's local network question has its text"),
            ({"icon": "another"}, "it brings the icon that macOS 26 and later draw themselves"),
            ({"drawn": "more.car"}, "it brings the icon that macOS 26 and later draw themselves"),
        ):
            with self.subTest(wrong):
                self.refused(self.check(self.built(aarch64=change)), wrong)

    def test_unpacks_no_link_and_no_path_outside_and_takes_no_third_file(self):
        def odd(name, data=b"", **change):
            apps = self.built()
            with tarfile.open(apps / "app-aarch64.tar", "a") as tar:
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                for key, value in change.items():
                    setattr(entry, key, value)
                tar.addfile(entry, io.BytesIO(data))
            return self.check(apps)

        inside = "every path in it stays inside, and it holds no link"
        self.refused(odd(f"{PRODUCT}.app/Contents/Resources/x", type=tarfile.SYMTYPE, linkname="/etc"), inside)
        self.refused(odd(f"{PRODUCT}.app/../../out", b"x"), inside)
        self.assertEqual(list(self.t.rglob("out")), [])
        self.refused(odd("another.app/x", b"x"), "it holds silkrock copy.app, which replaces the installed one")
        apps = self.built()
        (apps / "run-me.sh").write_text("x")
        self.refused(self.check(apps), "the build handed over both Macs' apps and nothing else")

    def test_looks_at_everything_that_macos_would_unpack(self):
        # Behind an entry with a wrong sum: Python ends there, macOS's tar goes on and gives the app a second program.
        apps = self.built()
        archive, second = apps / "app-aarch64.tar", f"{PRODUCT}.app/Contents/MacOS/second"
        with tarfile.open(archive) as tar:
            tar.getmembers()
            end = tar.offset
        entry = tarfile.TarInfo(second)
        entry.size = 1
        header = entry.tobuf(tarfile.USTAR_FORMAT)
        archive.write_bytes(archive.read_bytes()[:end] + header[:148] + b"0000000\0" + header[156:] + b"x".ljust(512, b"\0") + header + b"x".ljust(512, b"\0") + bytes(1024))
        self.assertIn(second, subprocess.run(["/usr/bin/tar", "-tf", archive], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.splitlines())
        self.refused(self.check(apps), "nothing lies behind its last file")

    def test_refuses_a_file_that_is_too_small_for_an_app(self):
        # The real limit, in this repository's own script.
        (self.root / "scripts/check-update-files.py").write_text((REPO / "scripts/check-update-files.py").read_text())
        self.assertIn("WRONG app-aarch64.tar has the size of an app", self.check(self.built()).stdout)

    def test_needs_to_know_the_version(self):
        self.assertEqual(self.run_script("check-update-files.py", "--built", self.built(), python=PYTHON).returncode, 2)
        self.assertEqual(self.check(self.built(), "2.3").returncode, 2)
