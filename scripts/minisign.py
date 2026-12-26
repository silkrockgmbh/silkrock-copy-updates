#!/usr/bin/env python3
"""The updater's signatures (minisign), made and checked as Tauri 1 does it.

    TAURI_PRIVATE_KEY=... scripts/minisign.py check-key                             the key fits the app's public key
    TAURI_PRIVATE_KEY=... scripts/minisign.py sign <version> <aarch64|x64> <file>   writes <file>.sig

The release's sign job (scripts/sign-release.sh) signs the update with it and
scripts/check-update-files.py reads the signature with it. In plain Python,
so that no program from outside ever runs next to the updater key; it is made
for one signature in a job of its own, not for a computer others can time.

The signature's comment is signed as well, and names the file's version and
processor. Installed apps see to it that the comment is unchanged, and take it
whatever it says (Tauri 1.8.3 with minisign-verify 0.2.4).

TAURI_PRIVATE_KEY is the key as `tauri signer generate` writes it: base64, with
an empty password. The public key is the one installed apps have: key in app.json.
"""

import base64
import hashlib
import os
import re
import sys
import time
from pathlib import Path

from app import APP, PLATFORMS

# ---- Ed25519 (RFC 8032): macOS brings no tool for it.
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
I = pow(2, (P - 1) // 4, P)


def _add(a, b):
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    e, f = (y1 - x1) * (y2 - x2) % P, (y1 + x1) * (y2 + x2) % P
    g, h = 2 * t1 * t2 * D % P, 2 * z1 * z2 % P
    e, f, g, h = f - e, h - g, h + g, f + e
    return e * f % P, g * h % P, f * g % P, e * h % P


def _times(n, point):
    result = (0, 1, 1, 0)
    while n:
        if n & 1:
            result = _add(result, point)
        point = _add(point, point)
        n >>= 1
    return result


def _point(raw):
    y = int.from_bytes(raw, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * I % P
    if (x * x - x2) % P or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = P - x
    return x, y, 1, x * y % P


def _raw(point):
    x, y, z, _ = point
    z = pow(z, P - 2, P)
    return (y * z % P | (x * z % P & 1) << 255).to_bytes(32, "little")


BASE = _point((4 * pow(5, P - 2, P) % P).to_bytes(32, "little"))


def _number(*parts):
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little") % L


def ed25519(public, message, signature):
    """`signature` is `public`'s of `message`."""
    a, r = _point(public), _point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if not a or not r or s >= L:
        return False
    left, right = _times(s, BASE), _add(r, _times(_number(signature[:32], public, message), a))
    return (left[0] * right[2] - right[0] * left[2]) % P == 0 and (left[1] * right[2] - right[1] * left[2]) % P == 0


def ed25519_sign(seed, message):
    """The public key of `seed`, and its signature of `message`."""
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little") & (1 << 254) - 8 | 1 << 254
    public = _raw(_times(a, BASE))
    r = _number(h[32:], message)
    first = _raw(_times(r, BASE))
    return public, first + ((r + _number(first, public, message) * a) % L).to_bytes(32, "little")


# ---- minisign, in the base64 Tauri wraps around its files


def digest(path):
    """What minisign signs of a file: its BLAKE2b-512."""
    h = hashlib.blake2b()
    with open(path, "rb") as file:
        while block := file.read(1 << 22):
            h.update(block)
    return h.digest()


def public_key(text):
    """(key number, key) of a public key as app.json holds it."""
    raw = base64.b64decode(base64.b64decode(text).decode().splitlines()[1])
    return raw[2:10], raw[10:]


def verify(pubkey, signature, file_digest=None):
    """The signature (the text of a .sig file) is `pubkey`'s; with `file_digest` also that file's."""
    number, key = public_key(pubkey)
    lines = base64.b64decode(signature).decode().splitlines()
    sig, whole = base64.b64decode(lines[1]), base64.b64decode(lines[3])
    if sig[:2] != b"ED" or sig[2:10] != number:
        return False
    trusted = lines[2].split("trusted comment: ", 1)[1].encode()
    return ed25519(key, sig[10:] + trusted, whole) and (file_digest is None or ed25519(key, file_digest, sig[10:]))


def says(signature):
    """What the signed comment of a .sig file says, by name (version, arch, ...). It counts once `verify` accepts the signature."""
    trusted = base64.b64decode(signature).decode().splitlines()[2].split("trusted comment: ", 1)[1]
    return {name: value for name, _, value in (part.partition(":") for part in trusted.split("\t"))}


def _scrypt_cost(ops, memory):
    """libsodium's choice of scrypt's N and p (r is 8) for the limits a key file names."""
    ops = max(ops, 32768)
    most = ops // 32 if ops < memory // 32 else memory // 1024
    n = 1
    while n < 63 and 1 << n <= most // 2:
        n += 1
    return 1 << n, 1 if ops < memory // 32 else min(ops // 4 >> n, 0x3FFFFFFF) // 8


def secret_key(text, password=b""):
    """(key number, seed) of TAURI_PRIVATE_KEY. A stray '%' of the terminal it was copied from, and line ends, do no harm."""
    try:
        raw = base64.b64decode(base64.b64decode("".join(text.replace("%", "").split())).decode().splitlines()[1])
    except (ValueError, IndexError):
        raise ValueError("the updater key (TAURI_PRIVATE_KEY) is no key of `tauri signer generate`") from None
    if len(raw) != 158 or raw[:6] != b"EdScB2":
        raise ValueError("the updater key (TAURI_PRIVATE_KEY) has a format this script does not know")
    if not hasattr(hashlib, "scrypt"):
        raise ValueError(f"the Python at {sys.executable} cannot open the updater key: it has no scrypt (macOS's own has none, Homebrew's has)")
    n, p = _scrypt_cost(int.from_bytes(raw[38:46], "little"), int.from_bytes(raw[46:54], "little"))
    stream = hashlib.scrypt(password, salt=raw[6:38], n=n, r=8, p=p, maxmem=min(1024 * (n + p + 2) + (1 << 20), 2**31 - 1), dklen=104)
    clear = bytes(a ^ b for a, b in zip(raw[54:], stream))
    if hashlib.blake2b(raw[:2] + clear[:72], digest_size=32).digest() != clear[72:]:
        raise ValueError("the updater key (TAURI_PRIVATE_KEY) does not open with an empty password")
    return clear[:8], clear[8:40]


def sign(key, path, version, arch):
    """The text of <path>.sig, as Tauri's CLI writes it, with the version and the processor in its signed comment."""
    number, seed = key
    sig = ed25519_sign(seed, digest(path))[1]
    trusted = f"timestamp:{int(time.time())}\tfile:{Path(path).name}\tversion:{version}\tarch:{arch}"
    whole = ed25519_sign(seed, sig + trusted.encode())[1]
    b64 = lambda raw: base64.b64encode(raw).decode()
    return b64(f"untrusted comment: signature from tauri secret key\n{b64(b'ED' + number + sig)}\ntrusted comment: {trusted}\n{b64(whole)}\n".encode())


def main(args):
    signs = len(args) == 4 and args[0] == "sign" and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args[1]) and args[2] in PLATFORMS.values()
    if args != ["check-key"] and not signs:
        print("Usage: scripts/minisign.py check-key | sign <version> <aarch64|x64> <file>", file=sys.stderr)
        return 2
    pubkey = APP["key"]
    try:
        key = secret_key(os.environ.get("TAURI_PRIVATE_KEY", ""))
    except ValueError as e:
        print(f"Error: {e}.", file=sys.stderr)
        return 1
    if (key[0], ed25519_sign(key[1], b"")[0]) != public_key(pubkey):
        print("Error: the updater key (TAURI_PRIVATE_KEY) is not the one installed apps trust (key in app.json).", file=sys.stderr)
        return 1
    if signs:
        _, version, arch, path = args
        signature = sign(key, path, version, arch)
        if not verify(pubkey, signature, digest(path)):
            print(f"Error: the signature of {path} does not verify.", file=sys.stderr)
            return 1
        Path(f"{path}.sig").write_text(signature)
        print(f"signed for the updater: {Path(path).name}, {version} for {arch}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
