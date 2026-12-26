"""install.sh with a pretend Python, so nothing is downloaded and nothing real changes.

The pretend one hands small `-c` checks to the real Python, writes down each call, and
fakes `-m venv` and `-m pip`. CI runs the script with everything real.
"""

import hashlib
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WHEEL = "trueredact-0.1.0-py3-none-any.whl"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a Unix script")

PYTHON = """#!/bin/bash
echo "$@" >> "$LOG"
[ "$1" = -I ] || { echo "not isolated: $*" >&2; exit 97; }
case "$2 $3" in
  "-m venv")
    [ "$FAIL" != venv ] || exit 1
    mkdir -p "$4/bin"; touch "$4/pyvenv.cfg"
    cp "$0" "$4/bin/python"
    printf '#!/bin/sh\\necho new\\n' > "$4/bin/trueredact"
    chmod +x "$4/bin/trueredact" ;;
  "-m pip")
    if [ "$4" = download ]; then
      [ -n "$SERVED" ] || exit 1
      while [ "$1" != -d ]; do shift; done
      cp "$SERVED" "$2/"
    else
      [ "$FAIL" != pip ] || exit 1
      if [ "$FAIL" = kill ]; then kill -9 $PPID; fi
    fi ;;
  "-c "*find_app*) [ -z "$NO_WINDOW" ] ;;
  "-c "*) exec "$REAL" "$@" ;;
esac
"""


class Box:
    """A home folder, a copy of the repository's installer, and the pretend Python."""

    def __init__(self, folder):
        self.home = folder / "home"
        self.repo = folder / "repo"
        self.log = folder / "log"
        self.prefix = self.home / ".local/share/trueredact"
        self.command = self.home / ".local/bin/trueredact"
        tools = folder / "tools"
        for path in (self.home, self.repo / "packaging", self.repo / "src", tools):
            path.mkdir(parents=True)
        for name in ("install.sh", "pyproject.toml", "packaging/trueredact.svg"):
            (self.repo / name).write_bytes((ROOT / name).read_bytes())
        (self.repo / "install.sh").chmod(0o755)
        (tools / "python3.13").write_text(PYTHON)
        (tools / "npm").write_text("#!/bin/sh\nexit 1\n")
        for tool in tools.iterdir():
            tool.chmod(0o755)
        self.wheel = folder / WHEEL
        self.wheel.write_bytes(b"the released package")
        self.hash = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        self.path = f"{tools}:/usr/bin:/bin"

    def release(self, value):
        script = self.repo / "install.sh"
        text, count = re.subn(
            r'(?m)^RELEASE=".*"$', f'RELEASE="{value}"', script.read_text()
        )
        assert count == 1
        script.write_text(text)

    def run(self, *args, cwd=None, **env):
        self.log.write_text("")
        return subprocess.run(
            [self.repo / "install.sh", *args],
            env={
                "HOME": str(self.home),
                "PATH": self.path,
                "LOG": str(self.log),
                "REAL": sys.executable,
                **{key: str(value) for key, value in env.items()},
            },
            cwd=cwd or self.home,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def installed(self):
        """The arguments of each `pip install`."""
        return [x for x in self.log.read_text().splitlines() if "-m pip install" in x]


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_the_release_is_installed_when_its_hash_is_right(box):
    box.release(f"0.1.0 {box.hash}")
    result = box.run(SERVED=box.wheel)
    assert result.returncode == 0, result.stderr
    assert box.installed()[-1].endswith(WHEEL)
    assert "v0.1.0/" + WHEEL in box.log.read_text()
    assert box.command.resolve() == box.prefix / "bin/trueredact"


def test_a_release_with_another_hash_is_refused(box):
    box.release(f"0.1.0 {'0' * 64}")
    result = box.run(SERVED=box.wheel)
    assert result.returncode != 0
    assert "is not the file that was released" in result.stderr
    assert not any(WHEEL in line for line in box.installed())
    assert not box.prefix.exists() and not box.command.is_symlink()


@pytest.mark.parametrize("value", ["", "0.0.9 " + "0" * 64, "0.1.0"])
def test_without_a_hash_for_this_version_nothing_is_downloaded(box, value):
    box.release(value)
    result = box.run(SERVED=box.wheel, NO_WINDOW=1)
    assert result.returncode == 0, result.stderr
    assert "download" not in box.log.read_text()
    assert box.installed()[-1].endswith(str(box.repo))
    assert "is NOT installed" in result.stdout


def test_a_package_of_your_own_needs_its_hash_too(box):
    result = box.run(TRUEREDACT_WHEEL=box.wheel)
    assert result.returncode != 0 and "TRUEREDACT_WHEEL_SHA256" in result.stderr
    result = box.run(TRUEREDACT_WHEEL=box.wheel, TRUEREDACT_WHEEL_SHA256="0" * 64)
    assert result.returncode != 0 and not box.prefix.exists()
    result = box.run(TRUEREDACT_WHEEL=box.wheel, TRUEREDACT_WHEEL_SHA256=box.hash)
    assert result.returncode == 0, result.stderr
    assert box.installed()[-1].endswith(WHEEL)


def test_the_pdf_library_is_pinned_by_hash_to_the_version_we_need(box):
    script = (ROOT / "install.sh").read_text()
    (need,) = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
        "dependencies"
    ]
    assert need in script
    assert len(set(re.findall(r"--hash=sha256:([0-9a-f]{64})\b", script))) >= 9
    assert box.run(NO_WINDOW=1).returncode == 0
    *checked, last = box.installed()
    assert checked and all("--require-hashes" in line for line in checked)
    assert "--no-deps" in last, "nothing may come in without a hash"
    assert "--no-build-isolation" in last, "else pip fetches the newest build tool"
    assert re.search(r"^setuptools==[\d.]+ ", script, re.MULTILINE)


def test_python_files_in_the_current_folder_are_never_run(box, tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    for name in ("ensurepip", "venv", "pip", "hashlib", "trueredact"):
        (folder / f"{name}.py").write_text(f"open('{folder}/ran', 'w').close()")
    result = box.run(
        cwd=folder, TRUEREDACT_WHEEL=box.wheel, TRUEREDACT_WHEEL_SHA256=box.hash
    )
    assert result.returncode == 0, result.stderr
    assert not (folder / "ran").exists()
    calls = [x for x in box.log.read_text().splitlines() if " -m " in x or " -c " in x]
    assert calls and all(x.startswith("-I ") for x in calls)


def old_installation(box):
    assert box.run(NO_WINDOW=1).returncode == 0
    (box.prefix / "bin/trueredact").write_text("#!/bin/sh\necho old\n")


def answer(box):
    return subprocess.run(
        [box.command], capture_output=True, text=True, check=False
    ).stdout


@pytest.mark.parametrize("step", ["venv", "pip"])
def test_a_failed_upgrade_keeps_the_working_installation(box, step):
    old_installation(box)
    result = box.run(FAIL=step)
    assert result.returncode != 0
    assert answer(box) == "old\n"
    assert "still there" in result.stderr
    assert os.listdir(box.prefix.parent) == ["trueredact"], "nothing is left over"

    assert box.run(NO_WINDOW=1).returncode == 0
    assert answer(box) == "new\n"
    assert "trueredact.previous" not in os.listdir(box.prefix.parent)


def test_an_upgrade_that_was_cut_off_is_repaired_by_the_next_run(box):
    old_installation(box)
    box.run(FAIL="kill")
    result = box.run(FAIL="pip")
    assert result.returncode != 0
    assert answer(box) == "old\n"


def test_uninstall_after_a_cut_off_upgrade_leaves_nothing(box):
    old_installation(box)
    box.run(FAIL="kill")
    assert box.run("--uninstall").returncode == 0
    assert [p for p in box.prefix.parent.iterdir() if p.name != "applications"] == []
    assert not box.command.is_symlink()


def test_a_folder_of_somebody_else_is_never_touched(box):
    old_installation(box)
    other = box.prefix.parent / "trueredact.previous"
    other.mkdir()
    (other / "mine").write_text("mine")
    result = box.run()
    assert result.returncode != 0 and "trueredact.previous" in result.stderr
    assert (other / "mine").read_text() == "mine"
    assert answer(box) == "old\n"


def test_a_failed_first_installation_leaves_nothing(box):
    assert box.run(FAIL="pip").returncode != 0
    assert not box.prefix.exists() and not box.command.is_symlink()


def test_the_notices_reach_a_package_built_with_node():
    """The licences of the parts in the window have to come with it."""
    script = (ROOT / "install.sh").read_text()
    copied = re.search(r'cp -R ((?:"\$REPO/\S+"[\s\\]+)+)"\$WORK/"', script)[1]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    for name in [*project["license-files"], project["readme"], "src"]:
        assert f'"$REPO/{name}"' in copied, name
