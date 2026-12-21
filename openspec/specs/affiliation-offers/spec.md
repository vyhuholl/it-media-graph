# affiliation-offers Specification

## Purpose
How a potentially affiliated pair with a seed on a side reaches the operator in the bot: the detection that runs unattended, a card offered once per pair, the resolution that comes before it, the buttons that decide the pair as the family commands do, the review of a candidate that joined a family, and how both decisions reach the inventory.

## Requirements

### Requirement: Detection Runs Unattended Every Fifteen Minutes

The system SHALL run affiliation detection of both platforms every fifteen minutes on their documented defaults, as `itgraph affiliates --source tg` and `itgraph affiliates --source yt` run it with no parameters. That run SHALL print counts alone — no username, handle, title or description — SHALL take no Telegram session, and SHALL make no request to YouTube where no key is configured. The hand command SHALL keep its parameters and its report.

#### Scenario: A run says counts alone

- **WHEN** the unattended detection runs
- **THEN** its output states how many pairs each platform proposed and how many it raised
- **AND** names no channel

#### Scenario: The same candidates as a hand run

- **GIVEN** an inventory
- **WHEN** the unattended detection runs
- **THEN** each platform's candidates are scored and stored as its hand command stores them with no parameters

#### Scenario: No session is taken

- **WHEN** the unattended detection runs
- **THEN** it makes no request to Telegram and takes no session lease

#### Scenario: No YouTube key

- **GIVEN** an environment with no YouTube key configured
- **WHEN** the unattended detection runs
- **THEN** it completes, raising what the stored payloads support
- **AND** makes no request to YouTube

### Requirement: A Pair Is Offered Once

The system SHALL raise for the bot every candidate pair that awaits review, has a seed on a side and was never offered — a pair detection proposes anew and a pair hidden until a side became a seed alike. A raised pair SHALL NOT be raised again, whatever came of its card.

#### Scenario: A new pair

- **GIVEN** a pair detection proposes, with a seed on a side, that no earlier run proposed
- **WHEN** the unattended detection runs
- **THEN** the pair is raised for the bot

#### Scenario: A pair with no seed

- **GIVEN** a proposed pair in which neither channel is a seed
- **WHEN** the unattended detection runs
- **THEN** the pair is not raised
- **AND** it is still computed and stored

#### Scenario: A seed accepted later

- **GIVEN** a stored pair that was never raised because neither channel was a seed
- **WHEN** one of the two becomes a seed and the unattended detection runs
- **THEN** the pair is raised

#### Scenario: A decided pair

- **GIVEN** a pair already confirmed or rejected
- **WHEN** the unattended detection runs
- **THEN** the pair is not raised

#### Scenario: Two channels already in one family

- **GIVEN** a pair whose channels are already in one family
- **WHEN** the unattended detection runs
- **THEN** the pair is not raised

#### Scenario: The first run

- **GIVEN** pairs awaiting review with a seed on a side and none offered before
- **WHEN** the unattended detection runs for the first time
- **THEN** every one of them is raised

#### Scenario: An unanswered card

- **GIVEN** a raised pair whose card was sent and never answered
- **WHEN** the unattended detection runs again
- **THEN** the pair is not raised again

#### Scenario: A hand run's pair

- **GIVEN** a pair a hand command proposed under other thresholds, awaiting review with a seed on a side
- **WHEN** the unattended detection runs
- **THEN** the pair is raised

### Requirement: A Card Per Pair Outside Quiet Hours

The bot SHALL send each raised pair (Telegram or YouTube, either language) as one message to `BOT_ADMIN_ID`'s private chat, outside its quiet hours, strongest first, uncapped, and never held for a digest. Each SHALL be marked sent once sent; one that failed SHALL be tried again and not sent twice. Presses SHALL be accepted only from `BOT_ADMIN_ID`.

#### Scenario: Whatever the cap

- **GIVEN** forty raised pairs and an alert cap already reached in the alert chat
- **WHEN** the bot next polls outside quiet hours
- **THEN** forty cards are sent to `BOT_ADMIN_ID`'s private chat in order of score, and the alert cap is unchanged

#### Scenario: Quiet hours

- **GIVEN** a raised pair at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until the admin destination's quiet hours end

#### Scenario: A failed send

- **GIVEN** a card Telegram refused to send
- **WHEN** the bot next polls
- **THEN** it is tried again, and the cards sent before it are not sent again

#### Scenario: A YouTube pair of a Russian seed

- **GIVEN** a YouTube pair with a seed of language `ru` on a side
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A YouTube pair of any other seed

- **GIVEN** a YouTube pair with no seed of language `ru` on a side
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: Non-admin press ignored

- **GIVEN** a sent pair card in the alert group (from before this change)
- **WHEN** a user whose ID is not `BOT_ADMIN_ID` presses `✅ Да` or `❌ Нет`
- **THEN** nothing is recorded and the card stays unchanged

### Requirement: A Card Names The Pair And Says Why

A card SHALL head «🌳 Возможно, семья:» with both channels — on Telegram each by its username, on YouTube each by its title, linked to its channel, or by its id where it has neither — and follow with one line in words naming every signal that proposed the pair and what it measured. Where a YouTube channel's link was — in its description, among the links its page lists, or both — SHALL be said. Text from a channel SHALL be escaped. The line SHALL carry no score.

#### Scenario: One signal

- **GIVEN** a pair proposed because one channel's description names the other
- **WHEN** its card is sent
- **THEN** the line says that, and which channel's description names which

#### Scenario: Several signals

- **GIVEN** a pair proposed by three signals
- **WHEN** its card is sent
- **THEN** the line names all three, each with what it measured

#### Scenario: A channel with no handle

- **GIVEN** a YouTube channel with a stored payload that carries no handle
- **WHEN** a card naming it is sent
- **THEN** it is linked by its id

#### Scenario: A title that looks like markup

- **GIVEN** a channel titled with angle brackets and an ampersand
- **WHEN** its card is sent
- **THEN** the title is shown as written, and nothing in it is read as markup

#### Scenario: A listed link

- **GIVEN** a pair proposed by a listed link alone
- **WHEN** its card is sent
- **THEN** the line says that the YouTube channel's links name the Telegram channel
- **AND** it does not say the description does

#### Scenario: A listed link and a description's link

- **GIVEN** a pair whose YouTube channel names the Telegram one in its description and among its listed links
- **WHEN** its card is sent
- **THEN** the line says the link is in both places

### Requirement: A Channel Is Linked Wherever A Card Carries It

Every card of a family SHALL link a channel's name wherever it carries it — in the line of the signals and in the line of what confirming the pair joins as in the heading. Carried bare, Telegram's clients show the part of a title from its first slash on as a bot command.

#### Scenario: A title with a slash in it

- **GIVEN** a YouTube channel titled `Fake AI /Dev`
- **WHEN** the card of its pair is sent
- **THEN** the whole title is a link in the heading and in the line alike

#### Scenario: The line of what confirming the pair joins

- **GIVEN** a YouTube channel titled `Fake AI /Dev`
- **WHEN** the card of its pair across the platforms is sent
- **THEN** the whole title is a link in the heading, in the line of what confirming the pair joins and in the line of the signals

### Requirement: A Telegram Channel With No Username Is Named By Its Title

A card SHALL name a Telegram channel that has no username by its title, which has no link to give, and by its id where it has neither. On a card of a pair across the platforms its platform SHALL be said beside it in the heading and in the line of what confirming the pair joins, where the YouTube channel may carry the same title.

#### Scenario: A Telegram pair

- **GIVEN** a pair in which a Telegram channel is resolved, carries a title and no username
- **WHEN** its card is sent
- **THEN** the card names it by its title, and links nothing of it

#### Scenario: The same title on both platforms

- **GIVEN** a pair across the platforms of a Telegram channel resolved to a title and no username, and a YouTube channel titled the same
- **WHEN** its card is sent
- **THEN** the heading names the Telegram channel by its title, says it is in Telegram, and names the YouTube channel by its title linked

#### Scenario: Neither a username nor a title

- **GIVEN** a pair in which a Telegram channel is resolved to no username and no title
- **WHEN** its card is sent
- **THEN** the card names it by its id

### Requirement: An Unresolved Channel Is Resolved Before The Card

A raised pair in which a channel has no identity yet SHALL NOT be sent while that channel is untried: on Telegram a channel with neither username nor title waits for its resolution, on YouTube a channel with no stored payload waits for one, bought with the raising. A resolution that failed SHALL NOT hold the card: it goes naming the channel by its id.

#### Scenario: An unresolved Telegram channel

- **GIVEN** a raised Telegram pair in which a channel has neither username nor title and was never tried
- **WHEN** the bot polls
- **THEN** no card is sent for the pair

#### Scenario: Resolved, then sent

- **GIVEN** a raised pair that waited for a channel
- **WHEN** the channel is resolved
- **THEN** the card is sent at the bot's next pass outside quiet hours, naming the channel by its username

#### Scenario: A resolution that failed

- **GIVEN** a raised pair that waited for a channel whose resolution was tried and failed
- **WHEN** the bot polls outside quiet hours
- **THEN** the card is sent, naming the channel by its id

#### Scenario: A YouTube channel without a payload

- **GIVEN** a raised YouTube pair in which a channel has no stored payload, in an environment with a key
- **WHEN** the pair is raised
- **THEN** the channel's payload is fetched in one request with the raising
- **AND** the request is booked in the journal under the command that raised the pair

#### Scenario: No key, or a refused buy

- **GIVEN** a raised YouTube pair in which a channel has no stored payload, in an environment with no key or whose request YouTube refused
- **WHEN** the card is sent
- **THEN** it names the channel by its id, and the card is not held

### Requirement: A Pair Reviewed Elsewhere Is Not Sent

A raised pair that no longer awaits review, or whose channels are already in one family, when the bot comes to send its card SHALL NOT be sent, and SHALL be closed as sent.

#### Scenario: Decided from the command line first

- **GIVEN** a pair raised, and confirmed or rejected with a family command before its card went
- **WHEN** the bot polls
- **THEN** no card for it is sent, and the offer is closed

#### Scenario: One family through another pair

- **GIVEN** a raised pair, and its two channels brought into one family by other pairs confirmed before its card went
- **WHEN** the bot polls
- **THEN** no card for it is sent, and the offer is closed

### Requirement: A Card Decides The Pair

A card SHALL carry two buttons, «✅ Да» and «❌ Нет». «Да» SHALL decide the pair as confirming it decides, and «Нет» as rejecting it.

#### Scenario: Yes

- **WHEN** «✅ Да» is pressed on a card
- **THEN** the pair's decision is recorded as confirmed

#### Scenario: No

- **WHEN** «❌ Нет» is pressed on a card
- **THEN** the pair's decision is recorded as rejected

### Requirement: A Decision Is Final In The Bot

Once decided, a card SHALL say «✅ Семья» or «❌ Не семья» and carry no button. A press on a decided card SHALL change nothing and SHALL be answered that it is decided. A decision SHALL be changed only with a family command.

#### Scenario: The card after «Да»

- **WHEN** «✅ Да» is pressed on a card
- **THEN** the card says «✅ Семья» and has no buttons left

#### Scenario: Two presses at once

- **GIVEN** a card shown to two people
- **WHEN** «✅ Да» is pressed on one and «❌ Нет» on the other at the same moment
- **THEN** one decision is recorded, and the other press is answered that the card is decided

#### Scenario: Nobody who pressed is recorded

- **WHEN** a decision is recorded
- **THEN** nothing stored or logged names or identifies the person who pressed

### Requirement: A Pair's Decision Reaches The Inventory Within Fifteen Minutes

A pair's decision SHALL be applied by the detection pass that follows it, as a family command records the same decision, if the pair still awaits review. Otherwise it SHALL NOT be applied, and SHALL be recorded as not applied. Either way it SHALL be applied once.

#### Scenario: A family decided in the bot

- **GIVEN** «✅ Да» pressed on a card
- **WHEN** the next detection pass runs
- **THEN** the pair is recorded as confirmed with when it was decided, and its channels belong to one family

#### Scenario: Reviewed in the meantime

- **GIVEN** «✅ Да» pressed on a card, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** the pair stays rejected, and the bot's decision is recorded as not applied

#### Scenario: Applied once

- **GIVEN** a decision applied by a detection pass
- **WHEN** the next pass runs
- **THEN** the pair is not touched again

### Requirement: A Candidate Of A Confirmed Pair Is Reviewed At Once

When `BOT_ADMIN_ID` presses `✅ Да` on a pair in which a channel is still a `candidate`, the bot SHALL send at once, as a reply to the pair's card in the same chat, a card for that channel — whatever the hour. For any other status it SHALL send none. The card SHALL be marked sent once sent, and one that failed SHALL be tried again.

#### Scenario: A candidate

- **GIVEN** a pair of a seed and a `candidate` sent to `BOT_ADMIN_ID`'s private chat
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да` at 03:00 Moscow time
- **THEN** a card for the candidate is sent at once as a reply to the pair's card in `BOT_ADMIN_ID`'s private chat

#### Scenario: No candidate

- **GIVEN** a pair of two seeds, or of a seed and a `maybe` or a rejected channel
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да`
- **THEN** no second card is sent

#### Scenario: A failed send

- **GIVEN** a candidate's card Telegram refused to send
- **WHEN** the bot next polls
- **THEN** it is tried again, and not sent twice once marked

### Requirement: The Candidate's Card Is Reviewed As A Rising Card Is

The candidate's card SHALL carry the buttons the platform's rising card carries and decide as its `mark` command does — «🌱 В сиды», «🤔 Может быть», «🚫 Отклонить», then the kinds, the reasons and «↩️ Назад», and on YouTube the languages where a rising card asks — as `telegram-rising-review` and `youtube-rising-review` state them.

#### Scenario: A seed

- **WHEN** «🌱 В сиды» is pressed on a candidate's card, then a kind
- **THEN** the decision is a seed of that kind

#### Scenario: A rejection

- **WHEN** «🚫 Отклонить» is pressed on a candidate's card, then a reason
- **THEN** the decision is a rejection for that reason

#### Scenario: Maybe

- **WHEN** «🤔 Может быть» is pressed on a candidate's card
- **THEN** the decision is maybe

#### Scenario: Final, and nobody recorded

- **WHEN** a decision is taken on a candidate's card
- **THEN** the card says it and carries no button, a later press changes nothing, and nothing stored or logged names who pressed

### Requirement: The Candidate's Decision Reaches The Inventory Within Fifteen Minutes

The candidate's decision SHALL be applied by the detection pass that follows it, as the platform's `mark` command applies the same choices, if the channel is still a candidate or a maybe. Otherwise it SHALL NOT be applied, and SHALL be recorded as not applied. Either way once.

#### Scenario: A seed decided on a candidate's card

- **GIVEN** a seed of kind media decided on a candidate's card
- **WHEN** the next detection pass runs
- **THEN** the channel is a seed of kind media, reviewed at that moment

#### Scenario: Reviewed in the meantime

- **GIVEN** a rejection decided on a candidate's card, and the channel marked a seed with a `mark` command before the next detection pass
- **WHEN** that pass runs
- **THEN** the channel stays a seed, and the decision is recorded as not applied

### Requirement: A Card That Lost Its Question Says So

A sent card with no decision on it, whose pair was decided some other way or whose channels became one family through other pairs, SHALL lose its buttons by an edit that sends nothing and gain a line saying which: «Уже в одной семье», «Семья — размечено не в боте» or «Не семья — размечено не в боте». The edit SHALL be made whatever the hour; a message the chat no longer holds SHALL be given up.

#### Scenario: One family through another pair

- **GIVEN** cards sent for three pairs of one group of channels, none answered
- **WHEN** one of them is confirmed from the command line
- **THEN** the other two cards lose their buttons and say «Уже в одной семье»

#### Scenario: Decided from the command line

- **GIVEN** a sent card, and its pair rejected with a family command
- **WHEN** the bot next polls
- **THEN** the card loses its buttons and says «Не семья — размечено не в боте»

#### Scenario: At night

- **GIVEN** a sent card that lost its question during quiet hours
- **WHEN** the bot polls
- **THEN** the card is edited then

#### Scenario: A message the chat no longer holds

- **GIVEN** a sent card deleted by hand
- **WHEN** the bot polls
- **THEN** the edit is given up and recorded, and not asked for again

### Requirement: A Withdrawn Pair Is Offered Again

A pair whose decision was withdrawn with a family command SHALL be raised again at the next unattended detection, and sent a new card. The card already in the chat SHALL be left as sent.

#### Scenario: Withdrawn

- **GIVEN** a pair confirmed on a card, and the confirmation withdrawn with a family command
- **WHEN** the next unattended detection runs and the bot polls outside quiet hours
- **THEN** a new card for the pair is sent
- **AND** the earlier card is left as it was

#### Scenario: The earlier card's buttons

- **WHEN** a button of the earlier card is pressed
- **THEN** nothing is recorded, and the press is answered that the pair's decision was withdrawn

### Requirement: The Bot Writes No Family And No Review

The bot's database role SHALL write an affiliation offer's delivery, a review card's delivery, and the decisions recorded on them — and nothing else: no candidate's decision, no family and no channel's review. Those SHALL be written by the detection job alone.

#### Scenario: The bot records a delivery and a decision

- **WHEN** the bot marks a pair's card or a candidate's card sent, counts a failed attempt, records a card as having lost its question, or records a decision on either card
- **THEN** the write succeeds

#### Scenario: The bot cannot decide a pair

- **WHEN** a statement of the bot's role sets a candidate's decision
- **THEN** the database refuses it

### Requirement: A Cross Pair's Card Goes To The Admin

The bot SHALL send a pair across the platforms — a Telegram channel and a YouTube one — as one card to `BOT_ADMIN_ID`'s private chat, whatever the language of a YouTube seed on a side. It SHALL go outside that destination's quiet hours and under no ceiling on a day.

#### Scenario: A YouTube seed of any language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `ru`
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: A YouTube seed of another language

- **GIVEN** a raised pair of a Telegram channel and a YouTube seed of language `en`
- **WHEN** the bot sends it
- **THEN** the card goes to `BOT_ADMIN_ID`'s private chat and not to the alert chat

#### Scenario: Quiet hours

- **GIVEN** a cross pair raised at 03:00 Moscow time
- **WHEN** the bot polls
- **THEN** nothing is sent until the admin destination's quiet hours end

### Requirement: A Cross Card Says What It Joins

A card for a pair across the platforms SHALL head «🌳 Возможно, семья:», name the Telegram channel by its username and the YouTube channel by its title, linked to its channel, or by its id where it has neither, and say what confirming the pair joins: on each side the channel alone, or its family with how many channels it holds. It SHALL then name every signal that proposed the pair and what it measured, as the other cards do.

#### Scenario: A channel and a channel

- **GIVEN** a pair of a Telegram channel in no family and a YouTube channel in none
- **WHEN** its card is sent
- **THEN** the card says that confirming it joins the two channels

#### Scenario: A family and a channel

- **GIVEN** a pair of a Telegram channel in a family of three channels and a YouTube channel in none
- **WHEN** its card is sent
- **THEN** the card says that confirming it joins a family of three Telegram channels with one YouTube channel

#### Scenario: The signals

- **GIVEN** a pair proposed by its videos and by its handle
- **WHEN** its card is sent
- **THEN** the signals' line names both, each with what it measured
- **AND** carries no score

#### Scenario: Text from a channel

- **GIVEN** a YouTube channel titled with angle brackets and an ampersand
- **WHEN** its card is sent
- **THEN** the title is shown as written, and nothing in it is read as markup

### Requirement: A YouTube Side The Inventory Does Not Hold

A raised pair whose YouTube channel the inventory does not hold SHALL NOT wait for that channel, and no payload SHALL be bought for it. Its card SHALL name the channel by its id, linked to the channel, and go as the other cards go.

#### Scenario: A channel with no record

- **GIVEN** a raised pair whose YouTube channel has no record
- **WHEN** the bot polls outside quiet hours
- **THEN** the card is sent, naming the channel by its id
- **AND** the card is not held

#### Scenario: Nothing is bought for it

- **GIVEN** a pair about to be raised whose YouTube channel has no record, in an environment with a key
- **WHEN** the pair is raised
- **THEN** no request is made for that channel

#### Scenario: A channel with a record and no payload

- **GIVEN** a pair about to be raised whose YouTube channel has a record and no stored payload, in an environment with a key
- **WHEN** the pair is raised
- **THEN** the channel's payload is bought with the raising, in one request
- **AND** the request is booked in the journal under the command that raised the pair

### Requirement: A Confirmed Cross Pair Creates The Missing Record

A pair's decision confirmed on a card, whose YouTube channel the inventory does not hold, SHALL be applied by the detection pass that follows it as `cross-platform-affiliation` states a confirmation: the channel's record created as a `candidate`, then the pair recorded as confirmed — if the pair still awaits review and its offer was not withdrawn. A pair rejected on its card SHALL create no record.

#### Scenario: The record and the family

- **GIVEN** «✅ Да» pressed on a pair whose YouTube channel the inventory does not hold
- **WHEN** the next detection pass runs
- **THEN** the channel has a record with status `candidate`
- **AND** the pair is recorded as confirmed, and its channels belong to one family

#### Scenario: Rejected on the card

- **GIVEN** «❌ Нет» pressed on a pair whose YouTube channel the inventory does not hold
- **WHEN** the next detection pass runs
- **THEN** the pair is recorded as rejected
- **AND** no record of the channel is created

#### Scenario: Reviewed in the meantime

- **GIVEN** «✅ Да» pressed on such a pair, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** the pair stays rejected, no record is created, and the bot's decision is recorded as not applied

### Requirement: A Missing YouTube Channel Is Reviewed On The Pair's Card

When `BOT_ADMIN_ID` presses `✅ Да` on a pair whose YouTube channel the inventory does not hold, the bot SHALL send at once, as a reply to the pair's card in the same chat, a card for that channel with YouTube's review buttons. The review SHALL be applied by the detection pass once the pair's decision creates the record; otherwise it SHALL NOT be applied.

#### Scenario: The card at once

- **GIVEN** a pair whose YouTube channel the inventory does not hold
- **WHEN** `BOT_ADMIN_ID` presses `✅ Да` at 03:00 Moscow time
- **THEN** a card for the YouTube channel is sent at once as a reply to the pair's card in that chat

#### Scenario: A seed decided on it

- **GIVEN** a pair confirmed on its card, and the channel marked a seed of kind media on the card under it
- **WHEN** the next detection pass runs
- **THEN** the channel's record exists, as a seed of kind media

#### Scenario: The pair's decision not applied

- **GIVEN** a seed decided on the card under a pair, and the pair rejected with a family command before the next detection pass
- **WHEN** that pass runs
- **THEN** no record is created, and the review is recorded as not applied
