# Spec Delta

## MODIFIED Requirements

### Requirement: A Stranger Is Answered With Onboarding And Search Alone

A private chat without an active, non-expired row in `bot_subscribers` MUST NOT receive radar alerts, trigger `🔎 Похожее` / `👄 Топ комментариев`, open `🤖 MCP`, or trigger MCP token callbacks. Unless its ID matches `BOT_ADMIN_ID`, it MUST NOT open `🛠️ Админка` or touch operator/admin callbacks. In its own private chat, it SHALL be answered only for `/start` (without `🙋 Хочу ранний доступ`), `ℹ️ О боте`, `🔍 Поиск` / `↩️ Отмена` and its own search callbacks, `🙋 Хочу ранний доступ`, and plain text prompting `🔍 Поиск`.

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

### Requirement: Launch Copy And Legal Updates Follow MCP Rollout

Once MCP is implemented and verified, external-facing texts — `ℹ️ О боте`, BotFather `Description` and `About`, and the public Terms of Use and Privacy Policy — SHALL be updated to state that the subscription includes MCP access and to describe hashed MCP tokens and aggregate daily usage counters (with no query text stored). Until MCP is live, those texts MUST NOT advertise MCP as already available.

#### Scenario: Copy updated as final step

- **WHEN** the MCP server is deployed and verified
- **THEN** `ℹ️ О боте`, BotFather `Description`/`About`, Terms, and Privacy Policy accurately reflect subscriber MCP access, Bearer token hashing, and daily counters without query text
