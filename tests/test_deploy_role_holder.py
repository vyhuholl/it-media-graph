"""The helper that names a run and says whether it is still going.

It runs where the playbook runs, so it is run here as the role runs it: with a
Python of its own, under processes standing in for the ones it is to name.
"""

import os
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest
from roleharness import HOLDER, load_holder

# A process standing in for a playbook: a Python, and a script named as the
# playbook's. It runs what it is given, and exits with its status.
STAND_IN = """\
import subprocess
import sys
raise SystemExit(subprocess.run(sys.argv[1:]).returncode)
"""
# A runner above it, as a package runner stands above a playbook: it is given
# the playbook's name as an argument, and starts that script beside itself. It
# writes down the pid of what it started, for the test to read it by.
RUNNER = """\
import os
import subprocess
import sys
from pathlib import Path

here = os.path.dirname(os.path.abspath(__file__))
script = os.path.join(here, sys.argv[1])
started = subprocess.Popen([sys.executable, script, *sys.argv[3:]])
Path(sys.argv[2]).write_text(str(started.pid))
raise SystemExit(started.wait())
"""
# The last of a chain: the helper, under every stand-in above it. It writes what
# the helper said and then waits, so that the top of the chain is still there
# to be read while the answer is checked against it.
LEAF = """\
import subprocess
import sys
import time
from pathlib import Path

said = subprocess.run([sys.executable, sys.argv[1], "me"], capture_output=True)
Path(sys.argv[2]).write_bytes(said.stdout)
Path(sys.argv[3]).touch()
while not Path(sys.argv[3] + ".go").exists():
    time.sleep(0.02)
"""


@pytest.fixture(scope="module")
def holder() -> ModuleType:
    return load_holder()


def answer(*words: str) -> str:
    """What the helper says, run as the role runs it."""
    done = subprocess.run(
        [sys.executable, str(HOLDER), *words],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def said_under(
    tmp_path: Path,
    holder: ModuleType,
    playbooks: int,
    *,
    wrapped: bool = False,
) -> tuple[str, str, int]:
    """What `me` says under `playbooks` stand-ins, each inside the next: its
    answer, the identity of the topmost stand-in read while it still ran, and
    the pid of the outermost process of all."""
    scripts = tmp_path / "bin"
    scripts.mkdir()
    playbook = scripts / "ansible-playbook"
    playbook.write_text(STAND_IN)
    leaf = scripts / "leaf.py"
    leaf.write_text(LEAF)
    said, ready, started = (
        tmp_path / name for name in ("said", "ready", "started")
    )

    command = [sys.executable, str(leaf), str(HOLDER), str(said), str(ready)]
    for _ in range(playbooks):
        command = [sys.executable, str(playbook), *command]
    if wrapped:
        # Above the topmost playbook, a runner carrying the word as an
        # argument — as a package runner carries it.
        runner = scripts / "runner.py"
        runner.write_text(RUNNER)
        command = [
            sys.executable,
            str(runner),
            "ansible-playbook",
            str(started),
            *command,
        ]

    outer = subprocess.Popen(command)
    try:
        deadline = time.monotonic() + 60
        while not ready.exists() and time.monotonic() < deadline:
            assert outer.poll() is None, (
                "the chain ended before the helper ran"
            )
            time.sleep(0.02)
        assert ready.exists(), "the helper did not run in time"
        top = int(started.read_text()) if wrapped else outer.pid
        named = f"{holder.machine()}/{top}/{holder.read(top).started}"
        answer_ = said.read_text()
    finally:
        Path(str(ready) + ".go").touch()
        outer.wait(timeout=60)
    return answer_, named, outer.pid


def test_the_runs_own_process_is_alive_and_an_ended_one_is_dead(
    holder: ModuleType,
) -> None:
    now = holder.read(os.getpid())
    identity = f"{holder.machine()}/{os.getpid()}/{now.started}"

    assert answer("alive", identity) == "alive"
    # The same pid, started at another second: another process holds it now.
    another = f"{holder.machine()}/{os.getpid()}/{now.started + 1}"
    assert answer("alive", another) == "dead"
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    ended = f"{holder.machine()}/{child.pid}/{now.started}"
    assert answer("alive", ended) == "dead"


@pytest.mark.parametrize(
    "identity",
    [
        "itgraph",
        "elsewhere/1/1",
        "a/b/c/d",
        "machine/pid/second",
        "/1/1",
        "m//1",
        "m/1/",
    ],
)
def test_what_is_not_an_identity_of_this_machine_is_unknown(
    identity: str,
) -> None:
    assert answer("alive", identity) == "unknown"


def test_a_process_the_table_will_not_speak_of_is_unknown(
    holder: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(pid: int) -> None:
        raise OSError(f"ps said nothing of pid {pid}")

    monkeypatch.setattr(holder, "read", unreadable)
    assert holder.alive(f"{holder.machine()}/{os.getpid()}/1") == "unknown"


def test_a_zombie_is_ended(
    holder: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = holder.read(os.getpid())
    gone = holder.Process(now.pid, now.parent, "Z", now.started, [])
    monkeypatch.setattr(holder, "read", lambda pid: gone)
    assert (
        holder.alive(f"{holder.machine()}/{now.pid}/{now.started}") == "dead"
    )


def test_me_names_the_topmost_of_nested_playbooks(
    tmp_path: Path, holder: ModuleType
) -> None:
    # Three stand-ins, one inside the next: the helper runs under all of them.
    said, top, outer = said_under(tmp_path, holder, playbooks=3)

    assert said == top
    assert said.split("/")[1] == str(outer)


def test_a_wrapper_carrying_the_word_as_an_argument_is_not_named(
    tmp_path: Path, holder: ModuleType
) -> None:
    said, top, wrapper = said_under(
        tmp_path, holder, playbooks=2, wrapped=True
    )

    assert said == top
    assert said.split("/")[1] != str(wrapper)


def test_me_says_nothing_under_no_playbook() -> None:
    # Under the suite's own processes there is none.
    assert answer("me") == ""


def test_me_says_nothing_where_the_table_cannot_be_read(
    holder: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(holder, "CLOCK", ["no-such-ps", "-p"])
    assert holder.me() == ""


@pytest.mark.parametrize(
    ("arguments", "is_one"),
    [
        (["/usr/bin/python3", "/usr/bin/ansible-playbook", "site.yml"], True),
        (["/opt/venv/bin/python3.14", "/opt/venv/bin/ansible", "all"], True),
        (["/usr/bin/python3.12", "-m", "pytest"], False),
        (["/usr/local/bin/uv", "run", "ansible-playbook", "site.yml"], False),
        (["bash", "-c", "ansible-playbook site.yml"], False),
        (["make", "itgraph", "v1.2.0"], False),
        (["/usr/bin/python3"], False),
        ([], False),
    ],
)
def test_only_a_python_running_the_playbook_is_a_run(
    holder: ModuleType, arguments: list[str], is_one: bool
) -> None:
    assert holder.is_run(arguments) is is_one
