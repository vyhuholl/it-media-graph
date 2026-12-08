# Tasks

## 1. The helper

- [x] 1.1 `deploy/ansible/itgraph/files/holder.py`: `me` walks up to the topmost process whose script is `ansible-playbook` or `ansible` and prints `machine/pid/start` — the start from `ps -o lstart` under `LC_ALL=C` — or nothing when there is none; `alive <identity>` prints `alive`, `dead` or `unknown` (design.md, Decisions 2 and 3). Verify: `tests/test_deploy_role_holder.py` — the test's own pid is `alive`; a child that has exited is `dead`; the same pid with another second is `dead`; a zombie is `dead`; another machine, a malformed identity and a pid that cannot be read are `unknown`; under three processes standing in for the run, nested, `me` names the topmost; under a runner carrying the word as an argument it names the playbook below and not the runner; under none it prints nothing, and so it does where the table cannot be read.

## 2. The lock

- [x] 2.1 `deploy/ansible/itgraph/vars/main.yml`, `tasks/lock.yml`: the run's own name, read by the helper, with `itgraph` where it found none or the name is past 128 characters; what the lock reads as — absent, its run ended, running, or unknown — read anew at each poll; the Lease's document for a create and for a replace (design.md, Decisions 2 to 4). Verify: `tests/test_deploy_role_run.py` — read while the lock is being taken, the name is of this machine, of a process that is going and of the playbook; with the helper finding nothing, and with a name too long, it names `itgraph`; with the helper failing to run, the run fails at the lock and calls nothing.
- [x] 2.2 `tasks/lock.yml`: the lock is read as JSON; the wait ends once it is absent, its run has ended, or its age has run out, and a holder that cannot be looked up goes by its age alone; the takeover is a `replace` carrying the `resourceVersion` read, a `Conflict` fails the run and a `NotFound` goes on to the create (design.md, Decision 5). Verify: `tests/test_deploy_role_run.py` — a lock taken a minute ago by a run that ended is taken over on the first read, by one `replace` whose stdin holds the version read and the run's own name, with no `delete` and no `create`; one held by a running process, one from another machine and one left by an older release are each waited for a second short of two hours; each of the three is taken over at two hours by age; a `Conflict` fails the run with no other changing call; a `NotFound` is followed by a `create` carrying no version.

## 3. The schedules

- [x] 3.1 `deploy/ansible/itgraph/tasks/schedules.yml`, one reading and three lists, imported by `deploy.yml` and `restore.yml` after `lock.yml` and by `quiesce.yml` first; `quiesce.yml` suspends with the mark and leaves the marked ones alone; `resume.yml` puts back this run's and those an interrupted run left, and no other, and removes the mark (design.md, Decisions 6 and 7). Verify: `tests/test_deploy_role_run.py` — the patch that suspends carries the annotation and the one that puts back carries `false` and a `null`; schedules suspended and marked by an interrupted run are put back by a run that stops writers, by one that does not, and by one that fails midway, and are not suspended again; a schedule suspended by hand, unmarked, is left alone by both; a run interrupted after putting back some — the next puts back the rest; a run that suspended nothing and found nothing left patches nothing; the existing tests of the schedules pass on the new patch.
- [x] 3.2 `deploy.yml` and `restore.yml`: the import, a line when schedules left suspended are found, and the report's `put back: N` (design.md, Decision 8). Verify: `tests/test_deploy_role_run.py` — a run that found some prints the line once and ends its report with their count; one that found none ends with `put back: 0`; a restore puts back what it found and says so.

## 4. On a cluster

- [x] 4.1 `deploy/ansible/e2e.sh`: a lock a run that has ended left is taken over at once, by a replace that keeps the object; one held by a run that is going is waited for, the lock's life given as seconds; a schedule suspended and marked is put back and unmarked by the next run, and one suspended and unmarked stays (design.md, Decision 9). Verify: `make test-e2e` green — 91 checks, 2026-12-08. Found there on the way: a poll given on the command line as text broke the wait's count of retries, now read as a number as the life is.

## 5. Documents and specs

- [x] 5.1 `deploy/runbook.md`: the list of what a deploy does says when a lock is taken over; "If a run does not finish" says that a run started again takes the lock over at once and puts the schedules back itself, and keeps the commands by hand for a lock or schedules left by a release before this one. Verify: a read of both places.
- [x] 5.2 The delta of this change. Verify: `openspec validate take-over-an-interrupted-run --strict`.

## 6. Integration

- [x] 6.1 `make validate` green on the final code. Verify: its output — 4431 tests, lint, typecheck and ansible-lint, 2026-12-08.
- [x] 6.2 `make test-e2e` green on the final code. Verify: its output.

## 7. Operator steps

- [ ] 7.1 **(operator)** A release tag, with the fix that drops a NUL character from a stored payload; the pin moved and deployed in the test environment first, then in production.
- [ ] 7.2 **(operator)** In the test environment, once: a run interrupted at its wait and started again proceeds at once, and its report says how many schedules it put back.
- [ ] 7.3 **(operator)** The first weeks' reports: whether a takeover met a run that was alive.

## Workflow follow-up

- Archive the change after the release is deployed and the first interrupted run has been read.
- The same two in the other projects' roles — the operator's to start.
