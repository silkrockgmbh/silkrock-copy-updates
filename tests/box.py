"""What the tests share: a copy of the repository with made-up keys, made-up apps, and stand-ins for Apple's tools and for GitHub."""

import hashlib
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parent.parent
APP = json.loads((REPO / "app.json").read_text(encoding="utf-8"))
PRODUCT = APP["name"]
REPOSITORY = "silkrockgmbh/silkrock-copy-updates"
# Where these tests' app is built, and the only token that reads there.
BUILD_REPO, BUILD_TOKEN = "somebody/a-build", "a-token-that-reads-the-build"

# A key made for these tests by `tauri signer generate` (Tauri 1.6.3, empty password). It signs nothing else.
TEST_KEY = "dW50cnVzdGVkIGNvbW1lbnQ6IHJzaWduIGVuY3J5cHRlZCBzZWNyZXQga2V5ClJXUlRZMEl5VlFuMCtuN1hFYk4ydVdTWTJWYTl2UEpPQzhhNDFFVXQwSjZjd29QeUhiTUFBQkFBQUFBQUFBQUFBQUlBQUFBQTN1SnhKNHNCSkgxZFQ3N0cvTlVNM0xmclpBQXVGblBXUHdqelRNQjViUmd6a3IyZkhHNFF1RHg3QlE2QU1xZS9NRmhGdDhzQWVEeWg0dnhTRDlVYmZDemRYdGJYc0N4dGJjb1FlNnlzakJGZ2dwTTFlWFJ4amxzRlpUUlc0MjZud1ROc0s3clNOUWc9Cg=="
TEST_PUBLIC_KEY = "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDg0QjczRUU1OTUxOTFGMDAKUldRQUh4bVY1VDYzaE5rOWs1NXVDK0JjQmVkQTBYV2VUcnpKR2JkMHdoRXdxQTZVVDZSWkhCQnQK"

CPU = {"aarch64": 0x0100000C, "x64": 0x01000007}


def script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def python_with_scrypt():
    """A Python that can open the updater key: macOS's own has no scrypt."""
    for python in (sys.executable, "/opt/homebrew/bin/python3", "/usr/local/bin/python3"):
        if Path(python).exists() and subprocess.run([python, "-c", "import hashlib; hashlib.scrypt"], stderr=subprocess.DEVNULL).returncode == 0:
            return python
    raise RuntimeError("no python3 on this computer has hashlib.scrypt, which opens the updater key")


def fake_app(folder, arch, version="2.3.0", id=APP["id"], cpu=None, oldest=0x000B0000, sdk=0x001B0200, libraries=APP["libraries"], question="for the network", icon="AppIcon", drawn="Assets.car"):
    """An app as the build makes it, as far as the checks read it."""
    contents = folder / f"{PRODUCT}.app" / "Contents"
    for name in ("MacOS", "Frameworks", "Resources"):
        (contents / name).mkdir(parents=True)
    # mach_header_64 with one command, LC_BUILD_VERSION: macOS, its oldest version, the SDK, one tool.
    header = struct.pack("<16I", 0xFEEDFACF, cpu or CPU[arch], 0, 2, 1, 32, 0, 0, 0x32, 32, 1, oldest, sdk, 1, 3, 0)
    script(contents / "MacOS" / PRODUCT, "")
    (contents / "MacOS" / PRODUCT).write_bytes(header + b"a program")
    for library in libraries:
        (contents / "Frameworks" / library).write_text(f"{library} for {arch}")
    (contents / "Resources" / drawn).write_text("the icon, as macOS draws it")
    info = {"CFBundleIdentifier": id, "CFBundleExecutable": PRODUCT, "CFBundleShortVersionString": version, "LSMinimumSystemVersion": APP["macos"], "NSLocalNetworkUsageDescription": question, "CFBundleIconName": icon}
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))


class Box(unittest.TestCase):
    """A copy of the repository's files in a folder of its own, that trusts the test key."""

    maxDiff = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.t = Path(os.path.realpath(temp.name))
        self.root, self.tools = self.t / "repo", self.t / "tools"
        self.root.mkdir()
        self.tools.mkdir()
        shutil.copytree(REPO / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("app.json", "entitlements.plist", "icon.icns", "release-signer.pub"):
            shutil.copy(REPO / name, self.root / name)
        self.app(key=TEST_PUBLIC_KEY)
        # The made-up apps are small.
        check = self.root / "scripts/check-update-files.py"
        text = check.read_text()
        self.assertIn("40 * MB < size < 250 * MB", text)
        check.write_text(text.replace("40 * MB < size", "0 < size"))
        self.env = {"PATH": f"{self.tools}:/usr/bin:/bin:/usr/sbin:/sbin", "TMPDIR": str(self.t), "HOME": str(self.t), "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}

    def app(self, **change):
        """Changes the copy's app.json."""
        path = self.root / "app.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **change}))

    def built(self, **change):
        """What the build hands over, each Mac's app changed as `change` says."""
        apps = self.t / "apps"
        shutil.rmtree(apps, ignore_errors=True)
        apps.mkdir()
        for arch in CPU:
            made = self.t / f"made-{arch}"
            shutil.rmtree(made, ignore_errors=True)
            fake_app(made, arch, **change.get(arch, {}))
            with tarfile.open(apps / f"app-{arch}.tar", "w") as tar:
                tar.add(made / f"{PRODUCT}.app", f"{PRODUCT}.app")
        return apps

    def run_script(self, *args, python=sys.executable, **env):
        """One of the copy's scripts, a Python one without its pauses."""
        path = self.root / "scripts" / args[0]
        if path.suffix == ".py":
            quick = f"import runpy, sys, time; time.sleep = lambda s: None; sys.argv = sys.argv[1:]; sys.path.insert(0, {str(path.parent)!r}); runpy.run_path({str(path)!r}, run_name='__main__')"
            command = [python, "-B", "-c", quick, str(path)]
        else:
            command = [str(path)]
        return subprocess.run([*command, *map(str, args[1:])], cwd=self.root, env={**self.env, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)

    def output(self):
        """What the scripts wrote for GitHub Actions."""
        path = self.t / "output"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return {m[1]: m[3] for m in re.finditer(r"^(\w+)<<(end-of-\w+)\n(.*?)\n\2$", text, re.M | re.S)}

    # ---- Apple's tools

    def stand_ins(self):
        """Apple's tools that sign, ask Apple or mount: each writes down its call, and apart from it what came by stdin or on a terminal."""
        self.log = self.t / "calls"
        self.log.write_text("")
        self.env["LOG"] = str(self.log)
        # FAIL: a call that goes wrong.
        head = '#!/bin/bash\nprintf \'%s\\n\' "${0##*/} $*" >> "$LOG"\ncase "${0##*/} $*" in ${FAIL:-none}) echo "a stand-in failed" >&2; exit 1 ;; esac\n'
        for tool in ("SetFile", "xattr"):
            script(self.tools / tool, head)
        script(self.tools / "ditto", head + 'if [ "$1" = -c ]; then : > "${@: -1}"; else cp -R "$1" "$2"; fi\n')
        # Both of these name a person, as Apple's do.
        script(self.tools / "security", head + 'if [ "$1" = -i ]; then IFS= read -r line; printf \'by stdin: %s\\n\' "$line" >> "$LOG"; line="${line#?}"; set -- "${line%%\\"*}"; fi\ncase "$1" in\n  set-key-partition-list) echo "    0x00000001 <blob>=\\"A Person\\"" ;;\n  find-identity) printf \'  1) 0123 "Developer ID Application: A Person (TEAM)"\\n     1 valid identities found\\n\' ;;\nesac\n')
        script(
            self.tools / "codesign",
            head
            + 'case "$1 $2" in\n'
            + '  "-dvv "*) printf \'CodeDirectory v=20500 flags=0x10000(runtime)\\nAuthority=Developer ID Application: A Person (%s)\\nTeamIdentifier=%s\\n\' "$TEAM" "$TEAM" ;;\n'
            + f'  "-d --entitlements") cat "{self.root}/entitlements.plist" ;;\nesac\n',
        )
        self.env["TEAM"] = APP["team"]
        script(self.tools / "spctl", head + 'echo "$5: accepted"; echo "source=${SOURCE:-Notarized Developer ID}"; echo "origin=Developer ID Application: A Person (TEAM)"\n')
        script(
            self.tools / "xcrun",
            head
            + 'case "$1 $2 $3" in\n'
            + '  "notarytool store-credentials "*) printf "App-specific password for $5: " > /dev/tty; IFS= read -rs said < /dev/tty; printf \'on a terminal: %s\\n\' "$said" >> "$LOG" ;;\n'
            + '  "notarytool submit "*"/${REFUSED:-none}/"*) printf \'{"id":"an-id","status":"Invalid"}\\n\' ;;\n'
            + '  "notarytool submit "*"/${SILENT:-none}/"*) printf \'%s\' "${SAYS:-}"; exit "${ENDS:-0}" ;;\n'
            + '  "notarytool submit "*) sleep "${TAKES:-0}"; printf \'{"id":"an-id","status":"Accepted"}\\n\' ;;\n'
            + '  "notarytool log "*) echo "why Apple refused it" ;;\nesac\n',
        )
        # An image is a folder in a tar. BUSY: the first detach of each image says that something is busy.
        script(
            self.tools / "hdiutil",
            head
            + 'last="${@: -1}"\ncase "$1" in\n'
            + '  create) : > "$last" ;;\n'
            + '  convert) tar -cf "$last" -C "$(dirname "$2")/volume" . ;;\n'
            + '  attach) if [ -s "$last" ]; then tar -xf "$last" -C "$(dirname "$last")" 2> /dev/null; while [ "$1" != -mountpoint ]; do shift; done; tar -xf "$last" -C "$2"; fi ;;\n'
            + '  detach) if [ -n "${BUSY:-}" ] && [ ! -e "$last.busy" ]; then : > "$last.busy"; echo "hdiutil: Resource busy" >&2; exit 1; fi ;;\nesac\n',
        )

    def calls(self):
        return self.log.read_text().splitlines()


class GitHub:
    """A stand-in for GitHub, as far as release.py asks it: one repository's releases, their files, its tags; and what a build left."""

    def __init__(self, test):
        self.releases, self.tags, self.main, self.asked, self.fails, self.latest = [], {}, {"main-1", "main-2"}, [], [], None
        # Questions that are done, but whose answer gets lost; and the build's artifacts.
        self.loses, self.left = [], []
        # Somebody else with a right to write: called with every question before it is answered, and after.
        self.before = self.after = lambda method, path: None
        self.ids = 100
        # So often installed apps do not find the latest version yet.
        self.hides = 0
        # GitHub's immutable releases: a published one keeps its files, and is no draft again.
        self.immutable = False
        github = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                github.asked.append((self.command, self.path, self.headers.get("Authorization")))
                github.before(self.command, self.path)
                code, said, where = github.say(self.command, self.path, body, self.headers)
                github.after(self.command, self.path)
                lost = next((part for part in github.loses if code < 400 and part in f"{self.command} {self.path}"), None)
                if lost:
                    github.loses.remove(lost)
                    code, said, where = 502, {}, None
                data = said if isinstance(said, bytes) else b"" if said is None else json.dumps(said).encode()
                self.send_response(code)
                if where:
                    self.send_header("Location", where)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)

    def new(self):
        self.ids += 1
        return self.ids

    def release(self, tag, draft=False, name=None, latest=False):
        found = {"id": self.new(), "tag_name": tag, "name": name or f"{PRODUCT} {tag}", "draft": draft, "prerelease": False, "body": "", "assets": []}
        self.releases.insert(0, found)
        if latest:
            self.latest = found["id"]
        return found

    def put(self, release, name, data):
        release["assets"] = [a for a in release["assets"] if a["name"] != name]
        release["assets"].append({"id": self.new(), "name": name, "size": len(data), "digest": f"sha256:{hashlib.sha256(data).hexdigest()}", "data": data})

    def leave(self, data, name="apps", run="1234567890", **change):
        """An artifact of a build's run."""
        self.left.append({"id": self.new(), "name": name, "size_in_bytes": len(data), "expired": False, "run": run, "data": data, **change})

    def by_id(self, id):
        return next((r for r in self.releases if r["id"] == int(id)), None)

    def seen(self, release):
        return {**release, "upload_url": f"{self.url}/uploads/{release['id']}/assets{{?name,label}}", "assets": [self.asset(a) for a in release["assets"]]}

    def asset(self, asset):
        return {k: v for k, v in asset.items() if k != "data"}

    def commit(self, name):
        """What a commit's name means. GitHub does not say which one the short name `main` is when a tag is called so, too: here the tag."""
        return self.tags.get("main", {"sha": "main-2"})["sha"] if name == "main" else name

    def say(self, method, path, body, headers):
        """(status, answer, where to go instead)"""
        for i, (part, code, said) in enumerate(self.fails):
            if part in f"{method} {path}":
                del self.fails[i]
                return code, said, None
        url = urlsplit(path)
        query = parse_qs(url.query)
        parts = url.path.strip("/").split("/")
        api, public = f"/repos/{REPOSITORY}/", f"/{REPOSITORY}/releases/"
        live = self.by_id(self.latest) if self.latest else None
        if url.path.startswith(public):
            # As anybody gets it.
            if parts[-3:] == ["latest", "download", "latest.json"]:
                if self.hides:
                    self.hides -= 1
                    return 404, {}, None
                asset = next((a for a in live["assets"] if a["name"] == "latest.json"), None)
            else:
                release = next((r for r in self.releases if r["tag_name"] == parts[-2] and not r["draft"]), {"assets": []})
                asset = next((a for a in release["assets"] if a["name"] == parts[-1]), None)
            return (302, None, f"{self.url}/storage/{asset['id']}") if asset else (404, {}, None)
        if parts[0] == "storage":
            return 200, next(a["data"] for r in [{"assets": self.left}, *self.releases] for a in r["assets"] if a["id"] == int(parts[1])), None
        if url.path.startswith(f"/repos/{BUILD_REPO}/actions/"):
            if headers.get("Authorization") != f"Bearer {BUILD_TOKEN}":
                return 404, {}, None
            # (GitHub does so here, where a release's files need just this word.)
            if headers.get("Accept") == "application/octet-stream":
                return 415, {}, None
            what = parts[4:]
            if what[0] == "runs" and what[2:] == ["artifacts"]:
                left = [self.asset(a) for a in self.left if a["run"] == what[1] and a["name"] == query["name"][0]]
                return 200, {"total_count": len(left), "artifacts": left}, None
            if what[0] == "artifacts" and what[2:] == ["zip"]:
                return 302, None, f"{self.url}/storage/{what[1]}"
        if not (headers.get("Authorization") or "").startswith("Bearer "):
            return 401, {}, None
        if parts[0] == "uploads":
            release, name = self.by_id(parts[1]), query["name"][0]
            if any(a["name"] == name for a in release["assets"]):
                return 422, {"errors": [{"code": "already_exists"}]}, None
            self.put(release, name, body)
            return 201, self.asset(release["assets"][-1]), None
        if not url.path.startswith(api):
            return 404, {}, None
        what = url.path[len(api):].split("/")
        if method == "GET" and what == ["releases"]:
            page, size = int(query["page"][0]), int(query["per_page"][0])
            return 200, [self.seen(r) for r in self.releases][(page - 1) * size : page * size], None
        if method == "POST" and what == ["releases"]:
            asked = json.loads(body)
            assert asked["draft"] and asked["target_commitish"] == "main-2", asked
            return 201, self.seen(self.release(asked["tag_name"], draft=True, name=asked["name"])), None
        if method == "GET" and what == ["releases", "latest"]:
            return (200, self.seen(live), None) if live else (404, {}, None)
        if what[:2] == ["releases", "assets"]:
            release, asset = next(((r, a) for r in self.releases for a in r["assets"] if a["id"] == int(what[2])), (None, None))
            if not asset:
                return 404, {}, None
            if method == "DELETE":
                release["assets"].remove(asset)
                return 204, None, None
            return 302, None, f"{self.url}/storage/{asset['id']}"
        if what[0] == "releases":
            release = self.by_id(what[1])
            if not release:
                return 404, {}, None
            if what[2:] == ["assets"]:
                return 200, [self.asset(a) for a in release["assets"]], None
            if self.immutable and method == "PATCH" and not release["draft"] and json.loads(body).get("draft"):
                return 422, {}, None
            if method == "PATCH":
                change = json.loads(body)
                if change.pop("make_latest", None) == "true":
                    self.latest = release["id"]
                target = change.pop("target_commitish", None)
                release.update(change)
                if not release["draft"]:
                    self.tags.setdefault(release["tag_name"], {"type": "commit", "sha": self.commit(target)})
                elif self.latest == release["id"]:
                    self.latest = None
            return 200, self.seen(release), None
        if what[:3] == ["git", "matching-refs", "tags"]:
            return 200, [{"ref": f"refs/tags/{t}", "object": o} for t, o in self.tags.items() if t.startswith(what[3])], None
        if what == ["git", "ref", "heads", "main"]:
            return 200, {"ref": "refs/heads/main", "object": {"type": "commit", "sha": "main-2"}}, None
        if what[0] == "compare":
            base, sha = map(self.commit, what[1].split("..."))
            if sha == "of-another-history":
                return 404, {"message": f"No common ancestor between {base} and {sha}."}, None
            return 200, {"status": "identical" if sha == base else "behind" if base == "main-2" and sha in self.main else "diverged"}, None
        raise AssertionError(f"{method} {path}")
