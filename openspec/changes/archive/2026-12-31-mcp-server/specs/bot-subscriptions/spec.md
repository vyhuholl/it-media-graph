# Spec Delta

## MODIFIED Requirements

### Requirement: A Stranger Is Answered With Onboarding And Search Alone

Without an active, non-expired `bot_subscribers` row, a private chat MUST NOT receive radar alerts or use `🔎 Похожее`, `👄 Топ комментариев`, `🤖 MCP`, or MCP token callbacks; unless its ID is `BOT_ADMIN_ID`, it MUST NOT open `🛠️ Админка` or operator/admin callbacks. It SHALL be answered only for `/start` (no `🙋 Хочу ранний доступ`), `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена` and its search callbacks, `🙋 Хочу ранний доступ`, and plain text prompting `🔍 Поиск`.

#### Scenario: A stranger's start

- **GIVEN** a private chat without an active subscription and not matching `BOT_ADMIN_ID`
- **WHEN** the bot receives `/start` in it
- **THEN** no subscription is created
- **AND** the bot replies with non-subscriber onboarding (10 free searches, brief radar mention, no `🙋 Хочу ранний доступ`) and shows `🔍 Поиск` and `ℹ️ О боте`

#### Scenario: A stranger's press

- **GIVEN** a press on an operator review, alert-comment, radar, early-access approval, admin, or MCP token button from a user whose ID is not `BOT_ADMIN_ID` and who has no active subscription
- **WHEN** the bot receives it
- **THEN** nothing is sent and nothing changes

#### Scenario: A stranger never receives radar alerts

- **GIVEN** a non-subscriber who sent `/start` and ran searches, and a radar video passed
- **WHEN** the radar job creates copies and the bot delivers radar alerts
- **THEN** nothing is sent to that non-subscriber

## ADDED Requirements

### Requirement: Subscription Includes MCP Access

An active, non-expired row in `bot_subscribers` SHALL entitle the chat to MCP access and `🤖 MCP` token management with no separate plan or flag. Revoking or expiring the subscription SHALL immediately cut off MCP access on the next request without waiting for a restart or token revocation.

#### Scenario: Revoked subscriber loses MCP immediately

- **GIVEN** a subscriber with a valid MCP token whose subscription is revoked via admin action
- **WHEN** their AI client calls `/mcp`
- **THEN** the MCP server refuses the request with HTTP 403

#### Scenario: Expired subscriber loses MCP and button

- **GIVEN** a subscriber whose `expires_at` has passed
- **WHEN** they interact with the bot or their AI client calls `/mcp`
- **THEN** the bot's reply keyboard omits `🤖 MCP` and `/mcp` refuses requests with HTTP 403

### Requirement: Launch Copy And Legal Updates Ship With The MCP Release

External-facing texts — `ℹ️ О боте`, BotFather `Description` and `About`, and the public Terms of Use and Privacy Policy — SHALL state that the subscription includes MCP access and describe hashed MCP tokens and aggregate daily usage counters with no query text stored. They are written with the change and reach users with the release that brings the MCP server (the operator's decision of 2026-12-26), so no release carries the server without them.

#### Scenario: A subscriber reads that the access is theirs

- **WHEN** an active subscriber opens `ℹ️ О боте`
- **THEN** it names `🤖 MCP` and the token the bot issues, and says the database keeps a hash of the token and daily counters, never query text

#### Scenario: A stranger reads that the access comes with the subscription

- **GIVEN** a chat without an active subscription
- **WHEN** it opens `ℹ️ О боте`
- **THEN** the MCP line says the access comes by subscription and invites no press on `🤖 MCP`

#### Scenario: Terms and Privacy Policy describe what MCP keeps

- **WHEN** the Terms of Use or the Privacy Policy are read in either language
- **THEN** they say the access is a subscriber's, the token is stored as a SHA-256 hash and never as itself, and only daily counters are kept, with no query text
