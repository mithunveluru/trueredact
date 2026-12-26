#!/usr/bin/env bash
# Install TrueRedact for the current user on Linux or macOS: the `trueredact`
# command, and on Linux an entry in the applications menu.
# Nothing needs root, and only files this script created are ever replaced or removed.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/.local/share/trueredact"
PREVIOUS="$PREFIX.previous" # the working installation, while an upgrade is running
MARKER=.created-by-install-sh
BINDIR="$HOME/.local/bin"
BIN="$BINDIR/trueredact"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
DESKTOP="$APPS/trueredact.desktop"
ICON="$ICONS/trueredact.svg"
VERSION="$(sed -n 's/^version = "\(.*\)"$/\1/p' "$REPO/pyproject.toml")"
# The released version and the SHA-256 of its package, which has the window built in.
# Without a hash for the version of this folder nothing is downloaded.
RELEASE=""
# To use a package that is already on this computer, set TRUEREDACT_WHEEL to its path
# and TRUEREDACT_WHEEL_SHA256 to its hash.
WHEEL="${TRUEREDACT_WHEEL:-https://github.com/mithunveluru/trueredact/releases/download/v$VERSION/trueredact-$VERSION-py3-none-any.whl}"

fail() {
  printf 'error: %s\n' "$@" >&2
  exit 1
}

exists() { [ -e "$1" ] || [ -L "$1" ]; }

# The second test recognises installs made before the marker existed
prefix_is_ours() {
  [ -f "$PREFIX/$MARKER" ] || { [ -f "$PREFIX/pyvenv.cfg" ] && [ -f "$PREFIX/bin/trueredact" ]; }
}
bin_is_ours() { [ -L "$BIN" ] && [ "$(readlink "$BIN")" = "$PREFIX/bin/trueredact" ]; }
desktop_is_ours() { [ -f "$DESKTOP" ] && grep -q '^Exec=.*/trueredact"\{0,1\} ui$' "$DESKTOP"; }

refresh_menu() {
  if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$APPS" 2>/dev/null || true
  fi
}

uninstall() {
  local removed="" path
  if desktop_is_ours; then
    rm -f "$DESKTOP" "$ICON"
    refresh_menu
    removed=yes
  fi
  if bin_is_ours; then rm -f "$BIN"; removed=yes; fi
  if prefix_is_ours; then rm -rf "$PREFIX"; removed=yes; fi
  if [ -f "$PREVIOUS/$MARKER" ]; then rm -rf "$PREVIOUS"; removed=yes; fi

  if [ -n "$removed" ]; then echo "TrueRedact was removed."; else echo "Nothing to remove."; fi
  for path in "$BIN" "$PREFIX" "$DESKTOP"; do
    if exists "$path"; then echo "Left alone, not created by this installer: $path"; fi
  done
  if exists "$BIN" && command -v pipx >/dev/null; then
    echo "If you installed it with pipx, run: pipx uninstall trueredact"
  fi
}

# Python runs with -I everywhere. Without it, files such as pip.py in the folder this
# was started from would run, and that can be a folder full of downloads.
private_pip() {
  PIP_DISABLE_PIP_VERSION_CHECK=1 "$PREFIX/bin/python" -I -m pip "$@"
}

# The one library this needs, with a hash for every system it is published for
install_library() {
  cat > "$WORK/library.txt" <<'EOF'
pymupdf==1.28.2 \
  --hash=sha256:5fc315b425ff1f7afdd1ea2f348205cb19b806767daae7ce4d64115799c2bae1 \
  --hash=sha256:7113846b35dbf0a033f088e4f4fb543dabeb4b0b12c112966a1ca1ee2d5eacae \
  --hash=sha256:3050a233dde1211efe89ada74e2add6238436434159f46097a1423aad2842545 \
  --hash=sha256:397d6715c1f0df7548a92d0afd8ce370fc48fa47aeefac16be2bc04a16a8227f \
  --hash=sha256:f89fb2d86d07d643a269f17a093105057e20c79c1d06c103b53600067b6d2b01 \
  --hash=sha256:530ef543a3885b3b81cb72a854e7c5a625a9233201221132bb6c31698c6a2bdb \
  --hash=sha256:ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe \
  --hash=sha256:ffe91a24edc75c80da2a4b62f50fc0f54632d34fc8fe4cbc48e5c7ff07cf8fb4 \
  --hash=sha256:fd481ed48bef56305c41fb7e05a055c03345c899c7b101dad086258b438f8168 \
  --hash=sha256:5e0be7908a715aa20333caddd73f1d6f01e4cd0c26e869fa2dd0b7f344da2249
EOF
  private_pip install --quiet --require-hashes -r "$WORK/library.txt"
}

# --no-deps, so that nothing comes in that was not checked above
pip_install() { private_pip install --quiet --no-deps "$1"; }

# Without --no-build-isolation pip fetches the newest setuptools, unchecked. One gap is
# left: where PyMuPDF has no wheel, pip builds it and fetches what that build asks for.
pip_install_source() {
  cat > "$WORK/build.txt" <<'EOF'
setuptools==84.2.1 \
  --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2
EOF
  private_pip install --quiet --require-hashes -r "$WORK/build.txt"
  private_pip install --quiet --no-deps --no-build-isolation "$1"
}

# Puts the checked package into $WORK/wheel. Fails when there is none for this version,
# and ends the installation when it is not the expected file.
get_wheel() {
  local expected="" version="" actual
  if [ -n "${TRUEREDACT_WHEEL:-}" ]; then
    expected="$TRUEREDACT_WHEEL_SHA256"
  else
    read -r version expected <<< "$RELEASE" || true
    if [ "$version" != "$VERSION" ] || [ -z "$expected" ]; then return 1; fi
  fi
  mkdir "$WORK/wheel"
  if [ -f "$WHEEL" ]; then
    cp "$WHEEL" "$WORK/wheel/"
  else
    private_pip download --quiet --no-deps -d "$WORK/wheel" "$WHEEL" >/dev/null 2>&1 || return 1
  fi
  actual="$("$PREFIX/bin/python" -I -c \
    'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' \
    "$WORK"/wheel/*)"
  if [ "$actual" != "$expected" ]; then
    fail "$WHEEL is not the file that was released." \
      "Expected SHA-256 $expected" "but got          $actual" "Nothing of it was installed."
  fi
}

has_node() {
  command -v npm >/dev/null && node -e '
    const [major, minor] = process.versions.node.split(".").map(Number)
    process.exit(major > 22 || (major === 22 && minor >= 12) ? 0 : 1)' 2>/dev/null
}

# Builds the window in a copy, so nothing is left behind in this folder
build_window() {
  local name
  mkdir -p "$WORK/web"
  cp -R "$REPO/pyproject.toml" "$REPO/README.md" "$REPO/LICENSE" \
    "$REPO/THIRD_PARTY_NOTICES" "$REPO/src" "$WORK/"
  for name in "$REPO"/web/* "$REPO"/web/.npmrc; do
    case "${name##*/}" in node_modules | dist | test-results) continue ;; esac
    cp -R "$name" "$WORK/web/"
  done
  rm -rf "$WORK/web/public/engine"
  (cd "$WORK/web" && npm ci --no-audit --no-fund --loglevel=error &&
    node scripts/build-local.mjs) >"$WORK/log" 2>&1 || { tail -n 15 "$WORK/log" >&2; return 1; }
}

has_window() {
  "$PREFIX/bin/python" -I -c \
    'import sys; from trueredact.web import find_app; sys.exit(find_app() is None)'
}

# The window needs built files that are not in git. They come from the first of: this
# folder, the release of this version, a build with Node. Without any of them the
# commands are installed alone, and the end of this script says so.
install_package() {
  if [ -f "$REPO/src/trueredact/app/index.html" ]; then
    pip_install_source "$REPO"
  elif get_wheel; then
    pip_install "$WORK"/wheel/*
    echo "Installed the released version $VERSION"
  elif has_node && echo "Building the window with Node, this can take a minute" && build_window; then
    pip_install_source "$WORK"
  else
    pip_install_source "$REPO"
  fi
}

# Prints a Python that is new enough and able to create environments
find_python() {
  local candidate too_bare=""
  # Versioned names first: on macOS plain python3 is often Apple's older one
  for candidate in python3.13 python3.12 python3.11 python3.14 python3 python; do
    command -v "$candidate" >/dev/null || continue
    "$candidate" -I -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || continue
    if "$candidate" -I -c 'import ensurepip, venv' 2>/dev/null; then
      command -v "$candidate"
      return
    fi
    too_bare="$candidate"
  done
  if [ -n "$too_bare" ]; then
    fail "$too_bare cannot create a private environment." \
      "On Debian or Ubuntu run this, then try again: sudo apt install python3-venv"
  fi
  fail "TrueRedact needs Python 3.11 or newer, and none was found." \
    "Get it from https://www.python.org/downloads/ and run this again."
}

case "${1:-}" in
  "") ;;
  --uninstall) uninstall; exit 0 ;;
  *) echo "usage: ./install.sh [--uninstall]" >&2; exit 2 ;;
esac

if [ -n "${TRUEREDACT_WHEEL:-}" ] && [ -z "${TRUEREDACT_WHEEL_SHA256:-}" ]; then
  fail "TRUEREDACT_WHEEL also needs TRUEREDACT_WHEEL_SHA256, the hash of that file."
fi
PYTHON="$(find_python)"

# Checked before anything changes
if exists "$PREFIX" && ! prefix_is_ours; then
  fail "$PREFIX exists and was not created by this installer. Move it away first."
fi
if exists "$PREVIOUS" && ! [ -f "$PREVIOUS/$MARKER" ]; then
  fail "$PREVIOUS exists and was not created by this installer. Move it away first."
fi
if exists "$BIN" && ! bin_is_ours; then
  fail "$BIN exists and was not created by this installer." \
    "Remove it first. If it came from pipx, run: pipx uninstall trueredact"
fi

echo "Installing TrueRedact with $PYTHON"

# An upgrade that was cut off, by a power cut for example
if [ -f "$PREVIOUS/$MARKER" ]; then
  rm -rf "$PREFIX"
  mv "$PREVIOUS" "$PREFIX"
fi

undo() {
  rm -rf "$PREFIX" "$WORK"
  echo "error: the installation did not finish" >&2
  if [ -f "$PREVIOUS/$MARKER" ]; then
    mv "$PREVIOUS" "$PREFIX"
    echo "The version you had is still there." >&2
  fi
}

# A private environment leaves the system Python alone, which Debian and Ubuntu
# insist on (PEP 668). It only works at the place it was made for, so the old one
# steps aside until the new one runs.
WORK="$(mktemp -d)"
if exists "$PREFIX"; then
  touch "$PREFIX/$MARKER"
  mv "$PREFIX" "$PREVIOUS"
fi
trap undo EXIT
mkdir -p "$PREFIX" "$BINDIR"
touch "$PREFIX/$MARKER"
"$PYTHON" -I -m venv "$PREFIX"
install_library
install_package
"$PREFIX/bin/trueredact" --help >/dev/null
trap - EXIT
rm -rf "$WORK" "$PREVIOUS"
if has_window; then window=yes; else window=""; fi
ln -sf "$PREFIX/bin/trueredact" "$BIN"

if [ -z "$window" ] && desktop_is_ours; then
  rm -f "$DESKTOP" "$ICON" # from an earlier version, it would open nothing now
  refresh_menu
elif [ "$(uname -s)" = Linux ] && [ -n "$window" ]; then
  if exists "$DESKTOP" && ! desktop_is_ours; then
    echo "Kept your own $DESKTOP, so no menu entry was added."
  else
    mkdir -p "$APPS" "$ICONS"
    install -m 644 "$REPO/packaging/trueredact.svg" "$ICON"
    # Exec is absolute: the desktop session does not share this shell's PATH
    cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=TrueRedact
GenericName=PDF Redaction Checker
Comment=Check whether a PDF still contains text hidden under a black box
Exec="$BIN" ui
Icon=trueredact
Terminal=false
Categories=Office;
Keywords=pdf;redaction;privacy;security;audit;
StartupNotify=true
EOF
    chmod 644 "$DESKTOP"
    refresh_menu
  fi
fi

echo
echo "Done."
echo "  Check a file:      trueredact scan file.pdf"
echo "  Get a fixed copy:  trueredact fix file.pdf"
if [ -n "$window" ]; then
  echo "  Open the window:   trueredact ui"
  if desktop_is_ours; then
    echo "                     or search your applications for \"TrueRedact\""
  fi
else
  echo
  echo "The window (trueredact ui) is NOT installed. Its files come with a release, and"
  echo "there is none to download for version $VERSION. To build them here instead, install"
  echo "Node 22.12 or newer from https://nodejs.org and run ./install.sh again."
fi
case ":$PATH:" in
  *":$BINDIR:"*) ;;
  *)
    case "${SHELL:-}" in */zsh) rc=.zshrc ;; *) rc=.bashrc ;; esac
    echo
    echo "$BINDIR is not on your PATH yet. Add it, then open a new terminal:"
    echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/$rc"
    ;;
esac
echo
echo "To remove it later:  ./install.sh --uninstall"
