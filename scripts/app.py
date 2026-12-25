"""app.json, read once for every script: what the app is, and the names of its release's files."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# name, id, macos: the app's name, bundle id and oldest macOS, as every installed copy has them.
# sdk: the macOS whose SDK it is built with. libraries: RED's, in Contents/Frameworks.
# team: Apple's id of the team that signs it. key, endpoints: what installed apps
# trust and where they look (Tauri's updater.pubkey and updater.endpoints).
APP = json.loads((ROOT / "app.json").read_text(encoding="utf-8"))
# Installed apps ask for https://github.com/<owner>/<repo>/releases/latest/download/latest.json.
HOME = APP["endpoints"][0].split("/releases/")[0]
# The updater's word for a Mac, and ours in the files' names.
PLATFORMS = {"darwin-aarch64": "aarch64", "darwin-x86_64": "x64"}
# (GitHub makes a dot of a space in a file's name.)
NAME = APP["name"].replace(" ", ".")


def update(arch):
    """The file an installed app takes; its signature lies beside it with .sig."""
    return f"{NAME}_{arch}.app.tar.gz"


def image(version, arch):
    """The disk image for a first install."""
    return f"{NAME}_{version}_{arch}.dmg"


def address(version, arch):
    """Where an installed app takes the update from."""
    return f"{HOME}/releases/download/v{version}/{update(arch)}"
