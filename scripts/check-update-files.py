#!/usr/bin/env python3
"""Checks that installed apps can take an update, before it is published.

    scripts/check-update-files.py <folder> --from v2.1.0 --version 2.3.0
    scripts/check-update-files.py --built <folder> --version 2.3.0

`<folder>` holds the signed files of the release `--version`: for each Mac a disk
image, an update and its signature, and latest.json. `--from` is the version
installed apps have. Their updater key, bundle id and name are those in app.json:
the new files must fit them, or the update is refused or lands beside the
installed app. On a Mac it also asks codesign, Gatekeeper and the notarization
ticket, and opens the disk images.

`--built`: the folder is what the build hands over, app-aarch64.tar and
app-x64.tar, signed by nobody yet. Everything about the apps is checked but
their signatures. The build asks this, and the sign job before it signs them.
What only the build can know of its app, it checks by itself.

It installs nothing and runs nothing of the files.
"""

import argparse
import datetime
import filecmp
import json
import os
import plistlib
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import minisign
from app import APP, HOME, PLATFORMS, ROOT, address, image, update

# The processor a program is for, as its Mach-O header says it.
CPU = {"aarch64": 0x0100000C, "x64": 0x01000007}
# macOS and its web view choose some behaviour by the SDK an app was built with,
# so it can look or act differently although no line of it changed.
SDK_CHANGED = "the build's Xcode has changed. Look at both apps on the newest and on an older macOS first. All well: set sdk in app.json to the new one"
MB = 1 << 20

failed = 0


def check(ok, what, but=""):
    global failed
    failed += not ok
    print(("ok    " if ok else "WRONG ") + what + ("" if ok else f" {but}"))
    return ok


def numbers(version):
    return tuple(int(n) for n in version.split("."))


def run(*tool):
    out = subprocess.run(tool, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    return out.returncode == 0, out.stdout.strip()


def systems(binary):
    """The oldest macOS a program starts on, and the SDK it was built with (its Mach-O header)."""
    at = 32
    for _ in range(struct.unpack_from("<I", binary, 16)[0]):
        command, size = struct.unpack_from("<II", binary, at)
        if command in (0x32, 0x24):  # LC_BUILD_VERSION (with a platform first), LC_VERSION_MIN_MACOSX
            return ["{}.{}".format(v >> 16, v >> 8 & 0xFF) for v in struct.unpack_from("<II", binary, at + (12 if command == 0x32 else 8))]
        at += size
    return None, None


def the_app(archive, version, arch, signed, folder):
    """Checks the app in `archive` and leaves it in `folder`."""
    with tarfile.open(archive) as tar:
        entries = tar.getmembers()
        roots = {e.name.split("/")[0] for e in entries if e.name.strip("./")}
        fits = check(roots == {f"{APP['name']}.app"}, f"it holds {APP['name']}.app, which replaces the installed one", f"(it holds {roots})")
        odd = [e.name for e in entries if e.name.startswith("/") or ".." in e.name.split("/") or not (e.isfile() or e.isdir())]
        # Python stops at an entry that it cannot read, where macOS's tar goes on: it would unpack, to be signed, what nobody has looked at.
        tar.fileobj.seek(tar.offset)
        whole = not any(block.strip(b"\0") for block in iter(lambda: tar.fileobj.read(MB), b""))
        # Nothing of it is unpacked otherwise.
        if not check(whole, "nothing lies behind its last file") or not check(not odd, "every path in it stays inside, and it holds no link", f"({odd[:3]})") or not fits:
            return None
        tar.extractall(folder, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    app = Path(folder) / f"{APP['name']}.app"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    check(info["CFBundleIdentifier"] == APP["id"], f"its bundle id is {APP['id']}", f"(it is {info['CFBundleIdentifier']})")
    check(info["CFBundleShortVersionString"] == version, f"its version is {version}", f"(it is {info['CFBundleShortVersionString']})")
    check(info.get("LSMinimumSystemVersion") == APP["macos"], f"it says it needs macOS {APP['macos']}", f"(it says {info.get('LSMinimumSystemVersion')})")
    check(bool(info.get("NSLocalNetworkUsageDescription")), "macOS's local network question has its text")
    check(info.get("CFBundleIconName") == "AppIcon" and (app / "Contents/Resources/Assets.car").is_file(), "it brings the icon that macOS 26 and later draw themselves")
    programs = {p.name for p in (app / "Contents/MacOS").iterdir()}
    if not check(programs == {info["CFBundleExecutable"]}, "it holds one program", f"(it holds {programs})"):
        return None
    libraries = {p.name for p in (app / "Contents/Frameworks").glob("*")}
    check(libraries == set(APP["libraries"]), f"it holds RED's {len(APP['libraries'])} libraries", f"(it holds {libraries})")
    binary = (app / "Contents/MacOS" / info["CFBundleExecutable"]).read_bytes()
    if not check(struct.unpack("<II", binary[:8]) == (0xFEEDFACF, CPU[arch]), "its program is built for this processor"):
        return None
    oldest, sdk = systems(binary)
    check(oldest is not None and numbers(oldest) <= numbers(APP["macos"]), f"its program starts on macOS {APP['macos']}", f"(it needs {oldest})")
    # (Not asked of signed files: they were asked before, and releases up to 2.1.0 had another SDK.)
    if not signed:
        check(sdk is not None and sdk.split(".")[0] == APP["sdk"], f"it is built with the SDK of macOS {APP['sdk']}", f"(it is macOS {sdk}'s: {SDK_CHANGED})")
    if signed and sys.platform == "darwin":
        the_signature(app)
    return app


def the_signature(app):
    ok, out = run("codesign", "--verify", "--deep", "--strict", str(app))
    check(ok, "its signature is whole", f"({out[-300:]})")
    ok, out = run("codesign", "-dvv", str(app))
    # (Without what codesign says: that names a person, and everybody can read this.)
    ours = "Authority=Developer ID Application: " in out and f"TeamIdentifier={APP['team']}" in out.splitlines()
    check(ok and ours, f"it is signed with the Developer ID of team {APP['team']}")
    check(ok and re.search(r"flags=0x\w+\([^)]*\bruntime\b", out) is not None, "it runs under the hardened runtime")
    allowed = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(app)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    wanted = plistlib.loads((ROOT / "entitlements.plist").read_bytes())
    check(bool(allowed) and plistlib.loads(allowed) == wanted, "its entitlements are those of entitlements.plist")
    ok, out = run("spctl", "--assess", "-vv", "--type", "execute", str(app))
    said = [line for line in out.splitlines() if not line.startswith("origin=")]  # the same person
    check(ok and "source=Notarized Developer ID" in out, "Gatekeeper accepts it", f"({said})")
    ok, out = run("xcrun", "stapler", "validate", str(app))
    check(ok, "its notarization ticket is stapled", f"({out[-300:]})")


def same(a, b):
    """Two folders hold the same files, byte for byte."""
    files = lambda root: {p.relative_to(root) for p in root.rglob("*") if not p.is_dir()}
    return files(a) == files(b) and all(filecmp.cmp(a / f, b / f, shallow=False) for f in files(a))


def the_image(path, app):
    """The disk image for a first install: its ticket, and the update's app in it."""
    ok, out = run("xcrun", "stapler", "validate", str(path))
    check(ok, "its notarization ticket is stapled", f"({out[-300:]})")
    with tempfile.TemporaryDirectory() as mount:
        ok, out = run("hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", mount, str(path))
        if not check(ok, "it opens", f"({out[-300:]})"):
            return
        try:
            inside = Path(mount)
            check(app is not None and same(inside / f"{APP['name']}.app", app), "it holds the same app as the update")
            link = inside / "Applications"
            check(link.is_symlink() and os.readlink(link) == "/Applications", "it shows the Applications folder beside the app")
        finally:
            run("hdiutil", "detach", "-force", mount)


def the_built(folder, version):
    """What the build hands over: the two archives and nothing else, each an app for its Mac."""
    names = sorted(p.name for p in folder.iterdir())
    if not check(names == ["app-aarch64.tar", "app-x64.tar"], "the build handed over both Macs' apps and nothing else", f"(it handed over {names})"):
        return
    for platform, arch in PLATFORMS.items():
        print(f"\n{platform}")
        archive = folder / f"app-{arch}.tar"
        size = archive.stat().st_size
        plain = archive.is_file() and not archive.is_symlink()
        if check(plain and 40 * MB < size < 250 * MB, f"{archive.name} has the size of an app", f"({size} bytes)"):
            with tempfile.TemporaryDirectory() as temp:
                the_app(archive, version, arch, False, temp)


def the_release(folder, version, installed):
    files = {p.name: p for p in folder.rglob("*") if p.is_file()}
    if not check("latest.json" in files, "there is a latest.json"):
        return
    latest = json.loads(files["latest.json"].read_text())
    check(latest["version"] == version, f"latest.json is for {version}", f"(it is for {latest['version']})")
    check(numbers(version) > numbers(installed), f"it is newer than the installed {installed}")
    check(bool(latest.get("notes")), "it has the text the installed app shows (notes)")
    try:
        datetime.datetime.strptime(latest.get("pub_date", ""), "%Y-%m-%dT%H:%M:%SZ")
        check(True, "its date can be read (pub_date)")
    except ValueError as e:
        check(False, "its date can be read (pub_date)", f"({e})")
    check(set(latest["platforms"]) == set(PLATFORMS), "it has both Macs, Apple silicon and Intel", f"(it has {sorted(latest['platforms'])})")
    for platform, arch in PLATFORMS.items():
        print(f"\n{platform}")
        name = update(arch)
        entry = latest["platforms"].get(platform, {})
        check(entry.get("url") == address(version, arch), f"its address is the release's file, where installed apps look ({HOME})", f"({entry.get('url')})")
        if not check(name in files and f"{name}.sig" in files, f"{name} is there"):
            continue
        check(entry.get("signature") == files[f"{name}.sig"].read_text().strip(), "latest.json has the file's signature")
        if check(minisign.verify(APP["key"], entry.get("signature", ""), minisign.digest(files[name])), "the key installed apps trust accepts the signature"):
            # (The signatures of releases before 2.3.0 say neither.)
            said = [minisign.says(entry["signature"]).get(what) for what in ("version", "arch")]
            check(said == [version, arch], f"the signature is for {version} on this processor", f"(it is for {said[0]} on {said[1]})")
        with tempfile.TemporaryDirectory() as temp:
            app = the_app(files[name], version, arch, True, temp)
            first = image(version, arch)
            if check(first in files, f"{first}, for a first install, is there") and sys.platform == "darwin":
                the_image(files[first], app)


def a_version(text):
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", text):
        raise argparse.ArgumentTypeError("a version is written like 2.3.0")
    return text.lstrip("v")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--version", type=a_version, required=True, help="the release's version")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--from", dest="installed", type=a_version, help="the version installed apps have")
    how.add_argument("--built", action="store_true", help="the build's apps, which nobody has signed yet")
    args = parser.parse_args()
    if args.built:
        the_built(args.folder, args.version)
        good = "Both apps can be signed."
    else:
        the_release(args.folder, args.version, args.installed)
        good = f"An installed {args.installed} can take this update."
    print(f"\n{good if not failed else str(failed) + ' wrong.'}")


if __name__ == "__main__":
    main()
    sys.exit(1 if failed else 0)
