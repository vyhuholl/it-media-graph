# database-backups Specification

## Purpose
Where the database's dumps live and what leaves the collection host: every verified inventory and full dump is also copied off-site, encrypted before it leaves, into a store the host can add to but never delete from or read back, within a fixed budget that costs nothing; the dump a migration takes first stays on the host.

## Requirements

### Requirement: Dumps Outlive The Workloads

The system SHALL keep dumps on storage that survives the removal and recreation of every workload in the collection namespace, the database's own included. Taking and verifying a dump SHALL need nothing installed on the host itself.

#### Scenario: Workloads are recreated

- **GIVEN** dumps taken on the collection host
- **WHEN** every workload in the namespace is deleted and deployed again
- **THEN** the same dumps are present afterwards

#### Scenario: Nothing on the host but the cluster

- **GIVEN** a host with no container runtime or PostgreSQL client of its own beyond the cluster's
- **WHEN** a scheduled backup runs
- **THEN** the dump is taken and read back with `pg_restore --list` as before

### Requirement: Full Dumps Stay Four Weeks

The system SHALL keep every local full dump taken in the last 28 days, a full dump taken by hand included, and SHALL keep the four newest whatever their age. A full dump SHALL be pruned only when it is both older than 28 days and not among the four newest. A dump taken before a migration is not a full dump here: it neither counts toward these bounds nor is pruned by them.

#### Scenario: Full dumps taken by hand

- **GIVEN** weekly full dumps from the last four weeks
- **WHEN** three full dumps are taken by hand in one day
- **THEN** every weekly full dump from the last four weeks is still there

#### Scenario: A day of migrations

- **GIVEN** weekly full dumps from the last four weeks
- **WHEN** three migrations in one day each take their dump first
- **THEN** the host's full dumps are the same files as before the first migration

#### Scenario: Dumps that stopped

- **GIVEN** no full dump taken for six weeks
- **WHEN** the next one is taken
- **THEN** the four newest full dumps remain

### Requirement: Copies Are Encrypted Before They Leave

The system SHALL encrypt every copy on the host, to a public recipient key, before any byte of it is sent. The private key SHALL NOT be on the collection host or in the repository.

#### Scenario: The store holds ciphertext

- **WHEN** an off-site copy is downloaded
- **THEN** it is not readable as a PostgreSQL archive without the private key

#### Scenario: The host cannot read its own copies

- **WHEN** the collection host's configuration and volumes are searched
- **THEN** no key able to decrypt an off-site copy is found

#### Scenario: A copy decrypts to the dump

- **GIVEN** an off-site copy and the operator's private key
- **WHEN** the copy is decrypted
- **THEN** the result is byte-identical to the local dump it was made from
- **AND** `pg_restore --list` reads it

### Requirement: The Host Cannot Remove Or Replace A Copy

The credential the collection host holds for the off-site store SHALL allow adding copies and listing their names, and SHALL NOT allow deleting, overwriting or downloading them. A copy's name SHALL be unique, so that a new copy never takes the place of an old one.

#### Scenario: Deleting with the host's credential

- **WHEN** a delete of an off-site copy is attempted with the host's credential
- **THEN** the store refuses it

#### Scenario: A name already in the store

- **GIVEN** a dump whose copy is already in the store
- **WHEN** a backup run starts
- **THEN** it is not uploaded again

### Requirement: A Copy Counts Once The Store Confirms It

The system SHALL treat a dump as copied only when the store has confirmed the upload against a checksum computed on the host. An upload whose checksum the store did not confirm SHALL count as failed.

#### Scenario: The checksum does not match

- **WHEN** the store rejects an upload because the content does not match the checksum sent with it
- **THEN** the dump is reported as not copied, and the run fails

### Requirement: Retention Belongs To The Store

Off-site copies SHALL be removed by the store's own rules after a fixed age, one age for inventory copies and one for full copies. The collection host SHALL NOT prune off-site copies, and pruning local dumps SHALL NOT affect them.

#### Scenario: An old copy goes by itself

- **GIVEN** an off-site copy older than the retention for its kind
- **THEN** the store removes it without any action from the host

#### Scenario: Local pruning stays local

- **WHEN** a backup run prunes local dumps
- **THEN** no off-site copy is removed

### Requirement: Off-Site Copies Cost Nothing

The off-site copies SHALL stay under a fixed size ceiling inside the store's free tier, and the store's spending cap SHALL be zero, so that going over fails uploads instead of billing.

#### Scenario: Retention fits the ceiling

- **GIVEN** the current sizes of inventory and full dumps and the configured retention
- **THEN** the copies the store keeps add up to less than the ceiling

#### Scenario: Over the cap

- **WHEN** an upload would take the store past its free tier
- **THEN** the store refuses it
- **AND** the backup run fails and says so, rather than anything being billed

### Requirement: A Full Dump Restores Into A Test Environment With One Entry Point

The role's restore entry point SHALL take the path of a full dump on the host and replace the environment's database with it. It SHALL refuse to run unless the environment allows restores and does not collect, and SHALL refuse a file `pg_restore` cannot read, before touching anything. It SHALL never touch the session's volume.

#### Scenario: Refused in an environment that collects

- **GIVEN** an environment that collects
- **WHEN** the restore entry point runs, whatever else it is given
- **THEN** it fails before reading the file or touching anything

#### Scenario: Refused without the input

- **GIVEN** an environment that does not collect, and no input allowing restores
- **WHEN** the restore entry point runs
- **THEN** it fails before reading the file or touching anything

#### Scenario: Not a dump

- **GIVEN** a missing file, a text file, or a dump cut short inside its table of contents
- **WHEN** the restore entry point runs
- **THEN** it fails naming the path, and the database is as it was

#### Scenario: Writers stopped first

- **WHEN** the data is replaced
- **THEN** the bot is stopped, the schedules are suspended, and no Job of the namespace is running
- **AND** afterwards the bot runs and the schedules are as they were

#### Scenario: A copy from the off-site store

- **GIVEN** a dump fetched from the off-site store and decrypted
- **WHEN** it is given to the restore entry point
- **THEN** it restores as any other dump does

#### Scenario: A dump that carries the reader's grants

- **GIVEN** a full dump of a database at head, whose grants and default privileges name `itgraph_reader`
- **WHEN** it is restored into a test environment deployed at the same release
- **THEN** it loads whole, every table's rows match the dump, the read-back passes
- **AND** the reader reads every table of the restored copy, including through the default privileges, and can write none

#### Scenario: A dump older than the reader

- **GIVEN** a full dump of a database at a revision before the reader's
- **WHEN** it is restored
- **THEN** the migration to head grants the reader every table of the restored copy

### Requirement: A Restore Is Checked Against The Dump

After loading, the restore SHALL compare every table's row count with the rows the dump holds, and fail naming the table on any difference, so that a load that read nothing cannot report success. It SHALL then bring the schema to the deployed image's head before neutralising.

#### Scenario: A load that lost rows

- **GIVEN** a dump cut short inside a table's data
- **WHEN** the restore runs
- **THEN** it fails naming the failure, and the database is left empty

#### Scenario: A dump older than the code

- **GIVEN** a dump one revision behind the deployed image
- **WHEN** the restore runs
- **THEN** the schema reaches head before neutralising touches the new columns

### Requirement: A Restored Copy Acts On Nobody

After a restore, the copy SHALL cause no message outside the environment's own chat and no request to Telegram, YouTube, the summaries' provider or B2. Before the bot starts, every undelivered alert, weekly list, second wind entry and rising offer of either platform, and every open day summary marker, SHALL be marked delivered, and the read-back SHALL fail if one remains.

#### Scenario: An undelivered alert in the dump

- **GIVEN** a dump holding an alert not delivered
- **WHEN** the restore finishes and the bot starts
- **THEN** no message about that alert is sent

#### Scenario: An undelivered weekly list in the dump

- **GIVEN** a dump holding a weekly list computed and not delivered, one of its entries sent and the rest not
- **WHEN** the restore finishes and the bot starts
- **THEN** no message of that list is sent, and the list and every entry are marked delivered

#### Scenario: An undelivered Telegram list in the dump

- **GIVEN** a dump holding a Telegram weekly list computed and not delivered
- **WHEN** the restore finishes and the bot starts
- **THEN** no message of that list is sent, and the list and every entry are marked delivered

#### Scenario: A weekly list left undelivered fails the read-back

- **GIVEN** a restored copy still holding an undelivered weekly list or entry of either platform
- **WHEN** the read-back runs
- **THEN** it fails, naming undelivered weekly lists

#### Scenario: An undelivered second wind entry in the dump

- **GIVEN** a dump holding a list of either platform with second wind entries not delivered
- **WHEN** the restore finishes and the bot starts
- **THEN** no message of them is sent, and each is marked delivered
- **AND** the read-back fails while one remains undelivered

#### Scenario: An undelivered rising offer in the dump

- **GIVEN** a dump holding a day's selection computed at 11:00 and not yet sent
- **WHEN** the restore finishes and the bot starts
- **THEN** no card of it is sent, and each offer is marked delivered
- **AND** the read-back fails while one remains undelivered

#### Scenario: An undelivered YouTube offer in the dump

- **GIVEN** a dump holding a YouTube offer computed and not yet sent
- **WHEN** the restore finishes and the bot starts
- **THEN** no card of it is sent, and the offer is marked delivered
- **AND** the read-back fails while it remains undelivered

#### Scenario: A day summary marker left open fails the read-back

- **GIVEN** a dump holding a day summary marker whose day was never sent
- **WHEN** the restore finishes and the bot starts
- **THEN** the marker is closed as sent, and no summary of that day goes out
- **AND** the read-back fails while one remains open

#### Scenario: No collection and no YouTube work

- **WHEN** the restore finishes
- **THEN** the collector is at zero replicas, no YouTube job exists, and the backup makes no upload

#### Scenario: No summaries request

- **WHEN** the restore finishes
- **THEN** no summaries job exists, and nothing reaches the summaries' provider

#### Scenario: A second restore

- **GIVEN** a dump taken of an already neutralised copy
- **WHEN** it is restored
- **THEN** the restore succeeds and the copy holds the same as the first

### Requirement: A Restored Copy Clears Alert Message Ids And Open Decisions

Before the bot starts after a restore, every recorded id of a message that carried an alert or an affiliation card SHALL be cleared so no button is put under a message of another chat, no summary is written into one and no card of another chat is edited, and every rising offer decision and every affiliation offer decision — of either platform or across them — not yet applied SHALL be closed unapplied. The restore's read-back SHALL fail if any remains.

#### Scenario: A recorded message id in the dump

- **GIVEN** a dump holding alerts with the ids of the messages that carried them
- **WHEN** the restore finishes and the bot starts
- **THEN** no top-comments button is put under a message for them, and no summary is written into one
- **AND** the read-back fails while such an id remains

#### Scenario: A decision not yet applied in the dump

- **GIVEN** a dump holding a seed decided on a card and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** the channel's review in the copy is unchanged, and the decision is closed as not applied
- **AND** the read-back fails while one remains unapplied

#### Scenario: The message id of an affiliation card in the dump

- **GIVEN** a dump holding affiliation cards with the ids of the messages that carried them
- **WHEN** the restore finishes and the bot starts
- **THEN** no card of another chat is edited for them
- **AND** the read-back fails while such an id remains

#### Scenario: A pair's decision not yet applied in the dump

- **GIVEN** a dump holding a pair confirmed on a card and not yet applied, and a candidate's review decided and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** no family is recorded in the copy, the channel's review in it is unchanged, and both decisions are closed as not applied
- **AND** the read-back fails while one remains unapplied

#### Scenario: A pair across the platforms in the dump

- **GIVEN** a dump holding a pair across the platforms confirmed on a card and not yet applied, its YouTube channel outside the inventory, and that channel's review decided and not yet applied
- **WHEN** the restore finishes and the detection pass runs on the copy
- **THEN** no record is created and no family is recorded in the copy, and both decisions are closed as not applied
- **AND** the read-back fails while one remains unapplied

### Requirement: A Restored Copy Names Nobody

After a restore, the copy SHALL hold nothing that names a person anywhere in a message's, a comment's or a channel's payload, on either platform (personal-data, "What Names A Person"), no trace of which channels came from the operator's own subscriptions, and no note the operator wrote. The restore SHALL read this back on the real rows, by type and not by path, and fail if any remains.

#### Scenario: Person fields in payloads

- **GIVEN** a dump of the revision before people were cleared, with seeded messages naming people in every way the rule names, paid reactors and commenters among them, and a channel among each
- **WHEN** the restore finishes
- **THEN** no payload names a person
- **AND** the channels among the commenters and the reactors, a forward from a channel, the message's text and its counters are unchanged

#### Scenario: A person in a dump at head

- **GIVEN** a dump of the current revision in which a payload names a person, at a path no earlier rule named
- **WHEN** the restore reads back
- **THEN** it fails, naming what it found, and the database is left empty

#### Scenario: An author in a stored comment

- **GIVEN** a dump of the current revision in which a stored comment, of either platform, names its author
- **WHEN** the restore reads back
- **THEN** it fails, naming the comment table and how many rows it found
- **AND** the database is left empty

#### Scenario: The operator's subscriptions

- **GIVEN** seeded channels from the operator's own subscriptions, a seed and a rejected one among them
- **WHEN** the restore finishes
- **THEN** the seed remains, under another source, and the rejected one is gone
- **AND** no row says `own_subscriptions`

#### Scenario: The operator's notes

- **GIVEN** seeded channels of both platforms with notes, and a decision on a pair of channels with a note
- **WHEN** the restore finishes
- **THEN** no note remains, and every label and decision does

#### Scenario: A table that gains a note

- **WHEN** a column holding a note is added to any table
- **THEN** the test suite fails until the restore clears it and reads it back

#### Scenario: Each statement is needed

- **WHEN** any one neutralising statement is removed in the test suite
- **THEN** the read-back fails

#### Scenario: A failure before neutralising has finished

- **GIVEN** a restore that fails after the data was loaded and before neutralising finished
- **WHEN** it ends
- **THEN** the database is dropped and recreated empty, and the run says so

#### Scenario: Old values off the table's files

- **WHEN** the restore finishes
- **THEN** every table has been rewritten on disk, those a deletion cascaded into included, so their files no longer hold the old rows

### Requirement: The Service Is Tried On The Restored Data

A restore SHALL end with real writes through the running service, under its read-only root: a baseline refresh of each platform, a full dump, and an alert delivered through the environment's own bot to each destination the environment configures; and with each platform's weekly list computed on the copy without writing. Each SHALL be read back, by rows or by the pass's exit, and a restore that cannot prove one SHALL say which.

#### Scenario: The baseline refresh

- **WHEN** the restore runs a baseline refresh on the restored data
- **THEN** a new completed baseline run is in the database

#### Scenario: The YouTube baseline refresh

- **WHEN** the restore runs a YouTube baseline refresh on the restored data
- **THEN** a new completed YouTube baseline run is in the database
- **AND** no request has left the cluster

#### Scenario: The weekly list on the copy

- **WHEN** the restore runs the weekly list's pass with `--preview` on the restored data
- **THEN** it exits zero, no weekly list is written, and the report says the weekly list was computed

#### Scenario: Telegram's weekly list on the copy

- **WHEN** the restore runs Telegram's weekly pass with `--preview` on the restored data
- **THEN** it exits zero, no Telegram weekly list is written, and the report says Telegram's weekly list was computed

#### Scenario: A dump of the copy

- **WHEN** the restore runs a full dump
- **THEN** a new verified dump is on the environment's backups volume

#### Scenario: A delivered alert

- **GIVEN** a moment outside quiet hours, from which they do not begin before the trials' wait would end
- **WHEN** the restore raises a synthetic alert on a restored post
- **THEN** the bot delivers it to the environment's chat's Telegram topic, and its delivery is recorded

#### Scenario: A delivered YouTube alert per topic

- **GIVEN** a moment outside the topics' quiet hours, from which they do not begin before the trials' wait would end
- **WHEN** the restore raises a synthetic YouTube alert on a synthetic video of a restored English seed, and one of a restored Russian seed
- **THEN** the bot delivers each to its topic of the environment's chat, and each delivery and route is recorded
- **AND** the synthetic videos, their readings and their alerts are gone once the restore ends

#### Scenario: No YouTube chat in the environment

- **GIVEN** an environment that configures no alert chat
- **WHEN** the restore reaches the alerts
- **THEN** it raises no alert of either platform, and the report says delivery was not configured

#### Scenario: Inside quiet hours

- **GIVEN** a moment inside a destination's quiet hours
- **WHEN** the restore reaches that destination's alert
- **THEN** the alert is not sent, and the report says it could not be proven

#### Scenario: Quiet hours that would begin during the wait

- **GIVEN** a moment outside quiet hours, from which they would begin before the trials' wait ends — Telegram's, and the topics' alike
- **WHEN** the restore reaches the alerts
- **THEN** it raises no alert of either platform, and the report says each could not be proven and when quiet hours begin

#### Scenario: Quiet hours past midnight

- **GIVEN** quiet hours that start later in the day than they end, and a moment after their start or before their end
- **WHEN** the restore reaches the alerts
- **THEN** it raises no alert, and the report says it could not be proven

#### Scenario: Quiet hours with equal bounds

- **GIVEN** quiet hours whose start and end are the same hour, and a moment at that hour
- **WHEN** the restore reaches the alerts
- **THEN** it raises them and waits for their delivery, as at any other moment: equal bounds are no quiet hours

### Requirement: A Stale Copy Does Not Fail The Passes

Scheduled passes on a copy that receives no new data SHALL exit zero, however old its newest row, so that a test environment stays quiet between restores.

#### Scenario: A copy weeks old

- **GIVEN** a restored copy whose newest message is 60 days old
- **WHEN** detection, baselines and the backup run
- **THEN** each exits zero

#### Scenario: A copy with no recent YouTube reading

- **GIVEN** a restored copy whose newest YouTube reading is 60 days old
- **WHEN** the YouTube baseline refresh and scoring pass run
- **THEN** each exits zero, and the scoring pass raises nothing

#### Scenario: The weekly list on a stale copy

- **GIVEN** a restored copy whose newest YouTube reading is 60 days old
- **WHEN** the weekly list's pass runs
- **THEN** it exits zero, and each language's list is empty, with no video scored

#### Scenario: Telegram's weekly list on a stale copy

- **GIVEN** a restored copy whose newest Telegram reading is 60 days old
- **WHEN** Telegram's weekly pass runs
- **THEN** it exits zero, and its list is empty, with no post scored

### Requirement: Inventory And Full Dumps Are Copied Off-Site

The system SHALL copy every inventory and full dump that passed its read-back to an off-site store, a full dump taken by hand included. A dump taken before a migration SHALL NOT be copied: it stays on the host. A dump that failed its read-back SHALL NOT be copied. The copy is the same dump.

#### Scenario: A scheduled dump is copied

- **WHEN** a scheduled backup takes and verifies a dump
- **THEN** the same run copies it off-site

#### Scenario: A full dump taken by hand is copied

- **WHEN** a full dump is taken by hand
- **THEN** it is copied off-site no later than the next scheduled backup run

#### Scenario: The pre-migration dump stays on the host

- **GIVEN** a migration that took its dump first
- **WHEN** the next scheduled backup run ends
- **THEN** nothing was uploaded for that dump, and the store holds no copy of it

#### Scenario: A dump that failed its read-back stays home

- **WHEN** a dump fails `pg_restore --list`
- **THEN** nothing is uploaded for it

#### Scenario: A failed upload is caught up

- **GIVEN** a verified inventory or full dump whose upload failed
- **WHEN** the next backup run starts
- **THEN** that dump is uploaded before the run reports success

#### Scenario: A busy store is asked again

- **WHEN** the store answers an upload with a transient failure — busy, timed out, rate-limited, or a dropped connection
- **THEN** the upload is tried again at a new upload URL after a growing pause, a bounded number of times
- **AND** a refusal that is not transient, such as the spending cap, is not tried again

#### Scenario: A failed upload is a failed run

- **WHEN** an upload fails
- **THEN** the backup run exits non-zero and says which dump was not copied
- **AND** the local dump and its pruning are unaffected

### Requirement: A Migration's Dump Is A Tier Of Its Own

Before a migration, the system SHALL take its dump of the whole database into a tier of its own, apart from full dumps, with its own place and name on the backups storage and its own pointer to its newest verified dump. A pre-migration dump SHALL NOT count toward the full dumps' schedule, retention or pointer, and full dumps SHALL NOT count toward its own.

#### Scenario: Migrations do not hold back the weekly dump

- **GIVEN** a newest full dump seven days old
- **AND** a migration's dump taken on each day since
- **WHEN** a scheduled backup runs
- **THEN** a full dump is taken
- **AND** it is copied off-site

#### Scenario: Its own pointer

- **GIVEN** a pointer to the newest verified full dump
- **WHEN** a migration takes its dump first
- **THEN** the pre-migration pointer names that dump
- **AND** the full dumps' pointer names the same dump as before

#### Scenario: A full dump leaves the pre-migration pointer alone

- **GIVEN** a pointer to the newest verified pre-migration dump
- **WHEN** a full dump is taken
- **THEN** the pre-migration pointer names the same dump as before

#### Scenario: Read back like every dump

- **WHEN** a migration takes its dump first
- **THEN** the dump is read back with `pg_restore --list` before it counts, and before its pointer moves

### Requirement: Pre-Migration Dumps Are Kept By Count

The system SHALL keep the five newest pre-migration dumps whatever their age, and SHALL prune an older one only after a new pre-migration dump has been taken and verified. Pruning them SHALL touch no other dump.

#### Scenario: A sixth migration

- **GIVEN** five pre-migration dumps
- **WHEN** a migration takes a sixth
- **THEN** the oldest pre-migration dump is removed
- **AND** no full or inventory dump is removed

#### Scenario: Old ones stay while no migration comes

- **GIVEN** five pre-migration dumps, the newest of them 90 days old
- **WHEN** scheduled backups run
- **THEN** all five remain

#### Scenario: A failed dump prunes nothing

- **GIVEN** five pre-migration dumps
- **WHEN** a migration's dump fails its read-back
- **THEN** all five remain, and the migration does not run

### Requirement: A Restored Copy Sends No Radar Alert And Holds No Subscriber

Before the bot starts after a restore, every copy of a radar alert not delivered SHALL be closed unsent, every recorded id of a message that carried one SHALL be cleared, and no subscriber SHALL remain — so that no copy is sent, no button is put under a message of another chat, and no start given in production is a start in the copy. The read-back SHALL fail while any remains.

#### Scenario: An undelivered copy in the dump

- **GIVEN** a dump holding a radar alert passed in production, its copy to a subscriber not delivered
- **WHEN** the restore finishes and the bot starts
- **THEN** no message about it is sent, and the copy is closed unsent
- **AND** the read-back fails while one remains undelivered

#### Scenario: A recorded message id in the dump

- **GIVEN** a dump holding a radar alert's copy with the id of the message that carried it
- **WHEN** the restore finishes and the bot starts
- **THEN** no top-comments button is put under a message for it
- **AND** the read-back fails while such an id remains

#### Scenario: A started subscriber in the dump

- **GIVEN** a dump holding a started subscriber
- **WHEN** the restore finishes and the bot starts
- **THEN** the copy holds no subscriber, and the read-back fails while one remains

#### Scenario: A second restore

- **GIVEN** a dump taken of an already neutralised copy
- **WHEN** it is restored
- **THEN** the restore succeeds and the copy holds the same as the first

### Requirement: A Restored Copy Holds No MCP Tokens Or Usage Counters

Before workloads start after a restore, every row in `mcp_tokens` and `mcp_usage_days` SHALL be deleted so that no production Bearer token validates against a restored copy and no production subscriber usage history leaks into it. `readback.sql` SHALL fail while any row remains in either table.

#### Scenario: Tokens and usage rows in a dump are wiped on restore

- **GIVEN** a full dump containing rows in `mcp_tokens` and `mcp_usage_days`
- **WHEN** the restore finishes and `neutralise.sql` and `readback.sql` run
- **THEN** both tables are empty and `readback.sql` succeeds

#### Scenario: Read-back catches unneutralised MCP tokens or usage

- **GIVEN** a restored copy where the deletion of `mcp_tokens` or `mcp_usage_days` is skipped
- **WHEN** `readback.sql` runs
- **THEN** it fails naming the remaining MCP tokens or usage rows
