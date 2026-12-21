# alert-delivery Specification

## Purpose
How an alert reaches the operator: raised once, claimed, sent through the bot and confirmed, held through quiet hours and the daily cap rather than dropped, worded by its kind, and accounted for in the bot's own report. The bot reaches the chats it is configured for — the alert chat and its listed subscribers — and in any other private chat answers onboarding and search alone, as `bot-subscriptions` and `bot-search` say; it holds no Telegram session and writes no collection state.

## Requirements

### Requirement: Alerts Are Raised Once Per Post Per Band

The system SHALL raise at most one alert for a given kind, post and threshold band. Re-running a detection pass over unchanged data MUST write nothing, and this SHALL be enforced by the schema rather than by a pass remembering what it has already raised.

#### Scenario: A post crossing a threshold raises one alert

- **GIVEN** a post that has crossed a configured band
- **WHEN** the detection pass runs
- **THEN** one alert is recorded for that kind, post and band

#### Scenario: Re-running raises nothing further

- **GIVEN** an alert already recorded for a post and band
- **WHEN** the pass runs again over unchanged data
- **THEN** no second alert is recorded
- **AND** the existing alert's delivery state is unchanged

#### Scenario: Crossing a higher band is a second alert

- **GIVEN** a post that has already raised an alert at the lower band
- **WHEN** it later crosses a higher configured band
- **THEN** a second alert is recorded for that higher band
- **AND** the first alert is left as it was

#### Scenario: Staying at the same band raises nothing

- **GIVEN** a post that crossed a band and has gained no further reposts
- **WHEN** the pass runs repeatedly
- **THEN** no further alert is recorded for it

#### Scenario: The number of alerts about one post is bounded

- **WHEN** a post crosses every configured band
- **THEN** it has raised exactly as many alerts as there are bands

### Requirement: An Alert Records What It Took To Decide

The system SHALL record, for each alert, the kind, the post, the band crossed, the measured value at the moment it crossed, and when it was raised. A comment alert SHALL also record the comment count and the expectation it was scored against, because the next baseline run would give another expectation. It MUST NOT store a rendered message, and it MUST NOT store a copy of evidence that can be read from the derived tables.

#### Scenario: The deciding measure is preserved

- **WHEN** an alert is raised
- **THEN** the value that crossed the threshold is stored on it
- **AND** that value does not change when the underlying data does

#### Scenario: Evidence is read at rendering time

- **WHEN** an alert is rendered for delivery
- **THEN** the channels and posts it names are read from the derived tables
- **AND** no copy of them was stored on the alert

#### Scenario: An alert names a post that exists

- **WHEN** an alert is raised
- **THEN** the post it refers to is present in the raw layer

#### Scenario: A comment alert keeps its count and expectation

- **WHEN** a comment alert is raised
- **THEN** the count that crossed and the expectation it was scored against are stored on it
- **AND** neither changes when baselines are refreshed

### Requirement: Delivery Is Claimed, Confirmed, And Retried

The system SHALL mark an alert delivered only once it has been sent. An alert whose send fails MUST remain undelivered and be attempted again, and no alert may be delivered twice.

#### Scenario: A delivered alert is not sent again

- **GIVEN** an alert that has been sent
- **WHEN** the bot next looks for work
- **THEN** that alert is not among the alerts to send

#### Scenario: A failed send is retried

- **GIVEN** an alert whose send failed
- **WHEN** the bot next looks for work
- **THEN** the alert is attempted again
- **AND** the failure is recorded against it

#### Scenario: Two senders do not send one alert twice

- **GIVEN** two processes reading the alert queue at once
- **WHEN** both look for work
- **THEN** no alert is claimed by both

#### Scenario: A repeatedly failing alert is reported rather than hidden

- **GIVEN** an alert that has failed to send several times
- **WHEN** the bot's state is asked for
- **THEN** the failing alert is reported

### Requirement: Delivery Rests On The Poll

The system SHALL deliver every undelivered alert by polling for it, on its interval. Nothing in delivery SHALL wait on a message from the pass that raised the alert.

#### Scenario: An alert raised while the bot was down is still delivered

- **GIVEN** an alert raised while the bot was not running
- **WHEN** the bot starts
- **THEN** the alert is delivered

### Requirement: Nothing Is Silently Withheld

The system SHALL bound how many alerts are sent directly to each destination within a period. Alerts beyond that bound MUST be delivered in that destination's summary rather than discarded, and the summary MUST say how many it covers.

#### Scenario: Alerts beyond the cap are held, not dropped

- **GIVEN** the direct cap of a destination for the period has been reached
- **WHEN** a further alert for that destination is raised
- **THEN** it is not sent directly
- **AND** it remains undelivered rather than being marked delivered

#### Scenario: Held alerts are delivered as a summary

- **WHEN** a destination's summary is due
- **THEN** every alert held for it since the last one is included, however many there are
- **AND** the summary states how many alerts it covers

#### Scenario: A summary covering nothing is not sent

- **GIVEN** no alerts were held for a destination
- **WHEN** its summary would be due
- **THEN** no message is sent

#### Scenario: The summary is due at its hour in the operator's zone

- **GIVEN** the summary's hour is 09:00 and the watched zone is Moscow's
- **WHEN** it is 09:30 in Moscow, 06:30 UTC
- **THEN** the summary is due
- **AND** at 08:30 in Moscow it is not, though the hour has passed in UTC

### Requirement: Quiet Hours Hold Rather Than Drop

The system SHALL send no alert directly during its destination's configured quiet window. Alerts raised during it MUST be held for that destination's summary and delivered afterwards, rather than discarded.

#### Scenario: An alert raised at night is not sent at night

- **GIVEN** the current time falls inside the destination's quiet window
- **WHEN** an alert for it is raised
- **THEN** no message is sent

#### Scenario: The night's alerts arrive in the morning

- **WHEN** the quiet window ends
- **THEN** the alerts raised during it are delivered
- **AND** none of them was discarded

#### Scenario: Quiet hours can be switched off

- **GIVEN** a quiet window configured as empty
- **WHEN** an alert is raised at any hour
- **THEN** it is delivered directly

### Requirement: The Bot Reaches Only The Operator

Alerts, digests, day summaries, and weekly lists SHALL go to their configured topics of the alert chat. Manual-review cards, early-access applications, and admin menus SHALL go to `BOT_ADMIN_ID`'s private chat; radar alerts SHALL go to each active, started subscriber's private chat. Any other private chat SHALL receive onboarding, search, and early-access requests alone.

#### Scenario: Alerts go to the configured recipient

- **WHEN** an alert, digest, day summary, or weekly list is delivered
- **THEN** it is sent to the topic configured for its destination in the alert chat and to no other chat

#### Scenario: Manual-review cards and applications go to the admin DM

- **WHEN** a rising offer card, a family card, a candidate review card, or an early-access application is sent
- **THEN** it is sent to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A message from a stranger is ignored

- **GIVEN** a `/status` from a chat that is not `BOT_ADMIN_ID` (including a non-admin member of the alert chat)
- **WHEN** the bot receives it
- **THEN** no command is executed
- **AND** no information about the inventory is sent in reply

#### Scenario: Any topic of a configured chat

- **GIVEN** `/status` sent by `BOT_ADMIN_ID` in the General topic of the alert chat
- **WHEN** the bot receives it
- **THEN** it is answered in that topic

#### Scenario: A listed private chat is answered

- **GIVEN** a press on `🔎 Похожее` or `👄 Топ комментариев` in an active subscriber's private chat
- **WHEN** the bot receives it
- **THEN** it is answered in that chat

#### Scenario: A stranger's search is answered

- **GIVEN** a stranger in search mode
- **WHEN** they send a query
- **THEN** the results are sent in reply, and nothing else about the inventory

### Requirement: The Bot Cannot Write Collection State

Enforced by database permissions rather than convention, the bot MUST NOT modify either platform's channel inventory, raw layer, comments, snapshots, derived edges, collection progress, or YouTube data, nor alter alert definitions, weekly list contents, second wind entries, or rising offer identities, nor apply offer decisions.

#### Scenario: The bot's credentials cannot write collection tables

- **WHEN** the bot attempts to write to the inventory of either platform, the raw layer, the comments read of either platform, the snapshots, the derived edges, or YouTube's payloads and readings
- **THEN** the database refuses it

#### Scenario: The bot cannot write a comment

- **WHEN** the bot attempts to write to the comments read of either platform or to their schedule
- **THEN** the database refuses it

#### Scenario: The bot cannot raise or rewrite a YouTube alert

- **WHEN** the bot attempts to insert a YouTube alert, or to change the video, the reading, the kind or the score of one
- **THEN** the database refuses it

#### Scenario: The bot cannot write a list

- **WHEN** the bot attempts to insert a weekly list or an entry of either platform, or to change an entry's rank, channel, post or video, reading, signal, count or score
- **THEN** the database refuses it

#### Scenario: The bot cannot write a second wind entry

- **WHEN** the bot attempts to insert a second wind entry of either platform, or to change its rank, channel, post or video, readings, acceleration or share
- **THEN** the database refuses it

#### Scenario: The bot cannot write an offer or apply a decision

- **WHEN** the bot attempts to insert a rising offer of either platform or a day's selection, to change an offer's channel, rank or numbers, to mark a decision applied, or to change a channel's status, kind, language or reason in either inventory
- **THEN** the database refuses it

### Requirement: The Bot Writes Only Delivery State And Offer Decisions

The bot's database writes SHALL stay confined to delivery state (alerts, radar alerts, weekly lists, second wind entries, rising and affiliation offers, daily summary markers), rising and affiliation offer decisions, subscriber lifecycle and notification state (`bot_subscribers`), known private-chat ID/username mappings (`bot_known_chats`), and trial-search usage counts/early-access markers (`bot_search_trials`) — never query text or collection tables.

#### Scenario: The bot can record what it is for

- **WHEN** the bot marks an alert of either queue delivered, held, failed or excluded, records the message that carried it and the moment the top-comments button was put under it, and, for a YouTube alert, the moment its summary was written in
- **THEN** the write succeeds

#### Scenario: The bot records a day as summarized

- **WHEN** the bot records that a destination's daily summary of a day has been sent
- **THEN** the write succeeds, and the day and the destination alone are written

#### Scenario: The bot records a list's delivery

- **WHEN** the bot marks a weekly list of either platform, its entries or its second wind entries delivered, or counts a failed attempt on a list
- **THEN** the write succeeds

#### Scenario: The bot records an offer's delivery and its decision

- **WHEN** the bot marks a rising offer of either platform delivered, counts a failed attempt on it, or records its decision, kind, language or reason and when it was decided
- **THEN** the write succeeds

#### Scenario: The bot records an affiliation card's delivery and its decisions

- **WHEN** the bot marks a pair's card or a candidate's card of either platform sent, counts a failed attempt, records a card as having lost its question, or records the decision taken on either
- **THEN** the write succeeds

#### Scenario: The bot records a start and a radar alert's delivery

- **WHEN** the bot records a subscriber's start or stop, counts a failed attempt on a radar alert's copy, and marks that copy delivered or closed with the message that carried it and the moment its button was put
- **THEN** the write succeeds

#### Scenario: The bot manages subscribers and known chats

- **WHEN** the bot records a private chat in `bot_known_chats`, or creates, updates, expires, revokes, or marks notifications on `bot_subscribers`
- **THEN** the write succeeds

#### Scenario: The bot resets non-subscriber trial counts

- **WHEN** the admin confirms resetting trial queries
- **THEN** the bot updates `bot_search_trials.used` to `0` for non-subscribers without deleting rows or touching `access_requested_at`

#### Scenario: The bot cannot rewrite a verdict

- **WHEN** the bot attempts to change a radar candidate's verdict, likeness or families, or to add a copy of a radar alert
- **THEN** the database refuses it

#### Scenario: The bot records trial search usage and early-access markers

- **WHEN** a non-subscriber completes a non-empty search or requests early access
- **THEN** the bot may update that hashed chat's trial-search count or early-access marker, storing no chat id, no `@username` and no query's text in `bot_search_trials`

#### Scenario: The bot still cannot change inventory or scores

- **WHEN** the bot attempts to insert a rising offer, alter channel status/kind/language, raise alerts, or edit embeddings
- **THEN** the database refuses it

### Requirement: The Bot Holds No Telegram Session

The system SHALL run the bot without a Telethon session. It MUST NOT acquire the session lease, so that it can run while collection is running.

#### Scenario: The bot runs alongside the collector

- **GIVEN** a collection command holding the session lease
- **WHEN** the bot is started
- **THEN** it runs

#### Scenario: The bot does not block collection

- **GIVEN** a running bot
- **WHEN** a collection command is started
- **THEN** it acquires the session lease and proceeds

### Requirement: An Alert Says What Happened And When

The system SHALL identify, in each delivered alert, the post it is about, the channel that published it, how old the post is, and what crossed the threshold — worded according to the kind of alert it is.

Only the wording reads the kind: claiming, the daily cap, quiet hours, the digest and the retry never inspect it. A kind is a claim about what the message should say, and one wording would deliver a view spike as several sources reposting.

#### Scenario: The alert links to the post

- **WHEN** an alert is delivered for a post whose channel has a username
- **THEN** the message carries a link to that post

#### Scenario: The alert states the post's age

- **WHEN** an alert is delivered
- **THEN** the message says how long ago the post was published

#### Scenario: One alert per post, not one per reposter

- **GIVEN** a post carried by several channels
- **WHEN** the cascade alert is delivered
- **THEN** one message describes the post and the channels that carried it

#### Scenario: A spike says which metric it is about

- **GIVEN** an alert raised because a post's views, reactions or forwards passed the threshold
- **WHEN** it is delivered
- **THEN** the message names that metric and how far past normal the post went
- **AND** it is not worded as though the post had been reposted

#### Scenario: A comment alert states the count

- **GIVEN** an alert raised because a post's comments passed the threshold
- **WHEN** it is delivered
- **THEN** the message names comments, the count, and about how many the channel's posts usually have at that age

### Requirement: The Bot Reports Its Own State

The system SHALL let the admin (`BOT_ADMIN_ID`) ask, in their private chat or in the alert chat, what the alerting of both platforms is doing, so that quiet and broken are distinguishable without a database client. One answer SHALL cover both platforms and SHALL reply in the chat or topic it was asked in. Non-admin `/status` requests MUST be ignored.

#### Scenario: Quiet is distinguishable from broken

- **WHEN** the admin asks for `/status`
- **THEN** the reply says when Telegram's detection pass last ran, how many alerts it has raised, how many are undelivered, and of those how many are held for the summary
- **AND** when YouTube's last poll pass completed

#### Scenario: Stale evidence is reported

- **WHEN** the admin asks for `/status`
- **THEN** the reply says how recent the derived data the detection reads is

#### Scenario: The YouTube chat

- **WHEN** the admin asks for `/status`
- **THEN** the reply says how many YouTube alerts were raised, folded and excluded, and, per topic, how many are undelivered, held and failing

#### Scenario: Asked in a topic

- **WHEN** the admin asks for `/status` in the Russian topic
- **THEN** the reply is in the Russian topic

#### Scenario: Asked in the admin's private chat

- **WHEN** the admin asks for `/status` in their private chat
- **THEN** the reply is sent in that private chat

#### Scenario: Asked by a non-admin in the alert chat

- **WHEN** a member whose ID is not `BOT_ADMIN_ID` sends `/status` in the alert chat
- **THEN** nothing is sent

### Requirement: A Folded Alert Is Told Through Its Head

The system SHALL NOT deliver an alert folded into another as a message of its own. The head's message SHALL state how many other posts of the channel were folded into it at the moment it is rendered, so a reader learns that the whole channel was elevated rather than this one post.

#### Scenario: A folded alert is not sent on its own

- **GIVEN** an alert folded into a head
- **WHEN** the bot looks for work
- **THEN** the folded alert is not among the alerts to send

#### Scenario: The head says how many posts were folded into it

- **GIVEN** a head alert with three alerts about other posts of the same channel folded into it
- **WHEN** the head is delivered
- **THEN** its message states that three more posts of the channel were elevated with it

#### Scenario: A head with nothing folded says nothing about folding

- **GIVEN** a head alert with no alert folded into it
- **WHEN** it is delivered
- **THEN** its message makes no claim about other posts of the channel

### Requirement: A Folded Alert Is Settled With Its Head

A folded alert SHALL be marked delivered, as folded, once its head has been delivered, and MUST NOT be counted as outstanding while it waits for its head. A fold recorded after its head was already delivered belongs to an event the reader has been told about, and is marked delivered without a further message.

#### Scenario: A fold is settled once its head is delivered

- **GIVEN** an alert folded into a head that has been delivered
- **WHEN** the bot next looks for work
- **THEN** the folded alert is marked delivered as folded
- **AND** no message is sent for it

#### Scenario: A fold waiting for its head is not outstanding

- **GIVEN** an alert folded into a head held by quiet hours
- **WHEN** the operator asks for status
- **THEN** the folded alert is not counted among the undelivered alerts

### Requirement: A Folded Alert Is Recorded, Not Withheld

Folding SHALL NOT be withholding: every folded alert SHALL be recorded, stay attributable to the head it was told through, and be counted in the bot's own report, so that "folded into a message you received" and "never sent" remain different facts.

#### Scenario: Folded alerts do not count towards the daily cap

- **GIVEN** a head delivered directly with several alerts folded into it
- **WHEN** the daily cap is next checked
- **THEN** only the head counts as sent directly

#### Scenario: Status distinguishes folded alerts

- **WHEN** the operator asks for status
- **THEN** the reply says how many of the alerts raised were folded into another

### Requirement: Each Destination Keeps Its Own Account

The direct cap, the quiet window and the summary SHALL be kept per destination. An alert sent to one destination SHALL NOT count towards another's cap, and a destination's summary SHALL cover only the alerts held for it.

#### Scenario: A burst on Telegram

- **GIVEN** the Telegram chat's cap reached today
- **WHEN** a YouTube alert is raised outside quiet hours
- **THEN** it is sent directly

#### Scenario: One topic's cap

- **GIVEN** the English topic's cap reached today
- **WHEN** an alert for the Russian topic is raised outside quiet hours
- **THEN** it is sent directly
- **AND** a further English alert is held for the English topic's summary

#### Scenario: Two summaries

- **GIVEN** alerts held for the English topic and for the Russian topic
- **WHEN** the summaries are due
- **THEN** each topic receives a summary of its own alerts alone

### Requirement: A Held Alert Does Not Delay Others

An alert held for a summary, because it was raised in its destination's quiet window or beyond its cap, SHALL stay held until that summary, and SHALL NOT delay the direct sending of any alert raised after it.

#### Scenario: A busy night

- **GIVEN** twelve alerts held overnight for a destination whose summary is at 09:00
- **WHEN** an alert for it is raised at 08:00, under the cap and outside the quiet window
- **THEN** it is sent directly at once

#### Scenario: Held stays held

- **GIVEN** an alert held because the cap was reached
- **WHEN** the cap's period moves on and leaves room before the summary
- **THEN** the alert is not sent directly, and arrives in the summary

### Requirement: A Summary Arrives Whatever Its Length

A summary longer than one Telegram message SHALL be sent in parts, each within the message limit and each entry whole, the first stating how many alerts the whole covers. A part that fails SHALL count as a failed attempt for each alert in it and be sent again; a part already sent SHALL NOT be.

#### Scenario: Thirty held alerts

- **GIVEN** thirty alerts held for one destination
- **WHEN** its summary is sent
- **THEN** it arrives as several messages, each of at most 4,096 characters, with every alert in one of them
- **AND** the first says that thirty alerts are covered

#### Scenario: The second part fails

- **GIVEN** a summary of three parts whose second send fails
- **WHEN** the bot next looks for work
- **THEN** the alerts of the first and third parts are delivered and not sent again
- **AND** each alert of the second part has one more failed attempt and is sent again

#### Scenario: No alert outgrows a message

- **WHEN** any alert of either platform is rendered
- **THEN** its message is at most 4,096 characters

### Requirement: The Bot Starts Only With Chats It Can Reach

At start, the bot SHALL ask Telegram about the alert chat and refuse to start, naming the setting, when Telegram does not know the chat or when a chat configured with topics is not a forum. The bot SHALL NOT refuse to start if `BOT_ADMIN_ID` or any subscriber has not started the bot yet.

#### Scenario: A chat that is not a forum

- **GIVEN** the alert chat configured with topics, and a plain group behind its id
- **WHEN** the bot starts
- **THEN** it exits non-zero naming the chat's setting, before delivering anything

#### Scenario: A chat the bot is not in

- **GIVEN** the alert chat, which the bot is not a member of
- **WHEN** the bot starts
- **THEN** it exits non-zero naming that chat's setting

#### Scenario: Admin has not opened the bot yet

- **GIVEN** a reachable alert chat and a valid `BOT_ADMIN_ID` that has never sent `/start`
- **WHEN** the bot starts
- **THEN** the bot starts normally and any send refusal to `BOT_ADMIN_ID` is logged and retried on delivery

### Requirement: Alerts Carry No Buttons

An operator topic alert's message SHALL carry no button except `👄 Топ комментариев` once top comments are stored, and digests SHALL carry no buttons. A radar alert sent to a subscriber MAY additionally carry `🔎 Похожее` as `youtube-radar` and `alert-comment-followups` say.

#### Scenario: New alerts carry no buttons

- **WHEN** an alert of either platform is delivered to a topic and the top comments of its post or video are not stored
- **THEN** its message has no buttons, alone or in a summary

#### Scenario: An alert carries the top comments button

- **GIVEN** an alert sent on its own to a topic about a post whose top comments are stored
- **WHEN** its button is put
- **THEN** its message carries that one button and no other

#### Scenario: A digest carries no button

- **WHEN** a digest is delivered carrying an alert about a video whose top comments are stored
- **THEN** the digest's message carries no button

#### Scenario: A radar alert carries similar search

- **GIVEN** a radar alert delivered to a subscriber's private chat
- **WHEN** it is sent
- **THEN** it carries `🔎 Похожее`, and gains `👄 Топ комментариев` beside it when top comments are stored

### Requirement: A Daily Summary Closes The Day

Each destination SHALL receive, once per day as its quiet window begins, a summary of the alerts sent directly in the day just ended (from the quiet window's end to the next start in the destination's zone); a day with no direct alerts SHALL close in silence. Held alerts, rising offers and weekly lists SHALL NOT be included.

#### Scenario: The day is the quiet window's complement

- **GIVEN** a destination whose quiet hours run from 02:00 to 07:00
- **WHEN** its summary for the 18th is sent at 02:00 on the 19th
- **THEN** it covers the alerts sent directly between 07:00 on the 18th and 02:00 on the 19th, and no alert sent before 07:00 on the 18th

#### Scenario: Held alerts are not repeated

- **GIVEN** an alert raised at 03:00, inside the quiet window, and delivered in the morning digest
- **WHEN** the day's summary is sent
- **THEN** the alert is not in it: the digest remains its summary

#### Scenario: A quiet day closes in silence

- **GIVEN** a day in which the destination was sent no alert directly
- **WHEN** the quiet window begins
- **THEN** no summary is sent

#### Scenario: Quiet hours switched off

- **GIVEN** a destination whose quiet window is empty: its start and end are the same hour
- **WHEN** a day ends
- **THEN** no daily summary is sent, since no day is defined

### Requirement: A Daily Summary Counts Nowhere And Sends Once

A daily summary SHALL count towards no destination's direct cap. The database SHALL record which day each destination has already been sent, so that a restart never sends a day's summary twice while missed summaries still catch up.

#### Scenario: The bot was down at the window's start

- **GIVEN** a day whose summary is due, and a bot that starts again at 09:00
- **WHEN** it looks for work
- **THEN** the day's summary is sent then

#### Scenario: A restart does not repeat it

- **GIVEN** a day's summary already sent, and the bot restarted at 14:00
- **WHEN** it looks for work
- **THEN** no second summary of that day is sent

#### Scenario: The summary counts nowhere

- **GIVEN** a destination that has reached its daily cap of alerts
- **WHEN** its daily summary is sent
- **THEN** the cap's count is unchanged, and no alert is held because of the summary

### Requirement: A Daily Summary Reads As The Day's Record

Each entry of a daily summary SHALL be one directly delivered alert, ordered by its post's publication time. An entry SHALL show the alert's headline, the channel, the post's clock time in the destination's zone, and the post's link where the channel has one, and nothing else.

#### Scenario: A views entry

- **GIVEN** a views alert delivered directly, of a post published at 08:56, that scored z 3.7
- **WHEN** the day's summary is sent
- **THEN** its entry is the metric with its magnitude and score, the channel and 08:56, and the link to the post — and no excerpt of the post

#### Scenario: A comment entry

- **GIVEN** a comment alert delivered directly, of 68 comments where the channel's posts usually have about 2, that scored z 5.6
- **WHEN** the day's summary is sent
- **THEN** its entry states the count and the usual, beside the score

#### Scenario: A cascade entry

- **GIVEN** a cascade alert of two families delivered directly
- **WHEN** the day's summary is sent
- **THEN** its entry states the families, as the alert's headline does, and does not list the carriers

#### Scenario: One post, two entries

- **GIVEN** a post with a views alert and a cascade alert, both delivered directly
- **WHEN** the day's summary is sent
- **THEN** both entries are in it, beside one another, ordered by the post's publication time rather than by when the alerts were sent

#### Scenario: Ordered by the post, not by the alert

- **GIVEN** a post published at 09:00 whose alert was sent at 15:00, and a post published at 12:00 whose alert was sent at 12:30
- **WHEN** the day's summary is sent
- **THEN** the 09:00 post's entry comes first

### Requirement: A Daily Summary Names Its Day And Splits In Whole Parts

A daily summary SHALL name the day it covers, show no link preview, and fit within Telegram's message limit. If longer than one message, it SHALL be sent in parts, each keeping every entry whole.

#### Scenario: No preview

- **WHEN** a daily summary is sent
- **THEN** the message shows no preview of any link in it

#### Scenario: A day longer than a message

- **GIVEN** a day whose entries do not fit in 4,096 characters
- **WHEN** its summary is sent
- **THEN** it goes as several messages, each within the limit, every entry whole in one of them

### Requirement: No Message Carries More Than Sixty Entities

No message the bot sends SHALL carry more than sixty entities — links and styled spans, as Telegram counts them. An alert's own bounds SHALL keep a message sent alone within it, and a message of several entries SHALL be sent in parts such that each part is, each entry whole.

#### Scenario: Two long lists in one digest

- **GIVEN** a digest of two alerts, each carrying thirty timestamps
- **WHEN** it is sent
- **THEN** it arrives as two messages, each carrying one entry whole

#### Scenario: A digest that fits

- **GIVEN** a digest of three alerts, one carrying five timestamps, whose text fits in one message
- **WHEN** it is sent
- **THEN** it arrives as one message

### Requirement: The Bot Receives Updates Via Webhook Or Polling

When `TELEGRAM_WEBHOOK_SECRET` is configured, the bot SHALL receive updates via `POST /webhook` on HTTP port `8080`, verifying `X-Telegram-Bot-Api-Secret-Token` in constant time and rejecting missing or mismatched headers with `401`, without long polling. When unset or blank, the bot SHALL use long polling and leave `POST /webhook` disabled. Any non-blank secret outside `[A-Za-z0-9_-]{1,256}` SHALL fail settings load before connecting.

#### Scenario: Webhook mode verifies the secret token

- **GIVEN** `TELEGRAM_WEBHOOK_SECRET` set to a valid token
- **WHEN** `itgraph bot` runs and receives an update on `POST /webhook` carrying the matching `X-Telegram-Bot-Api-Secret-Token` header
- **THEN** the HTTP endpoint answers `200` and dispatches the update through the same chat-filtered handlers as polling
- **AND** no `getUpdates` polling request is made

#### Scenario: Missing or wrong secret token is rejected

- **GIVEN** `TELEGRAM_WEBHOOK_SECRET` set to a valid token
- **WHEN** a request is sent to `POST /webhook` without `X-Telegram-Bot-Api-Secret-Token` or with a different value
- **THEN** the response is `401`
- **AND** no handler runs and no Telegram reply is sent

#### Scenario: Polling mode leaves webhook closed

- **GIVEN** `TELEGRAM_WEBHOOK_SECRET` unset or blank
- **WHEN** `itgraph bot` runs
- **THEN** updates are received through long polling
- **AND** `POST /webhook` answers `404` or `405` and processes no update

#### Scenario: Malformed webhook secret fails settings load

- **GIVEN** a non-blank `TELEGRAM_WEBHOOK_SECRET` with invalid characters or longer than 256 characters
- **WHEN** configuration loads
- **THEN** validation fails naming `telegram_webhook_secret` before starting the bot or connecting to Telegram

### Requirement: The Bot Serves Its Health Check

After verifying that the configured alert chat is reachable and before or alongside running delivery and update intake, the bot SHALL serve `GET /healthz` on HTTP port `8080` returning HTTP `200` in both polling and webhook modes. Port `8080` SHALL NOT serve Prometheus metrics, and exit or failure of any running loop (delivery, HTTP listener, or polling) SHALL stop the remaining loops cleanly and exit non-zero when a loop failed.

#### Scenario: Health check answers in polling mode

- **GIVEN** `TELEGRAM_WEBHOOK_SECRET` unset and the configured alert chat reachable
- **WHEN** `GET /healthz` is requested on port `8080`
- **THEN** the response status is `200`

#### Scenario: Health check answers in webhook mode

- **GIVEN** `TELEGRAM_WEBHOOK_SECRET` set and the configured alert chat reachable
- **WHEN** `GET /healthz` is requested on port `8080`
- **THEN** the response status is `200`

#### Scenario: Unreachable alert chat prevents health check from answering

- **GIVEN** an alert chat that Telegram reports unreachable or not a forum
- **WHEN** `itgraph bot` starts
- **THEN** it exits non-zero before serving `/healthz` or opening the webhook endpoint

#### Scenario: Failure of a sibling loop tears down the bot

- **GIVEN** the delivery loop or polling raising an unhandled exception while the HTTP server runs
- **WHEN** supervision detects the exited task
- **THEN** the HTTP listener and remaining sibling loops stop and the process exits non-zero
