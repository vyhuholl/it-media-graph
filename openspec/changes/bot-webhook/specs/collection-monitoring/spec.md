# Spec Delta

## MODIFIED Requirements

### Requirement: The Series Are Served By A Process Of Their Own

The system SHALL serve its series from one read-only process at `GET /metrics` on port 9090, in Prometheus's text format. That port SHALL serve no other path or method. A scrape SHALL change nothing and make no request to Telegram, YouTube or B2. The collector SHALL open no listening port; the bot SHALL listen only on port 8080 (for `GET /healthz` and, when configured, `POST /webhook`), SHALL NOT serve Prometheus metrics, and SHALL NOT listen on port 9090.

#### Scenario: A scrape

- **GIVEN** the exporter running against a database with rows in every table it reads
- **WHEN** a client sends `GET /metrics` to port 9090
- **THEN** the response is 200 with Prometheus's text content type, and declares each series with its type
- **AND** no row in the database has changed

#### Scenario: Another path or method

- **WHEN** a client sends `GET /` or `POST /metrics` to port 9090
- **THEN** the response is 404 or 405, and no query is made

#### Scenario: The database does not answer

- **GIVEN** a database that refuses connections
- **WHEN** a client scrapes
- **THEN** the response is 503, so that the shared alert on a source of metrics down fires
- **AND** the process keeps running

#### Scenario: Nothing else listens

- **WHEN** the collector and the bot are running
- **THEN** the collector has no listening socket
- **AND** the bot does not open port 9090 or serve `/metrics`, listening on port 8080 alone for `/healthz` and optional `/webhook`
