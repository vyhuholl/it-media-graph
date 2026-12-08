# Design

## Context

See proposal.md — Why. What shapes the approach, read in the role, in ansible-core 2.21.2 and on a test host on 2026-12-08:

- **What exists.** `lock.yml` polls the lock's `acquireTime` and takes the lock over by deleting it once it is older than two hours; it then creates its own with `holderIdentity: itgraph`. `quiesce.yml` reads the CronJobs, keeps the names of those already suspended as "suspended before", and suspends the rest with a merge patch of `spec.suspend` alone; `resume.yml` puts back everything but the suspended-before ones. Nothing on a CronJob says who suspended it. A Deployment the run stopped carries `itgraph/stopped-by-run`, which is how the next run tells its own stop from an operator's.
- **Measured: a session outlives its run.** The repository that owns the host keeps an ssh connection two minutes past the run that opened it (`ControlPersist=120s`), and ansible-core closes none at a run's end — `TaskQueueManager.cleanup()` stops the workers and `close()` sets a flag. Two runs four seconds apart on a test host both descended from the same two `sshd-session` processes. A lock naming the holder's session would therefore read as held for as long as the next run keeps that connection — in the incident, until the lock's two hours ran out.
- **Measured: the run is exact where the playbook runs.** The shell a `pipe` lookup starts is a child of a worker, itself forked from the process that runs `ansible-playbook`, and both carry its command line: the topmost of them is the run (ansible-core forces the fork start method on every system). A wrapper above it — `uv run` — carries the words as arguments, not as its script.

## Goals / Non-Goals

**Goals:**

- A run interrupted and started again proceeds at once, and so does one the deploy script starts again after a host was lost.
- Two runs never interleave, takeovers included.
- Nothing the role cannot be sure of makes it take a lock over: what it cannot see, it treats as alive.
- An interrupted run's suspended schedules come back with the next run, in every path that run can take.

**Non-Goals:**

- Shortening the lock's life or the wait for Jobs; a takeover of a lock held by a run that is alive; the other projects' roles.

## Decisions

### 1. What the operator decided (2026-12-08)

To the reading of the incident, «делай все три пункта», and to four questions:

- The lock names its run by the playbook's process where the playbook runs, not by its session on the host — on my proposal, after the session was shown to outlive the run.
- A lock whose holder cannot be looked up goes by its age, as today; the life stays two hours.
- The takeover is one call carrying the version read.
- A run that holds the lock puts back the schedules an interrupted run left, whether or not it stops writers itself.
- This role alone, the others being each in a repository of their own; one OpenSpec change for the lock and the schedules; one release, together with the fix that drops a NUL character from a stored payload — a bugfix outside this change.
- The eight points below that were hers to confirm — the helper and its two questions, the identity of machine, pid and second, what cannot be found or read, the two ways out of a takeover, the schedules read a second time, the mark's name, the two lines of output and the e2e's cases — were listed to her with the artifacts, and she answered «ок, реализуй» the same day.

### 2. A small program beside the role answers two questions where the playbook runs

`files/holder.py`, run by a `pipe` lookup with the playbook's own Python. `me` walks up from itself to the topmost process whose script is `ansible-playbook` or `ansible`, and prints `machine/pid/start`, or nothing when there is none. `alive <identity>` prints `alive`, `dead` or `unknown`: `unknown` when the machine is not this one, the identity does not parse, or the process table cannot be read. A lookup runs where the playbook runs whatever host the task is on, so the lock is still read on the host and judged beside it.

Rejected: recording the pid through the environment, set by the deploy script — a playbook run by hand would name no run, and two repositories would share a convention for one field.

### 3. The identity is machine, pid and the second the process started

The start is `ps -o lstart`, under `LC_ALL=C`: one reading on Linux and on macOS, where the role's tests run. A pid counts as ended when it is gone, when it is a zombie, or when the process now holding it started at another second. A reused pid makes a dead run look alive only when both started in the same second — the wait then ends at the lock's age, the safe side; nothing makes an alive run look ended.

Rejected: boot id and ticks from `/proc` — exact, but Linux alone, and a reboot of the machine would leave a dead run waiting on its age.

### 4. What cannot be found or read is not guessed

With no process found, or an identity past the 128 characters a Lease allows, the lock is taken with `holderIdentity: itgraph`, as today, and goes by its age. A waiter that cannot look a holder up waits by the age. The helper failing to run fails the run at the lock, before anything changes.

### 5. The takeover is one `kubectl replace` carrying the `resourceVersion` that was read — the operator's decision

A `Conflict` means another waiter took the lock over first: the run fails with kubectl's text, as one does that loses the race to create a free lock, having changed nothing. A `NotFound` means the lock was released or removed in that moment: the run goes on to create it, with the version forgotten on the way, where `AlreadyExists` ends it the same way.

Rejected: delete and create, as today — the second of two waiters would delete the first one's new lock, and both would run.

### 6. The schedules are read right after the lock, and once more where writers are stopped

One tasks file, `schedules.yml`, keeps three lists: every schedule, those suspended and unmarked — an operator's, left alone — and those suspended and marked, left by a run that did not finish. `deploy.yml` and `restore.yml` import it after `lock.yml`, and `quiesce.yml` imports it again first: the second reading keeps "as found" meaning the moment of suspending, so a schedule an operator suspends by hand in between stays theirs. The suspended-and-marked ones are not suspended again; they are this run's to put back, and `resume.yml`, in the `always` block, puts them back whether or not the run quiesced.

What goes back is the two kinds by name — the schedules this run suspended, and those it found left — and no other. Found while implementing: with the schedules read on every path, "every schedule but the operator's" would have a run that stops no writer patch every schedule there is.

### 7. The mark is an annotation set and removed by the patches that suspend and put back

`itgraph/suspended-by-run: "true"`, beside `itgraph/stopped-by-run`. The suspending patch carries both the flag and the annotation; the one that puts back carries `false` and `null`, which a merge patch removes. The later server-side apply of the CronJob owns neither and leaves the annotation alone.

### 8. Two lines say what happened

When a run finds schedules left suspended it says how many and which, once, at the reading after the lock, and the report ends with `put back: N` after `restarted` and `polls`: N is how many were found left, which the `always` block then puts back as the run ends. The requirement that lists the report's fields is not modified: the new requirement states this one.

### 9. On a real cluster the e2e tries both sides

A run of `lock.yml` on its own takes the lock in its own name and ends, leaving it: the next takes it over at once, by a replace that keeps the object, though given two minutes for its age. A Lease naming the e2e's own shell — a process that is running — is waited for, the lock's life given as seconds so that the age ends the wait. And on the same cluster a schedule suspended and marked by hand is put back and unmarked by the next run, while one suspended and unmarked stays.

## Risks / Trade-offs

- [The role now depends on `ps` where the playbook runs] → it is on every system the role is tested on; where it is not, no run is named and the lock goes by its age, as before this change.
- [A holder that is alive and stuck] → waited for until the lock's age runs out, as today.
- [A lock from another machine] → by its age: two machines deploying one namespace keep today's rule.
- [The first deploy with this release] → the previous release's lock names no run and its schedules carry no mark: both are as today, and the runbook's cleanup by hand covers them once.
- [Rolled back after an interrupted run of this release] → the previous release does not read the mark, and leaves such a schedule suspended: the cleanup by hand, as for any interrupted run today.
- [The other projects' roles] → unchanged: their locks still go by their age alone.

## Migration Plan

A release of the role with the image, in the test environment first. The inputs of the role do not change. Rollback is the previous release: its lock names no run and goes by its age.

## Open Questions

- How often a takeover happens, and whether any was of a run that was alive — read from the reports of the first weeks; the identity is the helper's to change.
- The same two in the other projects' roles, each in its own repository — the operator's to start.
