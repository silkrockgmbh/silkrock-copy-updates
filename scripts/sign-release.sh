#!/usr/bin/env bash
# Signs and notarizes the apps of a release, for both Macs at the same time:
# the release workflow's sign job (.github/workflows/release.yml), the only job
# with the Apple certificate and the updater key.
#
# The app is built elsewhere, without any key: a build runs the code of hundreds
# of packages. Here both apps are data: checked, unpacked in a folder of this
# script's own, and nothing in them runs. The tools are Apple's (codesign,
# notarytool, stapler, ditto, hdiutil, SetFile, plutil, expect) and this repository's
# Python; never a package manager, a compiler or a download.
#
#   scripts/sign-release.sh <folder of the built apps> <version> <folder for the release files>
#
# <folder of the built apps> holds app-aarch64.tar and app-x64.tar and nothing
# else, each an archive of "<product>.app" (signed ad hoc by the bundler);
# <version> is the release's, without its v (2.3.0).
#
# For each Mac, as Tauri 1's bundler does it
# (tauri-bundler 1.7, macos/app.rs, sign.rs, dmg.rs, updater_bundle.rs):
#   1. codesign inside out, with the entitlements of entitlements.plist: the
#      libraries in Contents/Frameworks, the program in Contents/MacOS
#      (hardened runtime), then the app (hardened runtime), each with a secure
#      timestamp; notarization of the app, its ticket stapled to it;
#   2. the update: <product>.app.tar.gz, the stapled app without extended
#      attributes, and its signature, which names the version and the processor
#      (scripts/minisign.py);
#   3. the disk image, as the bundler's bundle_dmg.sh makes it in CI (no Finder
#      layout there): the app, a link to /Applications and the volume icon,
#      HFS+, compressed (UDZO); signed, notarized and stapled.
# The files get the names every release had:
#   <product with dots>_<version>_<aarch64|x64>.dmg
#   <product with dots>_<aarch64|x64>.app.tar.gz and .sig
#
# Needs: APPLE_CERTIFICATE, APPLE_CERTIFICATE_PASSWORD, APPLE_SIGNING_IDENTITY,
# APPLE_ID, APPLE_PASSWORD, APPLE_TEAM_ID and TAURI_PRIVATE_KEY (the updater
# key as `tauri signer generate` writes it). Works in a folder of its own under
# RUNNER_TEMP (else TMPDIR), removed at the end with the keychain. It is made for
# a computer of one job alone: it changes the user's list of keychains. Everybody
# can read its output, so it never prints whose certificate it signs with. No
# password is in a command line, which every program on the computer can read.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCHS=(aarch64 x64)
# As a rule Apple answers within half a minute; on a bad day it takes long. Each app has two answers to wait for.
APPLE_MINUTES=30

fail() {
  echo "Error: $*" >&2
  exit 1
}

if [ "$#" != 3 ]; then
  echo "Usage: scripts/sign-release.sh <folder of the built apps> <version> <folder for the release files>" >&2
  exit 2
fi
BUILT="$1"
VERSION="$2"
OUT="$3"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "the version is MAJOR.MINOR.PATCH, not '$VERSION'."
[ -d "$BUILT" ] || fail "no built apps at $BUILT."
for name in APPLE_CERTIFICATE APPLE_CERTIFICATE_PASSWORD APPLE_SIGNING_IDENTITY APPLE_ID APPLE_PASSWORD APPLE_TEAM_ID TAURI_PRIVATE_KEY; do
  [ -n "${!name:-}" ] || fail "$name is not set."
done

PRODUCT="$(plutil -extract name raw -o - "$ROOT/app.json")"
ENTITLEMENTS="$ROOT/entitlements.plist"
VOLUME_ICON="$ROOT/icon.icns"
ASSET="${PRODUCT// /.}"
[ -f "$ENTITLEMENTS" ] || fail "no entitlements at $ENTITLEMENTS."
[ -f "$VOLUME_ICON" ] || fail "no volume icon at $VOLUME_ICON."

WORK="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/sign-release.XXXXXX")"
KEYCHAIN_PATH=""
CERT_PATH=""
cleanup() {
  local status=$? arch
  trap - EXIT
  set +e
  # shellcheck disable=SC2046 # one word per process
  kill $(jobs -p) 2> /dev/null
  for arch in "${ARCHS[@]}"; do
    [ ! -e "$WORK/$arch/mounted" ] || hdiutil detach -force "$WORK/$arch/volume" > /dev/null 2>&1
  done
  [ -z "$KEYCHAIN_PATH" ] || security delete-keychain "$KEYCHAIN_PATH" > /dev/null 2>&1
  rm -rf "$WORK" ${CERT_PATH:+"$CERT_PATH"}
  exit "$status"
}
trap cleanup EXIT

# One command of `security`, which it reads from its stdin: so no password in it is in a command line.
security_by_stdin() {
  local word line=""
  for word in "$@"; do
    word="${word//\\/\\\\}"
    line="$line\"${word//\"/\\\"}\" "
  done
  printf '%s\n' "$line" | security -i
}

# The Developer ID .p12, into a keychain of this job's own.
import_certificate() {
  local keychain search_list=()
  KEYCHAIN_PASSWORD="${KEYCHAIN_PASSWORD:-$(openssl rand -base64 32)}"
  CERT_PATH="${RUNNER_TEMP:-/tmp}/ci-certificate.p12"
  KEYCHAIN_PATH="${RUNNER_TEMP:-/tmp}/silkrock-ci-build.keychain-db"
  echo "$APPLE_CERTIFICATE" | base64 --decode > "$CERT_PATH"
  security_by_stdin create-keychain -p "$KEYCHAIN_PASSWORD" "$KEYCHAIN_PATH"
  security default-keychain -s "$KEYCHAIN_PATH"
  security_by_stdin unlock-keychain -p "$KEYCHAIN_PASSWORD" "$KEYCHAIN_PATH"
  # Unused for an hour it locks itself: longer than one wait for Apple.
  security set-keychain-settings -t 3600 -u "$KEYCHAIN_PATH"
  security_by_stdin import "$CERT_PATH" -k "$KEYCHAIN_PATH" -P "$APPLE_CERTIFICATE_PASSWORD" \
    -T /usr/bin/codesign -T /usr/bin/pkgbuild -T /usr/bin/productbuild
  # (Its answer describes the key, and so may name its owner.)
  security_by_stdin set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KEYCHAIN_PASSWORD" "$KEYCHAIN_PATH" > /dev/null
  # On the user's search list too, as tauri-bundler's own import does: codesign
  # builds the certificate's chain from the search list.
  while IFS= read -r keychain; do
    keychain="$(printf '%s' "$keychain" | sed -e 's/^[[:space:]]*"//' -e 's/"[[:space:]]*$//')"
    [ -z "$keychain" ] || search_list+=("$keychain")
  done < <(security list-keychains -d user)
  security list-keychains -d user -s "$KEYCHAIN_PATH" ${search_list[@]+"${search_list[@]}"}
  # Only how many there are, the last line.
  security find-identity -v -p codesigning "$KEYCHAIN_PATH" | tail -n 1
}

# The Apple ID and its password for notarytool, into the same keychain. Without the
# password in its command line it asks for it on a terminal alone, and expect is one.
# Apple is not asked yet: notarytool shows a wrong one as soon as it sends an app.
keep_notary_login() {
  local said
  # shellcheck disable=SC2016 # expect reads these names, not bash
  said="$(expect -c '
    log_user 0
    set timeout 60
    spawn -noecho xcrun notarytool store-credentials $env(NOTARY_PROFILE) --apple-id $env(APPLE_ID) --team-id $env(APPLE_TEAM_ID) --keychain $env(KEYCHAIN_PATH) --no-validate
    expect {
      -re {assword[^\n]*: *$} { send -- "$env(APPLE_PASSWORD)\r" }
      timeout { puts "it did not ask for the password"; exit 1 }
      eof { puts $expect_out(buffer); exit 1 }
    }
    expect { eof {} timeout { puts "it did not end"; exit 1 } }
    set code [lindex [wait] 3]
    if {$code} { puts $expect_out(buffer) }
    exit $code
  ')" && return 0
  said="${said//$APPLE_ID/<the Apple ID>}"
  fail "notarytool did not keep the login: ${said//$APPLE_PASSWORD/<the password>}"
}

sign() {
  codesign --force -s "$APPLE_SIGNING_IDENTITY" --keychain "$KEYCHAIN_PATH" --timestamp --entitlements "$ENTITLEMENTS" "$@"
}

# Apple's verdict on $1 (a zip or a disk image): Accepted, or a failure with its log or with how to go on.
notarize() {
  local out status id
  # (Past its limit notarytool ends without a verdict; whether that is a failure to it is not documented.)
  out="$(xcrun notarytool submit "$1" --keychain-profile "$NOTARY_PROFILE" --keychain "$KEYCHAIN_PATH" --wait --timeout "${APPLE_MINUTES}m" --output-format json)" || true
  status="$(printf '%s' "$out" | plutil -extract status raw -o - - 2> /dev/null)" || status=""
  case "$status" in
    Accepted) echo "notarized: $(basename "$1")" ;;
    Invalid | Rejected)
      id="$(printf '%s' "$out" | plutil -extract id raw -o - - 2> /dev/null)" || id=""
      [ -z "$id" ] || xcrun notarytool log "$id" --keychain-profile "$NOTARY_PROFILE" --keychain "$KEYCHAIN_PATH" >&2 || true
      fail "Apple did not notarize $(basename "$1") (status: $status): $out"
      ;;
    *) fail "no answer from Apple about $(basename "$1") within $APPLE_MINUTES minutes (notarytool: ${out:-nothing}). Later, hand the same files over again: that needs no new build." ;;
  esac
}

# The same command again, up to five times: hdiutil says now and then that something is busy.
again() {
  local n
  for n in 1 2 3 4 5; do
    "$@" && return 0
    sleep "$n"
  done
  return 1
}

# The update for the app $2 of the Mac $3, in the folder $1.
the_update() {
  local archive="$1/$PRODUCT.app.tar.gz"
  COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs --no-acls --no-fflags --format ustar -czf "$archive" -C "$(dirname "$2")" "$PRODUCT.app"
  python3 -B "$ROOT/scripts/minisign.py" sign "$VERSION" "$3" "$archive"
}

# The disk image $3 with the app $2, made in the folder $1.
the_image() {
  local dir="$1" app="$2" image="$3"
  mkdir "$dir/volume"
  again hdiutil create -ov -size "$(($(du -sm "$app" | cut -f1) + 20))m" -fs HFS+ -volname "$PRODUCT" "$dir/writable.dmg"
  : > "$dir/mounted"
  again hdiutil attach -noverify -noautoopen -nobrowse -mountpoint "$dir/volume" "$dir/writable.dmg"
  ditto "$app" "$dir/volume/$PRODUCT.app"
  ln -s /Applications "$dir/volume/Applications"
  cp "$VOLUME_ICON" "$dir/volume/.VolumeIcon.icns"
  SetFile -c icnC "$dir/volume/.VolumeIcon.icns"
  SetFile -a C "$dir/volume"
  rm -rf "$dir/volume/.fseventsd"
  again hdiutil detach "$dir/volume"
  rm "$dir/mounted"
  again hdiutil convert "$dir/writable.dmg" -ov -format UDZO -imagekey zlib-level=9 -o "$image"
  sign "$image"
  notarize "$image"
  xcrun stapler staple -v "$image"
  xcrun stapler validate "$image"
}

# Everything for one Mac ($1), in a folder of its own.
one_mac() {
  local arch="$1" dir="$WORK/$1" app lib image update
  mkdir -p "$dir/app"
  tar -xf "$BUILT/app-$arch.tar" -C "$dir/app"
  app="$dir/app/$PRODUCT.app"
  image="$dir/${PRODUCT}_${VERSION}_$arch.dmg"

  xattr -crs "$app"
  for lib in "$app/Contents/Frameworks/"*; do sign "$lib"; done
  sign --options runtime "$app/Contents/MacOS/"*
  sign --options runtime "$app"
  codesign --verify --deep --strict --verbose=2 "$app"
  ditto -c -k --keepParent --sequesterRsrc "$app" "$dir/app.zip"
  notarize "$dir/app.zip"
  xcrun stapler staple -v "$app"
  xcrun stapler validate "$app"

  # The update is packed while Apple looks at the disk image.
  the_update "$dir" "$app" "$arch" &
  update=$!
  the_image "$dir" "$app" "$image"
  wait "$update"

  mv "$image" "$WORK/files/${ASSET}_${VERSION}_$arch.dmg"
  mv "$dir/$PRODUCT.app.tar.gz" "$WORK/files/${ASSET}_$arch.app.tar.gz"
  mv "$dir/$PRODUCT.app.tar.gz.sig" "$WORK/files/${ASSET}_$arch.app.tar.gz.sig"
}

# Before the certificate is touched: these are the two apps of this version, and the updater key is the right one.
echo "==> The apps that were handed over"
python3 -B "$ROOT/scripts/check-update-files.py" --built "$BUILT" --version "$VERSION" || fail "these are not the release's apps: nothing was signed."
python3 -B "$ROOT/scripts/minisign.py" check-key || fail "nothing was signed."

echo "==> The Developer ID certificate, into a keychain of this job's own"
import_certificate
rm -f "$CERT_PATH"
export KEYCHAIN_PATH NOTARY_PROFILE=silkrock-copy-release
keep_notary_login
unset APPLE_CERTIFICATE APPLE_CERTIFICATE_PASSWORD KEYCHAIN_PASSWORD APPLE_ID APPLE_PASSWORD APPLE_TEAM_ID

mkdir "$WORK/files"
for arch in "${ARCHS[@]}"; do
  # (Not `one_mac && …`: bash would then go on after a command in it that fails.)
  (
    set +e
    (set -e; one_mac "$arch") > "$WORK/$arch.log" 2>&1
    echo "$?" > "$WORK/$arch.ended.new"
    mv "$WORK/$arch.ended.new" "$WORK/$arch.ended"
  ) &
done
# The first that fails ends the job: a release needs both.
left=("${ARCHS[@]}")
while [ "${#left[@]}" -gt 0 ]; do
  waiting=()
  for arch in "${left[@]}"; do
    if [ ! -f "$WORK/$arch.ended" ]; then
      waiting+=("$arch")
      continue
    fi
    echo "==> $arch"
    cat "$WORK/$arch.log"
    [ "$(cat "$WORK/$arch.ended")" = 0 ] || fail "the $arch app could not be signed and notarized (above)."
  done
  left=(${waiting[@]+"${waiting[@]}"})
  [ "${#left[@]}" = 0 ] || sleep 1
done

mkdir -p "$OUT"
mv "$WORK/files/"* "$OUT/"
echo "==> Signed and notarized:"
ls -l "$OUT"
