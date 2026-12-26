#!/usr/bin/env python3
"""Everything the release workflow (.github/workflows/release.yml) does beside signing.

In the order the workflow does it:

    scripts/release.py asked                    what the event asks for has the one form it may have
    scripts/release.py take <folder>            the five handed-over files, from the draft into <folder>
    scripts/release.py verify <folder> <apps>   the build signed exactly these files; the two apps go to <apps>
    scripts/release.py write <folder> <notes>   latest.json beside the six signed files, and the sums of all seven
    scripts/release.py put <folder>             the seven, from <folder> into the draft
    scripts/release.py take-signed <folder>     the seven, from the draft into <folder>
    scripts/release.py publish                  the draft goes live, if it holds the seven and nothing else

The app is built elsewhere and handed over as a draft release here: app-aarch64.tar,
app-x64.tar, notes.md, release.txt (the version and the three sums) and
release.txt.sig, the build's signature under it. Whoever can write to this
repository's releases can put anything into a draft, and can ask for a release.
So nothing of it is believed but what the build signed (release-signer.pub, on
main): these files, for this version, for a release or for a dry run. The version
must be newer than any that was published, as an old signed list stays signed.
What was signed here goes on by its sums, from job to job through GitHub, never
through the draft: the draft only carries the files.

It reads TAG (the version with its v), DRY_RUN and REQUEST from the event, DRAFT
(the draft's number) and SUMS (as shasum writes them) from the job before, and
GH_TOKEN, the job's own token. What it finds goes to GITHUB_OUTPUT.

Everybody can read what this prints.
"""

import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from app import APP, HOME, PLATFORMS, ROOT, address, image, update

API = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{'/'.join(HOME.split('/')[-2:])}"
MB = 1 << 20
VERSION = re.compile(r"v(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
# What release.txt names, in this order, and the most each may weigh.
LISTED = {"app-aarch64.tar": 250 * MB, "app-x64.tar": 250 * MB, "notes.md": 100_000}
HANDED_OVER = {**LISTED, "release.txt": 1000, "release.txt.sig": 4000}
LIST = re.compile(
    rf"{re.escape(APP['name'])} (?P<tag>v[0-9.]+)(?P<dry> dry run)?\n{''.join(f'([0-9a-f]{{64}})  {re.escape(name)}{chr(10)}' for name in LISTED)}".encode()
)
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


def patiently(what, attempt):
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
        print(f"GitHub did not {what}: {why}.", flush=True)
        if wait is not None:
            time.sleep(wait)
    raise Refused(f"GitHub does not {what} ({why}). Later, start again.")


def github(method, path, body=None, want="id"):
    """GitHub's answer, with `want` in it (or a list)."""

    def attempt():
        try:
            with once(method, f"{API}/{path}", None if body is None else json.dumps(body).encode()) as answer:
                said = answer.read()
        except urllib.error.HTTPError as e:
            if method == "DELETE" and e.code == 404:
                return None  # An earlier try did it, and its answer got lost.
            raise
        if method == "DELETE":
            return None
        said = json.loads(said)
        if not (isinstance(said, list) if want is list else isinstance(said, dict) and want in said):
            raise ValueError
        return said

    return patiently(f"answer {method} {path}", attempt)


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


def download(asset, path, most):
    """One file of a draft."""

    def attempt():
        size = 0
        with once("GET", f"{API}/releases/assets/{int(asset['id'])}", headers={"Accept": "application/octet-stream"}) as answer, open(path, "wb") as file:
            while block := answer.read(MB):
                size += len(block)
                if size > most:
                    raise Refused(f"{path.name} is bigger than it can be.")
                file.write(block)
        if size != asset["size"]:
            raise ValueError

    patiently(f"give {path.name}", attempt)


def upload(draft, path):
    """One file into the draft, in the place of one with its name."""
    where = github("GET", f"releases/{draft}", want="upload_url")["upload_url"].split("{")[0]

    def attempt():
        # (Also what a broken upload left.)
        for asset in assets(draft):
            if asset["name"] == path.name:
                github("DELETE", f"releases/assets/{asset['id']}")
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


def newer(tag, own=None):
    """`tag` is newer than every version ever published; the version installed apps have, and what to go back to.

    An old signed list must not be used again, also when somebody made an older
    release the latest one. `own` is this run's release, which may have gone live
    before the run broke off: the run finishes it.
    """
    live = github("GET", "releases/latest", want="tag_name")["tag_name"]
    published = {r["tag_name"]: r["id"] for r in releases() if not r["draft"] and VERSION.fullmatch(r["tag_name"] or "")}
    if live not in published:
        raise Refused("GitHub does not say which version installed apps have. Later, start again.")
    others = {t: i for t, i in published.items() if i != own}
    newest = max(others, key=numbers, default=None)
    if newest is None or numbers(tag) <= numbers(newest):
        raise Refused(f"{tag} is not newer than {newest}, which was published already. Raise the version.")
    before = live if live in others else newest
    print(f"Installed apps have {live}.")
    return before, others[before]


def on_main(tag):
    """The version's tag, if it is there already, names a commit of main: its source is what the release's page offers."""
    ref = next((r["object"] for r in github("GET", f"git/matching-refs/tags/{tag}", want=list) if r["ref"] == f"refs/tags/{tag}"), None)
    if ref and (ref["type"] != "commit" or github("GET", f"compare/main...{ref['sha']}", want="status")["status"] not in ("identical", "behind")):
        raise Refused(f"the tag {tag} is there already, on something that is not on main. Remove it, then start again.")


# ---- What the workflow calls


def asked():
    tag, dry_run, request = (os.environ[name] for name in ("TAG", "DRY_RUN", "REQUEST"))
    if not VERSION.fullmatch(tag):
        raise Refused(f"{ascii(tag[:40])} is no version. Write it like v2.3.0.")
    if dry_run not in ("true", "false"):
        raise Refused(f"dry_run is true or false, not {ascii(dry_run[:40])}.")
    if not re.fullmatch("[0-9a-f]{32}", request):
        raise Refused("the request is no number of 32 small hex digits.")
    print(f"{'Dry run of' if dry_run == 'true' else 'Release'} {tag}.")
    output(tag=tag, dry_run=dry_run)


def take(folder):
    tag = os.environ["TAG"]
    before, _ = newer(tag)
    drafts = [r["id"] for r in releases() if r["draft"] and (r["tag_name"] == tag or r["name"] == f"{APP['name']} {tag}")]
    if len(drafts) != 1:
        raise Refused(f"there are {len(drafts)} drafts of {tag}, not one." + (" Delete all of them, then hand the files over again." if drafts else ""))
    there = {asset["name"]: asset for asset in assets(drafts[0])}
    folder.mkdir()
    for name, most in HANDED_OVER.items():
        if name not in there:
            raise Refused(f"the draft holds no {name}.")
        download(there[name], folder / name, most)
        print(f"Took {name}.", flush=True)
    output(draft=drafts[0], before=before)


def verify(folder, apps):
    tag, dry_run = os.environ["TAG"], os.environ["DRY_RUN"] == "true"
    signer = ROOT / "release-signer.pub"
    if not SIGNER_LINE.fullmatch(signer.read_text(encoding="utf-8")):
        raise Refused("release-signer.pub does not hold the one line with the key of the build's signer. Without it nothing can be signed or published.")
    listed = (folder / "release.txt").read_bytes()
    # The signature first: until then nothing in the files is looked at.
    proof = subprocess.run(
        ["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(signer), "-I", SIGNER, "-n", PURPOSE, "-s", str(folder / "release.txt.sig")],
        input=listed, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if proof.returncode != 0:
        raise Refused("the build did not sign this release.txt.")
    said = LIST.fullmatch(listed)
    if not said:
        raise Refused("release.txt does not have its one form.")
    if said["tag"].decode() != tag:
        raise Refused(f"the build signed these files for {said['tag'].decode()}, not for {tag}.")
    if bool(said["dry"]) != dry_run:
        raise Refused(f"the build signed these files for a {'dry run' if said['dry'] else 'release'}, but a {'dry run' if dry_run else 'release'} was asked for.")
    for name, digest in zip(LISTED, said.groups()[2:]):
        if sha256(folder / name) != digest.decode():
            raise Refused(f"{name} is not the file the build signed.")
    try:
        if not (folder / "notes.md").read_bytes().decode().strip():
            raise ValueError
    except ValueError:
        raise Refused("notes.md holds no text for the people who get the update.") from None
    apps.mkdir()
    for name in LISTED:
        if name.endswith(".tar"):
            (folder / name).rename(apps / name)
    print(f"The build signed exactly these files, for a {'dry run' if dry_run else 'release'} of {tag}.")
    output(publish="false" if dry_run else "true")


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
    draft, sums = os.environ["DRAFT"], sums_of(os.environ["TAG"])
    for name in sums:
        upload(draft, folder / name)
        print(f"Put {name} into the draft.", flush=True)
    there = holds(draft)
    if {name: there.get(name) for name in sums} != sums:
        raise Refused("the draft does not hold the files that were signed.")


def take_signed(folder):
    sums = sums_of(os.environ["TAG"])
    there = {asset["name"]: asset for asset in assets(os.environ["DRAFT"])}
    folder.mkdir()
    for name, digest in sums.items():
        if name not in there:
            raise Refused(f"the draft holds no {name}.")
        download(there[name], folder / name, 250 * MB)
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
    newer(tag, draft)
    on_main(tag)
    there = {asset["name"]: asset for asset in assets(draft)}
    odd = len(set(there) - set(sums) - set(HANDED_OVER))
    if odd or not set(sums) <= set(there):
        raise Refused(f"the draft does not hold the seven signed files, or holds others ({odd}) that nobody handed over.")
    for name in sums:
        if name.endswith((".dmg", ".tar.gz")) and not 10_000_000 <= there[name]["size"] <= 200_000_000:
            raise Refused(f"{name} has {there[name]['size']} bytes, which is no app.")
    with tempfile.TemporaryDirectory() as temp:
        latest = Path(temp) / "latest.json"
        download(there["latest.json"], latest, MB)
        if sha256(latest) != sums["latest.json"]:
            raise Refused("latest.json is not the file that was signed.")
        notes = json.loads(latest.read_bytes())["notes"]
    # The handed-over files have done their work.
    for name in set(there) & set(HANDED_OVER):
        github("DELETE", f"releases/assets/{there[name]['id']}")

    # The last moment to see that another version went live meanwhile, or that somebody changed the draft.
    before, back = newer(tag, draft)
    if holds(draft) != sums:
        raise Refused("the draft does not hold exactly the seven files that were signed and checked.")
    try:
        github("PATCH", f"releases/{draft}", {
            "tag_name": tag, "target_commitish": "main", "name": f"{APP['name']} {tag}", "body": notes,
            "draft": False, "prerelease": False, "make_latest": "true",
        })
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
            # So it is where the repository's releases are immutable, which keeps a published file from being changed.
            raise Refused(f"{why} The latest release is {before} again, but {tag} stays published. Delete it by hand, and raise the version.") from None
        raise Refused(f"{why} The latest release is {before} again, and {tag} a draft.") from None
    print(f"Installed apps find {tag}.")


COMMANDS = {"asked": (asked, 0), "take": (take, 1), "verify": (verify, 2), "write": (write, 2), "put": (put, 1), "take-signed": (take_signed, 1), "publish": (publish, 0)}


def main(args):
    command, count = COMMANDS.get(args[0] if args else "", (None, 0))
    if not command or len(args) != 1 + count:
        print("Usage: scripts/release.py asked | take <folder> | verify <folder> <apps> | write <folder> <notes> | put <folder> | take-signed <folder> | publish", file=sys.stderr)
        return 2
    try:
        command(*map(Path, args[1:]))
    except Refused as why:
        print(f"::error::Release refused: {why}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
