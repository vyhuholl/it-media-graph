# youtube-api-access Specification

## Purpose
Every request to the YouTube Data API is authenticated by one key and paid for from one daily quota. This capability owns both: how a request is made, and how the quota is booked, shared between commands, and stopped when it runs out.

## Requirements

### Requirement: API Key Authentication

The system SHALL authenticate every YouTube Data API request with the configured API key, sent in a request header. The key MUST NOT appear in a request URL, a log record, or an error message.

#### Scenario: The key travels in a header

- **WHEN** a YouTube command makes a request
- **THEN** the request carries the key in the `x-goog-api-key` header
- **AND** the request URL does not contain the key

#### Scenario: The key never reaches the log

- **GIVEN** logging at debug level
- **WHEN** a request succeeds, fails, or is retried
- **THEN** no log record contains the key

#### Scenario: A missing key stops YouTube commands before any request

- **GIVEN** no API key configured, or an empty one
- **WHEN** a YouTube command that makes requests runs
- **THEN** it exits with a non-zero status before making any request
- **AND** the error names the setting to fill in

#### Scenario: A missing key does not affect anything else

- **GIVEN** no API key configured
- **WHEN** a Telegram command, the alert bot, or a YouTube command that makes no request runs
- **THEN** it runs as it would with the key present

### Requirement: Outbound Route

The system SHALL connect to the YouTube Data API directly. The MTProto proxy configured for Telegram MUST NOT be used for Data API requests, and its absence or failure MUST NOT affect them. The proxy configured for subtitles MUST NOT be used by a Data API request either, and its absence or failure MUST NOT affect a Data API command.

#### Scenario: The MTProto proxy is not used

- **GIVEN** a configured MTProto proxy
- **WHEN** a YouTube command calls the Data API
- **THEN** the request does not go through that proxy

#### Scenario: The subtitles' proxy is not used

- **GIVEN** a proxy configured for the subtitles
- **WHEN** a YouTube command calls the Data API
- **THEN** the request does not go through that proxy, and leaves from the host's own address

#### Scenario: The subtitles' proxy is down

- **GIVEN** a proxy configured for the subtitles whose exit cannot be reached
- **WHEN** a YouTube command calls the Data API
- **THEN** the command runs as it would with no such proxy configured

### Requirement: Quota Day

The system SHALL account quota per quota day: the calendar date in the `America/Los_Angeles` time zone, which is when YouTube resets the daily quota. A quota day SHALL be 23 or 25 hours long when Pacific time changes to or from daylight saving.

#### Scenario: Spending is counted against the Pacific date

- **WHEN** units are booked at 06:59 UTC on a day in summer
- **THEN** they count towards the previous Pacific date
- **AND** units booked at 07:00 UTC count towards the next one

#### Scenario: The day that leaves daylight saving is 25 hours long

- **WHEN** units are booked at 07:30 UTC on 2 November 2026
- **THEN** they count towards 1 November 2026
- **AND** the reset after that day is reported as 08:00 UTC on 2 November 2026

### Requirement: Units Are Booked Before a Request

The system SHALL book a request's quota cost before sending it, and MUST NOT send a request whose units cannot be booked. Booked units SHALL never be returned, whatever the request's outcome.

#### Scenario: A request that fits is booked, then sent

- **GIVEN** a pool with units remaining for the day
- **WHEN** a command makes a one-unit request
- **THEN** the pool's spending for the day rises by one before the request is sent

#### Scenario: A request that does not fit is not sent

- **GIVEN** a pool whose remaining units are fewer than a request costs
- **WHEN** a command attempts that request
- **THEN** no request is sent
- **AND** the command stops, reporting that the pool is spent and when the next quota day begins

#### Scenario: A failed request still costs its units

- **WHEN** a booked request is answered with an error, is not found, or times out
- **THEN** its units remain counted

### Requirement: Spending Caps

The system SHALL cap each pool's daily spending. The general pool's cap SHALL be the daily quota less a safety margin and less every share reserved for another pool. The search pool's cap SHALL be the search bucket's daily calls less the same margin. The defaults SHALL be a daily quota of 10,000 units, a search bucket of 100 calls and a margin of 10%.

#### Scenario: The general cap leaves the margin and the reserve unspent

- **GIVEN** a daily quota of 10,000 units, a 10% margin and 3,000 units reserved for the poll loop
- **WHEN** the commands of this capability spend for a day
- **THEN** together they spend at most 6,000 units that day

#### Scenario: The search cap leaves the margin unspent

- **GIVEN** a search bucket of 100 calls and a 10% margin
- **WHEN** searches spend for a day
- **THEN** they spend at most 90 calls that day
- **AND** the general cap is unchanged by them

#### Scenario: Caps that leave nothing to spend are refused

- **GIVEN** a margin and reserves that together reach the daily quota
- **WHEN** settings are loaded
- **THEN** loading fails with an error naming the settings involved

### Requirement: Reserved Share

The system SHALL hold a configurable share of the daily quota for the YouTube poll loop. No command other than the poll loop MAY spend from it, including when the poll loop is not running. The poll loop SHALL book every request against that share alone and MUST NOT spend from the general pool, including when its share is spent.

#### Scenario: Other commands cannot reach the reserve

- **GIVEN** a reserved share for the poll loop
- **AND** a general pool that is spent for the day
- **WHEN** an import or a refresh attempts a request
- **THEN** no request is sent, although the reserve is untouched

#### Scenario: The poll loop spends its own share

- **WHEN** the poll loop makes a request
- **THEN** its units are booked against the poll loop's share
- **AND** the general pool's spending for the day is unchanged

#### Scenario: The poll loop cannot reach the general pool

- **GIVEN** a poll loop share that is spent for the day
- **AND** a general pool with units remaining
- **WHEN** the poll loop attempts a request
- **THEN** no request is sent

#### Scenario: Both pools are reported

- **WHEN** the quota report runs
- **THEN** it shows the general pool and the poll loop's share, each against its own cap

### Requirement: Concurrent Spending

The system SHALL keep each pool within its cap when several processes book units at the same moment.

#### Scenario: Two processes race for the last units

- **GIVEN** a pool with one unit remaining
- **WHEN** two processes each book one unit at the same time
- **THEN** exactly one booking succeeds
- **AND** only that process sends its request

### Requirement: Quota Exhaustion

The system SHALL treat a `quotaExceeded` response as the end of the quota day for the bucket the request was charged to: the search bucket for `search.list`, the main bucket for every other method. It MUST NOT retry the request, and every command spending from that bucket SHALL refuse to start until the next quota day begins.

#### Scenario: Exhaustion stops the running command

- **WHEN** a request is answered with `quotaExceeded`
- **THEN** the command stops without retrying
- **AND** what it completed before the answer is kept and reported
- **AND** the exhaustion is recorded against the quota day and the bucket

#### Scenario: Exhaustion stops every later command until the reset

- **GIVEN** exhaustion of the main bucket recorded for the current quota day
- **WHEN** any YouTube command spending from the main bucket starts
- **THEN** it exits without making a request
- **AND** it reports the moment of the next reset in UTC and in local time

#### Scenario: The next quota day starts clean

- **GIVEN** exhaustion recorded for the previous quota day
- **WHEN** a YouTube command starts after the reset
- **THEN** it proceeds

#### Scenario: Exhaustion is not mistaken for a pool's own cap

- **GIVEN** a general pool with units remaining by its own count
- **WHEN** YouTube answers a request of the main bucket with `quotaExceeded`
- **THEN** the exhaustion stops the general pool and the poll loop's share alike

#### Scenario: A spent search bucket leaves the poll loop running

- **GIVEN** a search answered with `quotaExceeded`
- **WHEN** the poll loop, a refresh or a lookup starts the same quota day
- **THEN** it proceeds
- **AND** the next search that day exits without making a request

#### Scenario: A spent main bucket leaves search running

- **GIVEN** exhaustion of the main bucket recorded for the current quota day
- **WHEN** a search starts
- **THEN** it proceeds within the search pool

### Requirement: Transient Failures

The system SHALL retry a request answered with a server error or a rate-limit response, and a request that gets no answer — a timeout or a broken connection — a bounded number of times, waiting longer before each attempt, and SHALL book units for every attempt. When the attempts are used up the command SHALL stop, keeping and reporting what it completed.

#### Scenario: A server error is retried

- **WHEN** a request is answered with a 5xx status and the next attempt succeeds
- **THEN** the command continues
- **AND** both attempts are counted against the quota

#### Scenario: A request that gets no answer is asked again

- **WHEN** a request gets no answer — it times out or the connection breaks — and the next attempt is answered
- **THEN** the command continues
- **AND** both attempts are counted against the quota
- **AND** the journal shows the first with its units and an unknown outcome, and the next with its own

#### Scenario: Persistent failure stops the command

- **WHEN** every attempt at a request fails with a 5xx status
- **THEN** the command exits with a non-zero status
- **AND** what it completed before is kept

#### Scenario: A request that is never answered stops the command

- **WHEN** every attempt at a request gets no answer
- **THEN** the command exits with a non-zero status
- **AND** what it completed before is kept
- **AND** the journal shows each attempt with its units and an unknown outcome

#### Scenario: A client error is not retried

- **WHEN** a request is answered with a 4xx status other than not-found or a rate limit
- **THEN** it is not retried
- **AND** the command exits with a non-zero status, reporting the status and the reason YouTube gave

### Requirement: Request Journal

The system SHALL record every booked request with the command that made it, the API method, its units, the quota day and pool, and its outcome. A request whose outcome was never learned — the process died or the connection broke — SHALL be recorded as of unknown outcome, not as a success or a failure.

#### Scenario: A request is attributed to its command

- **WHEN** an import makes a request
- **THEN** the journal records it against the import command, with the method and its units

#### Scenario: A killed process leaves an honest record

- **GIVEN** a process killed after booking a request and before its response arrived
- **WHEN** the journal is read
- **THEN** that request appears with its units and an unknown outcome

### Requirement: Quota Report

The system SHALL provide `itgraph yt quota`, reporting the current quota day's spending per pool against its cap, whether each bucket is exhausted for the day, the moment of the next reset in UTC and in local time, and the day's spending by command and method. It makes no request.

#### Scenario: Today's position is reported

- **WHEN** the command runs
- **THEN** it reports units spent and remaining per pool, the search pool included
- **AND** the next reset in UTC and in local time
- **AND** units spent per command and method for the day

#### Scenario: Exhaustion is reported per bucket

- **GIVEN** the search bucket exhausted today and the main bucket not
- **WHEN** the command runs
- **THEN** it says the search bucket is exhausted and the main bucket is not

#### Scenario: Reporting costs nothing

- **WHEN** the command runs
- **THEN** no request to YouTube is made

### Requirement: Requests Read Only Declared Fields

Every request SHALL name the resource parts and the fields within them that it reads, and those SHALL be no more than the privacy policy published with the project lists as read from YouTube, together with the token a listing needs to reach its next page. Data a request did not ask for MUST NOT be stored.

#### Scenario: A channel request asks for the declared fields only

- **WHEN** a YouTube command asks for channels' data — an import, a refresh or the poll loop
- **THEN** the request names the channel id, title, handle, description, declared country and language, the public subscriber, video and view counts, and the uploads playlist id
- **AND** no branding, status or topic data

#### Scenario: A video request asks for the declared fields only

- **WHEN** the poll loop asks for videos
- **THEN** the request names the video id, its channel id, title, description, publication time, duration, broadcast state and times, and the view, like and comment counts
- **AND** no tags, thumbnails, category or localizations

#### Scenario: An uploads listing asks for ids and dates only

- **WHEN** the poll loop lists a channel's uploads
- **THEN** the request names each item's video id and publication time and nothing else

#### Scenario: A walk's listing pages through the uploads

- **WHEN** the history walk lists a channel's uploads
- **THEN** the request names each item's video id and publication time and the token for the next page
- **AND** no total count of the playlist's items

#### Scenario: A past upload is asked for as the poll loop asks

- **WHEN** the history walk stores a past upload, or the refresh fetches a past upload's data again
- **THEN** the request names the video's fields as the poll loop's does, counts included

#### Scenario: A late reading asks for the counts alone

- **WHEN** the refresh takes late readings of past uploads
- **THEN** the request names each video's id and its view, like and comment counts
- **AND** no title, description, channel id, publication time, duration or broadcast data

#### Scenario: A linked video is asked for its channel only

- **WHEN** a lookup asks for linked videos
- **THEN** the request names each video's id and its channel's id
- **AND** no title, description, publication time, duration, broadcast data or counts

#### Scenario: A linked handle or legacy name is asked for the channel id only

- **WHEN** a lookup asks for the channel behind a handle or a legacy name
- **THEN** the request names the channel's id and nothing else

#### Scenario: Channel sections are asked for their channel ids only

- **WHEN** the refresh asks for a seed's channel sections
- **THEN** the request names the channel ids each section lists and nothing else
- **AND** no section type, title, playlist or position

#### Scenario: A search reads each result's channel id only

- **WHEN** a search is made
- **THEN** the request names each result's channel id and the token for the next page
- **AND** no title, description, thumbnail, channel title, publication time or video id

#### Scenario: Channel data stored before this rule is trimmed

- **GIVEN** channel data stored with branding, status or topic data in it
- **WHEN** the schema is migrated to the version carrying this rule
- **THEN** the stored channel data holds only the declared fields

### Requirement: Search Pool

The system SHALL book every `search.list` request against a pool of its own, and no other request against it. A search MUST NOT spend from the general pool or the poll loop's share, and no other command MAY spend from the search pool, including when its own pool is spent.

#### Scenario: A search spends its own pool

- **WHEN** a search makes a request
- **THEN** its unit is booked against the search pool
- **AND** the general pool's and the poll loop's spending for the day are unchanged

#### Scenario: A spent search pool does not reach the general pool

- **GIVEN** a search pool spent for the day and a general pool with units left
- **WHEN** a search attempts a request
- **THEN** no request is sent

### Requirement: Urgent Comment Fetches Book Under Comments Command In General Pool

YouTube `commentThreads.list` requests made by `itgraph yt comments --fetch` or in-process urgent comment enrichment SHALL book units before sending against the general pool under the `comments` command, honor daily `youtube_comments_daily_units` bypasses while respecting general pool caps and main-bucket exhaustion, and appear under `comments` in `itgraph yt quota`.

#### Scenario: Quota report attributes urgent comment read

- **WHEN** `itgraph yt comments --fetch <id>` makes a `commentThreads.list` request and `itgraph yt quota` runs afterward
- **THEN** one unit is reported under the general pool against command `comments` and method `commentThreads.list`

#### Scenario: General pool spent stops urgent comment fetch

- **GIVEN** the general pool has zero remaining units while the poll loop reserve still has units
- **WHEN** `itgraph yt comments --fetch <id>` runs
- **THEN** no request is sent and the poll loop's reserve is untouched
