# Proposal

## Why

The bot currently receives updates only via Bot API long polling (`dispatcher.start_polling`) and exposes no HTTP endpoint. Upcoming direct-message subscription alerts (`bot-dm-radar`) require public webhook delivery through the infrastructure repository's shared reverse proxy (`webhook` registration), alongside an HTTP `/healthz` endpoint for container health probes and post-deploy verification.

## What Changes

- **HTTP server and webhook intake on the bot (`:8080`).** After verifying the configured alert chat (`check_chats`), `itgraph bot` starts an HTTP server on port `8080` serving `GET /healthz` (`200 OK`) alongside delivery (`run_bot`).
  - When `TELEGRAM_WEBHOOK_SECRET` is configured (1–256 chars of `[A-Za-z0-9_-]`), the bot runs in webhook mode (`POST /webhook` verifying `X-Telegram-Bot-Api-Secret-Token` in constant time and dispatching to `Dispatcher`) instead of calling `getUpdates`.
  - When `TELEGRAM_WEBHOOK_SECRET` is unset (the `test` environment and `deploy/ansible/e2e.sh`), the bot keeps long polling while still serving `GET /healthz` on `:8080`.
  - Setting `TELEGRAM_WEBHOOK_SECRET` to a malformed value fails settings validation at load (`ValidationError`), while a blank value is treated as unset like the other optional secrets in `config.py`.
- **Optional Ingress, Service, probes, and webhook `NetworkPolicy` in the Ansible role.**
  - `deploy/ansible/itgraph` always creates a `ClusterIP` `Service` `itgraph-bot` (`80 -> 8080`) and HTTP `/healthz` readiness/liveness/startup probes on `Deployment/itgraph-bot`.
  - Optional role inputs (`itgraph_public_host`, `itgraph_public_path` defaulting to `/itgraph`, `itgraph_webhook_secret`, `itgraph_cluster_issuer`, `itgraph_ingress_class`, `itgraph_ingress_namespace`, `itgraph_ingress_labels`, `itgraph_webhook_drop_pending`) are validated atomically (`itgraph_public_host` and `itgraph_webhook_secret` are set together or both empty). A route is refused where `itgraph_tg_collection` is false, and without `itgraph_cluster_issuer`.
  - When configured, the role renders `Ingress/itgraph-bot` (Traefik `websecure`, two `Exact` paths `<path>/webhook` and `<path>/healthz` — nothing else routed), `Middleware/strip-prefix`, `NetworkPolicy/itgraph-bot-ingress` (TCP `8080` from the ingress controller alone), `Certificate/itgraph-bot-tls` and `NetworkPolicy/itgraph-acme-solver` (TCP `8089`). It also adds `TELEGRAM_WEBHOOK_SECRET` to the `itgraph-bot` `Secret` alone.
  - When omitted (`test` and `e2e.sh`), none of the Ingress/CRD/TLS objects or webhook `NetworkPolicy` rules are rendered, and what a route left is retired by name: its `Ingress` and `NetworkPolicy` objects always, and its `Middleware`, `Certificate` and TLS `Secret` on a cluster that has their kinds.
- **Standalone webhook registration entry point (`tasks/webhook.yml`).** Matches the infrastructure repository's webhook registration convention: asserts non-empty host, path, and secret, then calls Bot API `deleteWebhook` and `setWebhook` (`https://<host><path>/webhook`, `secret_token`, `allowed_updates: ["message", "callback_query"]`, optional `drop_pending_updates`) with `no_log: true`. Never run during `main` deploy; a deploy that takes the route away calls `deleteWebhook` itself, first.
- **Metrics isolation preserved.** `itgraph metrics` continues serving Prometheus series read-only from the database on port `9090`. The collector (`itgraph watch`) still opens no listening port, and the bot exposes no metrics path on `:8080`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `alert-delivery`: the bot listens on port `8080` for `GET /healthz` after chat startup checks pass, and receives Bot API updates either through `POST /webhook` (verifying `X-Telegram-Bot-Api-Secret-Token` when `TELEGRAM_WEBHOOK_SECRET` is set) or through long polling when it is unset.
- `collection-deploy`: the role adds optional webhook/Ingress configuration (path prefix `/itgraph`, two `Exact` paths, `StripPrefix` `Middleware`, the route's `Certificate`, scoped ingress `NetworkPolicy`, `Service/itgraph-bot`, `/healthz` probes, `TELEGRAM_WEBHOOK_SECRET` isolated to `itgraph-bot`, and standalone `tasks/webhook.yml` registration), updating `"Nothing Outside The Namespace Reaches Its Services"` and `"Each Workload Holds Only Its Own Secrets"`.
- `collection-monitoring`: updates `"The Series Are Served By A Process Of Their Own"` to reflect that the bot now opens HTTP port `8080` (`/healthz` and optional `/webhook`) while serving no metrics, and the collector still opens no listening port.

## Impact

- **Code**: `src/itgraph/config.py` (`telegram_webhook_secret` + validation), new `src/itgraph/bot/webhook.py` (aiohttp app serving `/healthz` and optional `/webhook` via aiogram `SimpleRequestHandler`), `src/itgraph/cli.py` (`bot()` sibling task lifecycle), `.env.example`, and `pyproject.toml` (`aiohttp` promoted to a direct dependency via `uv add aiohttp` since `src/itgraph/bot/webhook.py` imports `aiohttp` directly alongside `aiogram`).
- **Role & manifests**: `deploy/ansible/itgraph/{defaults,vars,meta}/main.yml`, `tasks/{inputs,webhook_inputs,webhook,webhook_call,bot_route,check,deploy}.yml`, `templates/{bot,network-policies}.yaml.j2`. Compatibility with `deploy/ansible/e2e.sh` (which passes `--disable=traefik@server:0`) is preserved because Traefik `Middleware` and cert-manager `Certificate` CRDs are rendered only with `itgraph_public_host`, and deleted only where the cluster says it has their kinds.
- **Tests**: update `tests/test_deploy_role.py` (its listener test, Ingress/webhook/secret isolation rendering tests), add webhook/server/CLI tests in `tests/test_bot_webhook.py` and `tests/test_tg_cli.py`, role input/webhook tests in `tests/test_deploy_role_run.py` / `tests/test_deploy_role_webhook.py`, and health/webhook checks in `deploy/ansible/e2e.sh`.
- **Docs**: `deploy/runbook.md` (note bot `:8080` HTTP listener and `webhook.yml` registration step; update Monitoring paragraph saying the bot opens no listening port), `src/itgraph/README.md` (webhook env var and `/healthz`).
- **External (infrastructure repository)**: out of scope for commits in this repo; once released and pinned, the production inventory and playbook in the infrastructure repository will wire `itgraph_public_host`, `itgraph_webhook_secret`, `itgraph_cluster_issuer`, webhook registration, and `https://<host>/itgraph/healthz` verification.

## Assumptions

Confirmed by the operator on 2026-12-13:
- Public path prefix is `/itgraph`, with two `Exact` Ingress paths (`/itgraph/webhook` and `/itgraph/healthz`), matching the pattern used by the other bots on the shared host.
- Webhook/Ingress role variables are optional in `deploy/ansible/itgraph` so `test` and `deploy/ansible/e2e.sh` omit Ingress/CRD objects and keep long polling while still serving `GET /healthz` on `:8080`.
- `itgraph metrics` stays separate and DB-only on `:9090`; `:8080` serves only `GET /healthz` and (when configured) `POST /webhook`.

Confirmed by the operator on 2026-12-13, after the first verification:
- The role takes the webhook off before putting one on: the registration calls `deleteWebhook` and then `setWebhook`, and a deploy that takes the route away calls `deleteWebhook` itself, before the bot is restarted on polling. No step is left to be done by hand.
- A route is refused where `itgraph_tg_collection` is false, and without `itgraph_cluster_issuer`.
- Taking a route away leaves nothing of it: its `Middleware` and `Certificate` are deleted on a cluster that has their kinds, with the TLS `Secret` cert-manager leaves behind.
- The role variables of the route carry no `tg` prefix: the prefixes are for the platforms of the channels in the database, not for the platform the bot itself is on.

**Not covered by the requirements.** Chosen in `design.md`: `aiohttp.web` + aiogram's `SimpleRequestHandler` implementation, explicit shutdown ordering with `Bot.session.close()`, probe parameters on `Deployment/itgraph-bot`, exact secret/path validation patterns, and `tasks/webhook.yml` variable/API handling.
