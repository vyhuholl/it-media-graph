# Proposal

## Why

On 2026-12-08 a deploy of a release with a migration was interrupted at its wait for running Jobs, and started again half a minute later. The interrupted run had suspended all sixteen schedules and held the lock; the second found the lock and waited for it, as "Two Runs Never Interleave" requires, until it would be two hours old — with every schedule suspended the whole time. Interrupting a run is what the runbook itself advises to not wait the hour out, so until this change every such interruption costs the two hours or a cleanup by hand.

The cleanup by hand has a trap of its own. A run that finds schedules already suspended keeps them as suspended before it, and never puts them back: delete the lock alone, and the next deploy ends green with every schedule still off. Nothing says so for an hour, when the monitoring of the host's repository notices.

## What Changes

- **The lock names the run that holds it**: the process of the playbook itself, on the machine it runs on. The run is asked for it there, not on the host: the connection a run reaches the host over outlives it and is taken up by the next run started inside two minutes, so a session says nothing about whether its run is still going.
- **A lock whose run has ended is taken over at once**, interrupted or having lost its host alike. The takeover is one `kubectl replace` carrying the version that was read: of two runs taking over together, one wins and the other fails having changed nothing, as a run does today that loses the race for a free lock.
- **A lock whose run cannot be seen goes by its age**, as it does today: one left by a release that named no run, one taken from another machine, a check that could not be made. The lock's life stays two hours.
- **A run that suspends a schedule marks it**, as it marks a workload it stopped: `itgraph/suspended-by-run`, set by the patch that suspends and removed by the patch that puts back.
- **A run that holds the lock puts back what an interrupted run left** — a schedule suspended and so marked — whether or not it stops writers itself, and its report says how many it put back.
- **Not in this change:** the same two in the other projects' roles, each in a repository of its own; the lock's life; how Jobs are waited for.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `collection-deploy`: "Two Runs Never Interleave" gains the run that has ended beside the age, and two requirements of their own are added — one for the lock naming its run and being taken over, one for the schedules an interrupted run leaves.

## Impact

- **Role**: `deploy/ansible/itgraph` — `tasks/lock.yml`, `quiesce.yml` and `resume.yml`; a new `tasks/schedules.yml`, imported right after the lock by `deploy.yml` and `restore.yml` and again where writers are stopped; `vars/main.yml`; a new `files/holder.py`, which runs where the playbook runs and reads no cluster; the report's one line more; `deploy/ansible/e2e.sh`.
- **Tests**: `tests/test_deploy_role_run.py`; a new `tests/test_deploy_role_holder.py`.
- **Documents**: `deploy/runbook.md`; the main spec at archive.
- **Untouched**: the image, the schema, every workload, the restore's own steps, how the lock is taken where it is free, how a release is published.
- **A first deploy with this release** meets what the previous one left: its lock names no run and goes by its age, and the schedules it suspended carry no mark and are left as an operator's would be. The runbook's cleanup by hand covers that once.
