# Spec Delta

## ADDED Requirements

### Requirement: The Reader Of Channel Links Runs Daily Where A Key Is Configured

Where a YouTube key is configured, the role SHALL schedule `itgraph yt channel-links --limit N` daily, `N` an input of the role, with no retry and a deadline that ends a stuck run, in a pod that reaches the database and the subtitles' proxy alone and holds no API key. Where none is, it SHALL schedule nothing of the kind.

#### Scenario: A host with a key

- **GIVEN** an environment with a YouTube key
- **WHEN** the role has run
- **THEN** the job `itgraph-yt-channel-links` is scheduled daily, on the role's input
- **AND** its arguments are `yt channel-links --limit` and the role's limit
- **AND** a run missed while the host was off starts when it is back

#### Scenario: A host without a key

- **GIVEN** an environment without a YouTube key
- **WHEN** the role has run
- **THEN** no job runs `itgraph yt channel-links`

#### Scenario: The job reaches what the pass reaches

- **GIVEN** the job `itgraph-yt-channel-links`
- **WHEN** its pod is rendered
- **THEN** it reaches the database and the subtitles' proxy alone
- **AND** it holds neither an API key nor a Telegram credential

#### Scenario: A deploy suspends it with the rest

- **GIVEN** a deploy that suspends the schedules
- **WHEN** it has run
- **THEN** the job `itgraph-yt-channel-links` was suspended and put back as the others were

## MODIFIED Requirements

### Requirement: Egress Is Denied Unless Named

Every pod's outbound traffic SHALL be denied except what its workload needs. Passes making no external request — including scoring, baselines, and YouTube's rising selection without a key — SHALL reach DNS and the database alone. The collector, the subtitles job and the reader of channel links SHALL reach only DNS, the database, and their own proxy. The summaries job SHALL reach DNS, the database and the internet, and neither proxy.

#### Scenario: The collector going direct

- **GIVEN** a pod with the collector's labels and no proxy settings
- **WHEN** it opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The collector through the proxy

- **WHEN** a pod with the collector's labels connects to the proxy
- **THEN** the connection is accepted

#### Scenario: The subtitles job going direct

- **GIVEN** a pod with the subtitles job's labels
- **WHEN** it opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The subtitles job at the collector's proxy

- **WHEN** a pod with the subtitles job's labels connects to the collector's proxy
- **THEN** the connection does not leave the namespace

#### Scenario: The reader of channel links at the collector's proxy

- **WHEN** a pod with the reader of channel links' labels connects to the collector's proxy
- **THEN** the connection does not leave the namespace

#### Scenario: The summaries job going direct

- **WHEN** a pod with the summaries job's labels opens a connection to an address on the internet
- **THEN** the connection is accepted

#### Scenario: The summaries job at either proxy

- **WHEN** a pod with the summaries job's labels connects to either proxy
- **THEN** the connection does not leave the namespace

#### Scenario: An analysis job

- **WHEN** a detection or baseline pod, or a YouTube scoring or baseline pod, opens a connection to an address on the internet
- **THEN** the connection does not leave the namespace

#### Scenario: The database

- **WHEN** the database's pod opens a connection anywhere
- **THEN** the connection does not leave the pod
