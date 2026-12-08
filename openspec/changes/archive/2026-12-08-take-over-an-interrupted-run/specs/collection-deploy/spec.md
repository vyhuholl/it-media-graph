# Spec Delta

## MODIFIED Requirements

### Requirement: Two Runs Never Interleave

The role SHALL hold a lock in the namespace for the length of a run, and a restore SHALL take the same one. A second run SHALL wait while the run holding it is still running, and SHALL take the lock over once that run has ended or once the lock is older than any run could last.

#### Scenario: Two runs at once

- **WHEN** two runs start together
- **THEN** one proceeds, and the other waits or fails having changed nothing

#### Scenario: A run that was killed

- **GIVEN** a lock left by a run that was killed, older than the longest run
- **WHEN** a new run starts
- **THEN** it takes the lock over

## ADDED Requirements

### Requirement: The Lock Names Its Run

The lock SHALL name the run holding it, by the playbook's own process on the machine the playbook runs on, and a waiting run SHALL look that process up from the machine it runs on. A lock naming a run the waiting one cannot look up — held from another machine, or left by a release that named none — SHALL be judged by its age alone, and so SHALL one whose holder could not be looked up at all.

#### Scenario: A lock taken by this release

- **WHEN** a run takes the lock
- **THEN** the lock names that run's own process and no other

#### Scenario: A lock from another machine

- **GIVEN** a lock held by a run on another machine, younger than the longest run
- **WHEN** a run starts here
- **THEN** it waits, as it does for any lock whose age has not run out

#### Scenario: A lock left by an older release

- **GIVEN** a lock that names no run, younger than the longest run
- **WHEN** a run starts
- **THEN** it waits, as it does for any lock whose age has not run out

### Requirement: A Lock Whose Run Has Ended Is Taken Over At Once

A waiting run SHALL take the lock over as soon as the run it names has ended, whatever the lock's age. The takeover SHALL be one call carrying the version of the lock that was read: a run that finds the lock changed since SHALL fail having changed nothing, as one does that loses the race for a free lock.

#### Scenario: A run that was interrupted

- **GIVEN** a lock taken a minute ago by a run that was interrupted
- **WHEN** another run starts
- **THEN** it takes the lock over without waiting

#### Scenario: A run that is still going

- **GIVEN** a lock held by a run that is still running
- **WHEN** another run starts
- **THEN** it waits, taking nothing over

#### Scenario: Two runs taking over together

- **GIVEN** a lock whose run has ended
- **WHEN** two runs take it over at the same moment
- **THEN** one holds it, and the other fails having changed nothing

### Requirement: Schedules Left By An Interrupted Run Are Put Back

A run that suspends a schedule SHALL mark it as suspended by a run, and SHALL remove the mark as it puts it back. A run holding the lock that finds a schedule suspended and so marked — left by a run that did not finish — SHALL put it back before it ends, whether or not the run itself stops writers, and its report SHALL say how many it put back.

#### Scenario: Schedules left by an interrupted run

- **GIVEN** schedules suspended and marked by a run that was interrupted
- **WHEN** another run takes the lock and ends
- **THEN** they are no longer suspended and carry no mark, and the report says how many were put back

#### Scenario: A run that stops no writer

- **GIVEN** schedules suspended and marked by a run that was interrupted
- **WHEN** the next run changes nothing about the database
- **THEN** it puts them back all the same

#### Scenario: A schedule suspended by hand

- **GIVEN** a schedule suspended by an operator, carrying no mark
- **WHEN** a run ends, whether or not it stopped writers
- **THEN** that schedule is still suspended

#### Scenario: Interrupted while putting them back

- **GIVEN** a run interrupted after putting back some of the schedules it suspended
- **WHEN** the next run ends
- **THEN** the rest are back as well
