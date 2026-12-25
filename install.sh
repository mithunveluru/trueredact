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
trap 'rm -rf "$PREFIX"; echo "error: the installation did not finish" >&2' EXIT
"$PYTHON" -m venv "$PREFIX"
PIP_DISABLE_PIP_VERSION_CHECK=1 "$PREFIX/bin/python" -m pip install --quiet "$REPO"
"$PREFIX/bin/trueredact" --help >/dev/null
trap - EXIT
ln -sf "$PREFIX/bin/trueredact" "$BIN"

if [ "$(uname -s)" = Linux ]; then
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
echo "  Check a file:     trueredact scan file.pdf"
echo "  Open the window:  trueredact ui"
if desktop_is_ours; then
  echo "                    or search your applications for \"TrueRedact\""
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
