"""Names the run that holds a deploy lock, and says whether it is still going.

    holder.py me                machine/pid/start — the run this runs in — or
                                nothing where it finds none
    holder.py alive IDENTITY    alive, dead or unknown

The role runs it where the playbook runs, with the playbook's own Python: a
lookup runs there whatever host the task is on, and the process to be named is
there. It reads the process table alone — no cluster, no network.

A run is the topmost process whose script is `ansible-playbook` or `ansible`.
The workers a playbook forks carry its command line, and so does the shell a
lookup starts, so walking up from here meets them before the run itself. A
wrapper above the run — a package runner, a shell, a make — carries the words
as arguments and is not named.

The identity is the machine, the pid and the second the process started. A pid
counts as ended when it is gone, when it is a zombie, or when the process
holding it started at another second. One reused within the same second makes
an ended run look alive, and its lock is then waited for until its age runs
out; a run that is going never reads as ended.
"""

import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass

SCRIPTS = ("ansible-playbook", "ansible")
MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
# What `ps` is asked, in its own words whatever the machine's locale: the
# parent, the state, when the process started, and its command line.
CLOCK = ["ps", "-ww", "-o", "ppid=,stat=,lstart=,command=", "-p"]


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    state: str
    # The second the process started, by this machine's clock.
    started: int
    arguments: list[str]


def machine() -> str:
    return socket.gethostname().rstrip(".")


def _started(month: str, day: str, clock: str, year: str) -> int:
    """The second a process started, from what `ps` wrote of its date: the
    machine's own wall clock, which `mktime` reads as such."""
    hour, minute, second = (int(part) for part in clock.split(":"))
    if month not in MONTHS:
        raise OSError(f"ps wrote the month as {month!r}, not in its own words")
    # `ps` writes the date in local time.
    wall_clock = time.struct_time(
        (
            int(year),
            MONTHS.index(month) + 1,
            int(day),
            hour,
            minute,
            second,
            0,
            0,
            -1,
        )
    )
    return int(time.mktime(wall_clock))


def _arguments(pid: int, command: str) -> list[str]:
    """What a process was started with: exactly where `/proc` says so, and
    from `ps` where it does not — there a path with a space in it is cut."""
    if os.path.isdir("/proc"):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as spoken:
                words = spoken.read().split(b"\0")
        except OSError:
            words = []
        if words:
            return [word.decode("utf-8", "replace") for word in words if word]
    return command.split()


def read(pid: int) -> Process | None:
    """What the process table says of a pid: nothing where there is no such
    process, and `OSError` where the table cannot be read."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        # It exists, and is somebody else's: `ps` still tells of it.
        pass
    done = subprocess.run(
        [*CLOCK, str(pid)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    # Its parent, its state, the five fields of when it started, its command.
    fields = done.stdout.strip().split(None, 7)
    if len(fields) != 8:
        raise OSError(f"ps said of pid {pid}: {done.stdout.strip()!r}")
    parent, state, _weekday, month, day, clock, year, command = fields
    return Process(
        pid=pid,
        parent=int(parent),
        state=state,
        started=_started(month, day, clock, year),
        arguments=_arguments(pid, command),
    )


def is_run(arguments: list[str]) -> bool:
    """Whether a process was started as a playbook: a Python, and the script
    it runs `ansible-playbook` or `ansible`."""
    if len(arguments) < 2:
        return False
    interpreter = os.path.basename(arguments[0]).lower()
    script = os.path.basename(arguments[1])
    return interpreter.startswith("python") and script in SCRIPTS


def me() -> str:
    """The topmost playbook this process runs in, or nothing where there is
    none, or where the table cannot be read on the way up."""
    pid = os.getpid()
    top: Process | None = None
    for _ in range(200):
        if pid <= 1:
            break
        try:
            found = read(pid)
        except OSError:
            break
        if found is None:
            break
        if is_run(found.arguments):
            top = found
        pid = found.parent
    if top is None:
        return ""
    return f"{machine()}/{top.pid}/{top.started}"


def alive(identity: str) -> str:
    """Whether the run an identity names is still going.

    `unknown` is for what cannot be told: another machine, an identity that is
    not one, a process the table will not speak of.
    """
    parts = identity.split("/")
    if (
        len(parts) != 3
        or parts[0] != machine()
        or not parts[1].isdigit()
        or not parts[2].isdigit()
    ):
        return "unknown"
    try:
        found = read(int(parts[1]))
    except OSError:
        return "unknown"
    if (
        found is None
        or found.state.startswith("Z")
        or found.started != int(parts[2])
    ):
        return "dead"
    return "alive"


def main(argv: list[str]) -> int:
    if argv == ["me"]:
        sys.stdout.write(me())
        return 0
    if len(argv) == 2 and argv[0] == "alive":
        sys.stdout.write(alive(argv[1]))
        return 0
    sys.stderr.write("usage: holder.py me | holder.py alive IDENTITY\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
