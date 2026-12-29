#!/usr/bin/env python3
"""Everything the release workflow (.github/workflows/release.yml) does beside signing.

In the order the workflow does it:

    scripts/release.py quiet                    from here on the log shows *** in the place of the files' name
    scripts/release.py asked                    what is asked for has its one form, the build signed it, and it is a new version
    scripts/release.py fetch <folder> <apps>    the build's files: notes.md into <folder>, the two apps into <apps>
    scripts/release.py write <folder> <notes>   latest.json beside the six signed files, and the sums of all seven
    scripts/release.py put <folder>             the seven, from <folder> into a draft release that holds nothing else
    scripts/release.py take-signed <folder>     the seven, from the draft into <folder>
    scripts/release.py publish                  the draft goes live, if it holds the seven and nothing else

The app is built elsewhere. The build signs a list (the version, whether it is a
dry run, and the sums of app-aarch64.tar, app-x64.tar and notes.md). While this
runs, these files and the list, as release.txt, wait packed as one file on
copy.silkrock.de, under a name that nobody can guess. That name, the list and its
signature come with the question. Who may start this workflow can ask for anything,
and the web space only carries the files, so nothing is believed but what the build
signed (release-signer.pub, on main): these files, for this version, for a release
or for a dry run. The version must be newer than any that was published, as an old
signed list stays signed. What was signed here goes on by its sums, from job to job
through GitHub, never through the draft: the draft only carries the files.

It reads TAG (the version with its v), DRY_RUN, REQUEST, FILES (the files' name),
LIST and SIGNATURE from the question, DRAFT (the draft's number) and SUMS (as shasum
writes them) from the job before, and GH_TOKEN, the job's own token; `quiet` and
`fetch` need none. GITHUB_SHA is the commit of main it runs on, which gets the
version's tag. What it finds goes to GITHUB_OUTPUT.

Everybody can read what this prints.
"""

import hashlib
import http.client
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from app import APP, HOME, PLATFORMS, ROOT, address, image, update

API = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{'/'.join(HOME.split('/')[-2:])}"
# Where the build's files wait, and the only form their name may have.
WAITING = "https://copy.silkrock.de/handed-over-{}.zip"
NAME = re.compile("[0-9a-f]{64}")
MB = 1 << 20
VERSION = re.compile(r"v(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
# What the build's list names, in this order, and the most each may weigh: with the list itself no more than 600 MB, and packed no more than PACKED.
LISTED = {"app-aarch64.tar": 250 * MB, "app-x64.tar": 250 * MB, "notes.md": 100_000}
BUILT = {**LISTED, "release.txt": 1000}
PACKED = 400 * MB
# (Their form is also the most the list and its signature may weigh.)
LIST = re.compile(
    rf"{re.escape(APP['name'])} (?P<tag>v[0-9.]{{5,17}})(?P<dry> dry run)?\n{''.join(f'([0-9a-f]{{64}})  {re.escape(name)}{chr(10)}' for name in LISTED)}"
)
SIGNATURE = re.compile("-----BEGIN SSH SIGNATURE-----\n([A-Za-z0-9+/=]{1,70}\n){1,10}-----END SSH SIGNATURE-----\n?")
# The build's signer: who (as ssh-keygen names it), for what, and the only form release-signer.pub may have.
SIGNER, PURPOSE = "silkrock-copy-build", "silkrock-copy-release"
SIGNER_LINE = re.compile(rf'{SIGNER} namespaces="{PURPOSE}" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{{43}}\n')
# The seconds between one try and the next.
WAITS = (2, 5, 10, 20)


class Refused(Exception):
    """Why the release stops here."""


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        for name, value in values.items():
            print(f"{name}<<end-of-{name}\n{value}\nend-of-{name}", file=file)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(MB):
            h.update(block)
    return h.hexdigest()


# ---- GitHub


def once(method, url, data=None, headers=(), timeout=60):
    """One question to GitHub. The token goes to GitHub alone, and not on to where GitHub sends us."""
    request = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/vnd.github+json", **dict(headers)})
    request.add_unredirected_header("Authorization", f"Bearer {os.environ['GH_TOKEN']}")
    return urllib.request.urlopen(request, timeout=timeout)


def patiently(what, attempt, who="GitHub"):
    """What `attempt` gives. GitHub answers now and then with nothing or an error: then it is asked again."""
    for wait in (*WAITS, None):
        try:
            return attempt()
        except urllib.error.HTTPError as e:
            why = f"error {e.code}"
        except ValueError:
            why = "an answer with nothing in it"
        except (OSError, http.client.HTTPException) as e:
            why = type(e).__name__
        print(f"{who} did not {what}: {why}.", flush=True)
        if wait is not None:
            time.sleep(wait)
    raise Refused(f"{who} does not {what} ({why}). Later, start again.")


def ask(method, url, body=None, want="id"):
    """GitHub's answer, with `want` in it (or a list)."""
    with once(method, url, None if body is None else json.dumps(body).encode()) as answer:
        said = json.loads(answer.read())
    if not (isinstance(said, list) if want is list else isinstance(said, dict) and want in said):
        raise ValueError
    return said


def github(method, path, body=None, want="id"):
    return patiently(f"answer {method} {path}", lambda: ask(method, f"{API}/{path}", body, want))


def releases():
    found = []
    for page in range(1, 100):
        some = github("GET", f"releases?per_page=100&page={page}", want=list)
        found += some
        if len(some) < 100:
            return found
    raise Refused("there are more releases than this script reads.")


def assets(draft):
    return github("GET", f"releases/{draft}/assets?per_page=100", want=list)


def remove(asset):
    def attempt():
        try:
            once("DELETE", f"{API}/releases/assets/{asset['id']}").close()
        except urllib.error.HTTPError as e:
            if e.code != 404:  # (Then an earlier try did it, and its answer got lost.)
                raise

    patiently("take a file out of the draft", attempt)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """An answer that sends us elsewhere is a wrong one."""

    def redirect_request(self, *_):
        return None


def pour(source, path, most):
    """All of `source` into a file, counted while it comes."""
    size = 0
    with open(path, "wb") as file:
        while block := source.read(MB):
            size += len(block)
            if size > most:
                raise Refused(f"{path.name} is bigger than it can be.")
            file.write(block)
    return size


def download(url, path, size, most, **headers):
    def attempt():
        with once("GET", url, headers=headers) as answer:
            if pour(answer, path, most) != size:
                raise ValueError

    patiently(f"give {path.name}", attempt)


def take(asset, path, most):
    """One file of the draft."""
    download(f"{API}/releases/assets/{int(asset['id'])}", path, asset["size"], most, Accept="application/octet-stream")


def upload(draft, path):
    """One file into the draft, in the place of one with its name."""
    where = github("GET", f"releases/{draft}", want="upload_url")["upload_url"].split("{")[0]

    def attempt():
        # (Also what a broken upload left.)
        for asset in assets(draft):
            if asset["name"] == path.name:
                remove(asset)
        with open(path, "rb") as file:
            headers = {"Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)}
            with once("POST", f"{where}?name={path.name}", file, headers, timeout=300) as answer:
                answer.read()

    patiently(f"take {path.name}", attempt)


# ---- Versions and files


def numbers(tag):
    return tuple(map(int, VERSION.fullmatch(tag).groups()))


def seven(tag):
    """The files of a release."""
    version = tag[1:]
    return sorted(["latest.json"] + [name for arch in PLATFORMS.values() for name in (image(version, arch), update(arch), f"{update(arch)}.sig")])


def sums_of(tag):
    """SUMS by name: those of the seven files of this version and no other."""
    sums = {name: digest for digest, _, name in (line.partition("  ") for line in os.environ["SUMS"].splitlines())}
    if sorted(sums) != seven(tag) or not all(re.fullmatch("[0-9a-f]{64}", digest) for digest in sums.values()):
        raise Refused(f"these are not the sums of the files of {tag}.")
    return sums


def holds(draft):
    """What lies in a release, by GitHub's own sums."""

    def attempt():
        there = {asset["name"]: (asset.get("digest") or "").replace("sha256:", "") for asset in assets(draft)}
        if not all(there.values()):
            raise ValueError
        return there

    return patiently("say the sums of the release's files", attempt)


def newer(tag):
    """`tag` is newer than every version ever published; the version installed apps have, and what to go back to.

    An old signed list must not be used again, also when somebody made an older
    release the latest one: then he took back what came after it.
    """
    live = github("GET", "releases/latest", want="tag_name")["tag_name"]
    published = {r["tag_name"]: r["id"] for r in releases() if not r["draft"] and VERSION.fullmatch(r["tag_name"] or "")}
    if live not in published:
        raise Refused("GitHub does not say which version installed apps have. Later, start again.")
    newest = max(published, key=numbers)
    if numbers(tag) <= numbers(newest):
        raise Refused(f"{tag} is not newer than {newest}, which was published already. Raise the version.")
    print(f"Installed apps have {live}.")
    return live, published[live]


def draft_of(tag):
    """The number of the version's draft, or None. (Known by its tag or by its name: one of the two may be missing.)"""
    drafts = [r["id"] for r in releases() if r["draft"] and (r["tag_name"] == tag or r["name"] == f"{APP['name']} {tag}")]
    if len(drafts) > 1:
        raise Refused(f"there are {len(drafts)} drafts of {tag}, and nobody could say which one counts. Delete them, then start again.")
    return drafts[0] if drafts else None


def of(tag):
    """What a release says of itself. GitHub makes the version's tag from the commit, which it is told in full: the name main could also mean a tag."""
    return {"tag_name": tag, "target_commitish": os.environ["GITHUB_SHA"], "name": f"{APP['name']} {tag}", "prerelease": False}


def make_draft(tag):
    """The version's draft: the one that is there (also from a try whose answer got lost), or a new one."""
    new = {**of(tag), "draft": True}
    return patiently("make the draft", lambda: draft_of(tag) or ask("POST", f"{API}/releases", new)["id"])


def on_main(tag):
    """The version's tag, if it is there already, names a commit of main: its source is what the release's page offers.

    main by its full name: in a comparison the short one could also mean a tag called main, which everybody who may write here can make.
    """
    ref = next((r["object"] for r in github("GET", f"git/matching-refs/tags/{tag}", want=list) if r["ref"] == f"refs/tags/{tag}"), None)
    if not ref:
        return
    main = github("GET", "git/ref/heads/main", want="object")["object"]["sha"]

    def beside():
        try:
            return ask("GET", f"{API}/compare/{main}...{ref['sha']}", want="status")["status"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            return "of another history"  # (So GitHub says that two commits have nothing in common.)

    if ref["type"] != "commit" or patiently("compare the version's tag with main", beside) not in ("identical", "behind"):
        raise Refused(f"the tag {tag} is there already, on something that is not on main. Remove it, then start again.")


# ---- What the workflow calls


def quiet():
    """GitHub shows every step's settings in the log. (The name comes from its own file of the question, so that no step shows it before.)"""
    try:
        name = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["inputs"]["files"]
    except (OSError, ValueError, KeyError, TypeError):
        name = None
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Refused("the files' name is no number of 64 small hex digits.")
    print(f"::add-mask::{name}")


def asked():
    tag, dry_run, request, files, listed, signature = (os.environ[name] for name in ("TAG", "DRY_RUN", "REQUEST", "FILES", "LIST", "SIGNATURE"))
    if not VERSION.fullmatch(tag):
        raise Refused(f"{ascii(tag[:40])} is no version. Write it like v2.3.0.")
    if dry_run not in ("true", "false"):
        raise Refused(f"dry_run is true or false, not {ascii(dry_run[:40])}.")
    if not re.fullmatch("[0-9a-f]{32}", request):
        raise Refused("the request is no number of 32 small hex digits.")
    if not NAME.fullmatch(files):
        raise Refused("the files' name is no number of 64 small hex digits.")
    # (On its way here the list may lose its last line end, and nothing else.)
    listed += "" if listed.endswith("\n") else "\n"
    said = LIST.fullmatch(listed)
    if not said:
        raise Refused("the list does not have its one form.")
    if not SIGNATURE.fullmatch(signature):
        raise Refused("the list's signature does not have its one form.")
    signer = ROOT / "release-signer.pub"
    if not SIGNER_LINE.fullmatch(signer.read_text(encoding="utf-8")):
        raise Refused("release-signer.pub does not hold the one line with the key of the build's signer. Without it nothing can be signed or published.")
    with tempfile.TemporaryDirectory() as temp:
        proof = Path(temp) / "release.txt.sig"
        proof.write_text(signature)
        verified = subprocess.run(
            ["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(signer), "-I", SIGNER, "-n", PURPOSE, "-s", str(proof)],
            input=listed.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    if verified.returncode != 0:
        raise Refused("the build did not sign this list.")
    if said["tag"] != tag:
        raise Refused(f"the build signed this list for {said['tag']}, not for {tag}.")
    asked_for, signed_for = ("dry run" if dry else "release" for dry in (dry_run == "true", said["dry"]))
    if asked_for != signed_for:
        raise Refused(f"the build signed this list for a {signed_for}, but a {asked_for} was asked for.")
    before, _ = newer(tag)
    draft_of(tag)  # (Refuses two of them, before an hour of work.)
    print(f"The build signed this list for a {asked_for} of {tag}.")
    output(tag=tag, files=files, list=listed, before=before, publish="false" if said["dry"] else "true")


def fetch(folder, apps):
    listed = os.environ["LIST"]
    files = {name: (apps if name.endswith(".tar") else folder) / name for name in BUILT}

    def plain(entry):
        # (Packed in another way it could not be unpacked, and counted, a little at a time.)
        return stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG) and entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)

    # What goes wrong here does not say where the files lie.
    try:
        folder.mkdir()
        apps.mkdir()
        with tempfile.TemporaryDirectory() as temp:
            packed = Path(temp) / "apps.zip"

            def load():
                # (Without any token: this is not GitHub. A download that broke off ends like a whole one, so its length is looked at.)
                with urllib.request.build_opener(NoRedirect).open(WAITING.format(os.environ["FILES"]), timeout=60) as answer:
                    if pour(answer, packed, PACKED) != int(answer.headers["Content-Length"] or -1):
                        raise ValueError

            patiently("give the build's files", load, who="The web space")
            with zipfile.ZipFile(packed) as archive:
                if sorted(e.filename for e in archive.infolist()) != sorted(BUILT) or not all(map(plain, archive.infolist())):
                    raise Refused(f"the build did not leave exactly the files {', '.join(BUILT)}.")
                for name, most in BUILT.items():
                    if archive.getinfo(name).file_size > most:
                        raise Refused(f"{name} is bigger than it can be.")
                    with archive.open(name) as file:
                        pour(file, files[name], most)
    except Refused:
        raise
    except Exception as e:
        raise Refused(f"the build's files cannot be read ({type(e).__name__}).") from None
    if files["release.txt"].read_bytes() != listed.encode():
        raise Refused("the build's release.txt is not the list that was asked for.")
    for name, digest in zip(LISTED, LIST.fullmatch(listed).groups()[2:]):
        if sha256(files[name]) != digest:
            raise Refused(f"{name} is not the file the build signed.")
    try:
        if not files["notes.md"].read_bytes().decode().strip():
            raise ValueError
    except ValueError:
        raise Refused("notes.md holds no text for the people who get the update.") from None
    print("These are exactly the files the build signed.")


def write(folder, notes):
    tag = os.environ["TAG"]
    signed = [name for name in seven(tag) if name != "latest.json"]
    if sorted(p.name for p in folder.iterdir()) != signed:
        raise Refused(f"these are not the six signed files of {tag}.")
    # The file every installed app reads to update itself. Tauri 1.8.3's updater
    # reads 'notes' and 'pub_date' (RFC 3339); 'body' and 'date', which it
    # ignores, stay for what reads the file otherwise.
    text = notes.read_bytes().decode().rstrip("\n")
    date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    platforms = {
        platform: {"signature": (folder / f"{update(arch)}.sig").read_text(encoding="utf-8"), "url": address(tag[1:], arch)}
        for platform, arch in PLATFORMS.items()
    }
    latest = {"version": tag[1:], "notes": text, "pub_date": date, "body": text, "date": date, "platforms": platforms}
    (folder / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output(sums="\n".join(f"{sha256(folder / name)}  {name}" for name in seven(tag)))


def put(folder):
    tag = os.environ["TAG"]
    sums = sums_of(tag)
    draft = make_draft(tag)
    for asset in assets(draft):
        remove(asset)
    for name in sums:
        upload(draft, folder / name)
        print(f"Put {name} into the draft.", flush=True)
    if holds(draft) != sums:
        raise Refused("the draft does not hold exactly the files that were signed.")
    output(draft=draft)


def take_signed(folder):
    sums = sums_of(os.environ["TAG"])
    there = {asset["name"]: asset for asset in assets(os.environ["DRAFT"])}
    folder.mkdir()
    for name, digest in sums.items():
        if name not in there:
            raise Refused(f"the draft holds no {name}.")
        take(there[name], folder / name, 250 * MB)
        if sha256(folder / name) != digest:
            raise Refused(f"{name} is not the file that was signed.")
        print(f"Took {name}.", flush=True)


def found(sums):
    """What an installed app gets now is this release: latest.json and the updates it names, byte for byte. (Asked without any token.)"""

    def get(url):
        h, start = hashlib.sha256(), b""
        with urllib.request.urlopen(url, timeout=20) as answer:
            while block := answer.read(MB):
                h.update(block)
                start = start or block
        return h.hexdigest(), start

    try:
        digest, latest = get(APP["endpoints"][0])
        if digest != sums["latest.json"]:
            return False
        urls = [entry["url"] for entry in json.loads(latest)["platforms"].values()]
        return all(get(url)[0] == sums[url.rsplit("/", 1)[1]] for url in urls)
    except (OSError, ValueError, http.client.HTTPException):
        return False


def publish():
    tag, draft = os.environ["TAG"], int(os.environ["DRAFT"])
    sums = sums_of(tag)
    on_main(tag)
    there = {asset["name"]: asset for asset in assets(draft)}
    if set(there) != set(sums):
        raise Refused("the draft does not hold exactly the seven signed files.")
    for name in sums:
        if name.endswith((".dmg", ".tar.gz")) and not 10_000_000 <= there[name]["size"] <= 200_000_000:
            raise Refused(f"{name} has {there[name]['size']} bytes, which is no app.")
    with tempfile.TemporaryDirectory() as temp:
        latest = Path(temp) / "latest.json"
        take(there["latest.json"], latest, MB)
        if sha256(latest) != sums["latest.json"]:
            raise Refused("latest.json is not the file that was signed.")
        notes = json.loads(latest.read_bytes())["notes"]

    # The last moment to see that another version went live meanwhile, or that somebody changed the draft.
    before, back = newer(tag)
    if holds(draft) != sums:
        raise Refused("the draft does not hold exactly the seven files that were signed and checked.")
    try:
        github("PATCH", f"releases/{draft}", {**of(tag), "body": notes, "draft": False, "make_latest": "true"})
        print(f"Published {tag}; the latest was {before}.", flush=True)
        for _ in range(24):
            if found(sums):
                break
            time.sleep(5)
        else:
            raise Refused(f"installed apps did not find {tag} within two minutes.")
        # Nobody changed anything while it went live.
        on_main(tag)
        if holds(draft) != sums:
            raise Refused("the release does not hold exactly the seven files that were signed and checked.")
    except Exception as e:
        why = e if isinstance(e, Refused) else f"{type(e).__name__} while {tag} went live."
        # Installed apps read the latest release: the one before is it again, and this one a draft, which the next try uses.
        try:
            github("PATCH", f"releases/{back}", {"make_latest": "true"})
        except Refused as stuck:
            raise Refused(f"{why} And it could not be taken back: {stuck} Make {before} the latest release by hand, now.") from None
        try:
            github("PATCH", f"releases/{draft}", {"draft": True})
        except Refused:
            # So it is where the repository's releases are immutable, which keeps a published file from being changed. (Published
            # it is out of harm's way: its number is taken, so no other start publishes it.)
            raise Refused(f"{why} The latest release is {before} again, but {tag} stays published. Leave it there, and raise the version.") from None
        raise Refused(f"{why} The latest release is {before} again, and {tag} a draft.") from None
    print(f"Installed apps find {tag}.")


COMMANDS = {"quiet": (quiet, 0), "asked": (asked, 0), "fetch": (fetch, 2), "write": (write, 2), "put": (put, 1), "take-signed": (take_signed, 1), "publish": (publish, 0)}


def main(args):
    command, count = COMMANDS.get(args[0] if args else "", (None, 0))
    if not command or len(args) != 1 + count:
        print("Usage: scripts/release.py quiet | asked | fetch <folder> <apps> | write <folder> <notes> | put <folder> | take-signed <folder> | publish", file=sys.stderr)
        return 2
    try:
        command(*map(Path, args[1:]))
    except Refused as why:
        print(f"::error::Release refused: {why}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
