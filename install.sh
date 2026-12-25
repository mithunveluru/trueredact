#!/usr/bin/env bash
# Install TrueRedact for the current user on Linux or macOS: the `trueredact`
# command, and on Linux an entry in the applications menu.
# Nothing needs root, and only files this script created are ever replaced or removed.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/.local/share/trueredact"
MARKER="$PREFIX/.created-by-install-sh"
BINDIR="$HOME/.local/bin"
BIN="$BINDIR/trueredact"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
DESKTOP="$APPS/trueredact.desktop"
ICON="$ICONS/trueredact.svg"
VERSION="$(sed -n 's/^version = "\(.*\)"$/\1/p' "$REPO/pyproject.toml")"
# The released package has the window built in. Set TRUEREDACT_WHEEL to use a
# package file that is already on this computer.
WHEEL="${TRUEREDACT_WHEEL:-https://github.com/mithunveluru/trueredact/releases/download/v$VERSION/trueredact-$VERSION-py3-none-any.whl}"

fail() {
  printf 'error: %s\n' "$@" >&2
  exit 1
}

exists() { [ -e "$1" ] || [ -L "$1" ]; }

# The second test recognises installs made before the marker existed
prefix_is_ours() {
  [ -f "$MARKER" ] || { [ -f "$PREFIX/pyvenv.cfg" ] && [ -f "$PREFIX/bin/trueredact" ]; }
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

  if [ -n "$removed" ]; then echo "TrueRedact was removed."; else echo "Nothing to remove."; fi
  for path in "$BIN" "$PREFIX" "$DESKTOP"; do
    if exists "$path"; then echo "Left alone, not created by this installer: $path"; fi
  done
  if exists "$BIN" && command -v pipx >/dev/null; then
    echo "If you installed it with pipx, run: pipx uninstall trueredact"
  fi
}

pip_install() {
  PIP_DISABLE_PIP_VERSION_CHECK=1 "$PREFIX/bin/python" -m pip install --quiet "$1"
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
  cp -R "$REPO/pyproject.toml" "$REPO/README.md" "$REPO/LICENSE" "$REPO/src" "$WORK/"
  for name in "$REPO"/web/* "$REPO"/web/.npmrc; do
    case "${name##*/}" in node_modules | dist | test-results) continue ;; esac
    cp -R "$name" "$WORK/web/"
  done
  rm -rf "$WORK/web/public/engine"
  (cd "$WORK/web" && npm ci --no-audit --no-fund --loglevel=error &&
    node scripts/build-local.mjs) >"$WORK/log" 2>&1 || { tail -n 15 "$WORK/log" >&2; return 1; }
}

has_window() {
  "$PREFIX/bin/python" -c \
    'import sys; from trueredact.web import find_app; sys.exit(find_app() is None)'
}

# The window needs built files that are not in git. They come from the first of: this
# folder, the release of this version, a build with Node. Without any of them the
# commands are installed alone, and the end of this script says so.
install_package() {
  if [ -f "$REPO/src/trueredact/app/index.html" ]; then
    pip_install "$REPO"
  elif pip_install "$WHEEL" 2>/dev/null; then
    echo "Installed the released version $VERSION"
  elif has_node && echo "Building the window with Node, this can take a minute" && build_window; then
    pip_install "$WORK"
  else
    pip_install "$REPO"
  fi
}

# Prints a Python that is new enough and able to create environments
find_python() {
  local candidate too_bare=""
  # Versioned names first: on macOS plain python3 is often Apple's older one
  for candidate in python3.13 python3.12 python3.11 python3.14 python3 python; do
    command -v "$candidate" >/dev/null || continue
    "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || continue
    if "$candidate" -c 'import ensurepip, venv' 2>/dev/null; then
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

PYTHON="$(find_python)"

# Checked before anything changes
if exists "$PREFIX" && ! prefix_is_ours; then
  fail "$PREFIX exists and was not created by this installer. Move it away first."
fi
if exists "$BIN" && ! bin_is_ours; then
  fail "$BIN exists and was not created by this installer." \
    "Remove it first. If it came from pipx, run: pipx uninstall trueredact"
fi

echo "Installing TrueRedact with $PYTHON"

# A private environment leaves the system Python alone, which Debian and Ubuntu
# insist on (PEP 668).
rm -rf "$PREFIX"
mkdir -p "$PREFIX" "$BINDIR"
touch "$MARKER"
WORK="$(mktemp -d)"
trap 'rm -rf "$PREFIX" "$WORK"; echo "error: the installation did not finish" >&2' EXIT
"$PYTHON" -m venv "$PREFIX"
install_package
"$PREFIX/bin/trueredact" --help >/dev/null
trap - EXIT
rm -rf "$WORK"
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
  echo "version $VERSION could not be downloaded. To build them here instead, install"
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
