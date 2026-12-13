# Spec Delta

## ADDED Requirements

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
