# Design

## Context

See `proposal.md` — Why. What shapes the approach, read in the repository and the infrastructure repository:

- **Bot startup and supervision (`src/itgraph/cli.py`, `src/itgraph/bot/app.py`, `src/itgraph/bot/handlers.py`).** `bot()` validates `telegram_bot_token` and `alert_chat_id`, constructs `Database` and `Bot`, runs `check_chats` before touching delivery, and supervises `run_bot` alongside `dispatcher.start_polling(telegram, handle_signals=False)` via `bot.app.supervise`. When any sibling exits or raises, `supervise` sets `stop` unconditionally, and `cli.py` awaits every sibling so errors exit non-zero.
- **HTTP conventions (`src/itgraph/metrics/serve.py`).** The Prometheus exporter serves on port `9090` with `serve(..., *, stop, host="0.0.0.0", port=..., bound=None)` so tests bind an ephemeral port cleanly.
- **Shared-host webhook and Ingress layout (other bots, webhook registration, external checks).** Other bots on the shared host listen inside the cluster on HTTP port `8080` (`GET /healthz`, `POST /webhook`), sit behind a `ClusterIP` `Service` on port `80`, and are exposed by `Ingress` (`ingressClassName: traefik`, TLS `websecure`, `Middleware` `StripPrefix` stripping `<prefix>`) routing **only two `Exact` paths** (`<prefix>/webhook` and `<prefix>/healthz`). ACME certificates come from a per-namespace `Certificate` when `cluster_issuer` is set, with HTTP-01 ingress allowed on port `8089`. Telegram `setWebhook` runs from a dedicated `tasks/webhook.yml` entry point, never during `main` deploy, and passes `secret_token`, `allowed_updates: ["message", "callback_query"]`, and optional `drop_pending_updates`.
- **`itgraph` deploy streams and e2e constraints (`deploy/ansible/itgraph/`, `deploy/ansible/e2e.sh`).** `tests/test_deploy_role.py` checks the fixed set of rendered streams (`namespace`, `foundation`, `secrets`, `proxy`, `postgres`, `bot`, `metrics`, `watch`, `cronjobs`), and `e2e.sh` launches k3d with `--disable=traefik@server:0` (neither Traefik CRDs nor cert-manager CRDs exist in that cluster).

## Goals / Non-Goals

**Goals:**

- Run one HTTP server in `itgraph bot` on port `8080` exposing `GET /healthz` in both modes and `POST /webhook` (with constant-time `X-Telegram-Bot-Api-Secret-Token` validation) only when `TELEGRAM_WEBHOOK_SECRET` is configured.
- Keep `test` and `e2e.sh` working unchanged on built-in long polling with no Traefik/cert-manager CRDs rendered when webhook inputs are omitted.
- Expose `Deployment/itgraph-bot` via `Service/itgraph-bot` and add `/healthz` startup/readiness/liveness probes everywhere.
- Provide optional Traefik `Ingress` (two `Exact` paths under `/itgraph` by default), `StripPrefix` `Middleware`, the route's `Certificate`, scoped `NetworkPolicy` rules, isolated `TELEGRAM_WEBHOOK_SECRET`, and standalone `tasks/webhook.yml` registration.

**Non-Goals:**

- Subscriber DM whitelist, `/start`, or DM alert delivery (`bot-dm-radar`).
- Exposing Prometheus `/metrics` from the bot (`itgraph metrics` on `:9090` remains the sole metrics endpoint).
- Calling `setWebhook` automatically on pod start or inside `deploy.yml`.
- Modifying the infrastructure repository inside this repository.

## Decisions

### 1. Serve HTTP via `aiohttp.web` and aiogram `SimpleRequestHandler` (`src/itgraph/bot/webhook.py`) — **not covered by the requirements**

`src/itgraph/bot/webhook.py` builds an `aiohttp.web.Application` via `build_webhook_app(dispatcher, bot, *, secret=None, handle_in_background=True)` and runs it with `serve_bot(..., *, secret=None, stop, host="0.0.0.0", port=BOT_HTTP_PORT, bound=None)` using `web.AppRunner` and `web.TCPSite`. `BOT_HTTP_PORT = 8080`. Because `webhook.py` imports `aiohttp` directly, `aiohttp` is added as a direct dependency with `uv add aiohttp` (never relying on `aiogram`'s transitive dependency).

*Why `aiohttp` + `SimpleRequestHandler` rather than raw `asyncio.start_server` (`metrics/serve.py`).* `metrics/serve.py` parses a body-less `GET /metrics` line. Webhook intake requires HTTP body framing, UTF-8 JSON decoding, header lookup and constant-time comparison (`secrets.compare_digest`), `401` responses, and aiogram dispatcher plumbing — all handled by `aiogram.webhook.aiohttp_server.SimpleRequestHandler`, and the webhook's tests here run it. `aiohttp` is already in the environment via `aiogram`.

*Routes & guards:*
- `GET /healthz` always returns `200` (`text/plain`, `"ok\n"`), reading no DB tables so a transient Postgres restart never triggers cascading pod restarts via `livenessProbe`.
- When `secret is not None`, a `SimpleRequestHandler` is registered at `POST /webhook` with `secret_token=secret` and `handle_in_background=handle_in_background`. It is never constructed with `secret=None`; in polling mode `/webhook` is not registered at all, returning `404`.
- The handler is a subclass of aiogram's, of two methods. `verify_secret` compares the tokens as bytes: aiogram's own compares them as text, and `secrets.compare_digest` raises on text with a character outside ASCII — which a header sent from anywhere may hold — so a wrong token spelled that way was a `500` and a traceback in the log, where every other wrong token is a `401`. `close` is the drain below.

*Background update drain & idempotent session cleanup:*
- With `handle_in_background=True`, `SimpleRequestHandler` responds `200` to Telegram at once and tracks in-flight `feed_update` tasks on `handler._background_feed_update_tasks`. `close` awaits those before closing the session, letting in-flight `/status` replies finish on `SIGTERM`; what one of them raised has been logged by aiogram by then, and is counted and not raised again.
- `BaseRequestHandler.register` hooks `app.on_shutdown` to call `await handler.close()`, so the drain is the shutdown hook itself: it runs before the session is closed whatever order aiohttp gives the hooks. `close` then calls `await bot.session.close()`, and `cli.py` closes `telegram.session.close()` again in `finally:` — as it already did after polling, which closes it too. `AiohttpSession.close()` no-ops on a closed session; `tests/test_bot_webhook.py` pins that on an open one.
- The listener's access log is off (`access_log=None`): the probes ask for `/healthz` every few seconds, and a line each would be most of what the bot logs.

### 2. Startup ordering and sibling supervision (`src/itgraph/cli.py`)

In `cli.py` (`bot()`):
1. `await check_chats(telegram, destinations)` completes first (unchanged). If it raises `ChatUnreachableError`, `itgraph bot` exits `1` before starting `run_bot`, opening `:8080`, or polling.
2. Read `secret = settings.telegram_webhook_secret.get_secret_value() if settings.telegram_webhook_secret else None`.
3. Create sibling tasks:
   - `delivery = asyncio.create_task(run_bot(database, BotSender(telegram), stop=stop))`
   - `listening = asyncio.create_task(serve_bot(dispatcher, telegram, secret=secret, stop=stop))`
   - When `secret is None`: `polling = asyncio.create_task(dispatcher.start_polling(telegram, handle_signals=False))`
4. Supervise all created siblings (`supervise(siblings, stop=stop)`). Then stop polling where it is still running — a poller that ended the bot itself is not asked to, since aiogram refuses once its runner has exited and the refusal would be the error the process dies of, in place of what killed the poller — await the listener, read `polling.result()` where it ran, `stats = await delivery`, so that any unhandled failure propagates and exits non-zero.

*Log message hygiene.* Log only the mode and the port taken (`"serving the bot on port %d (%s)"`, `"webhook"` or `"polling"`), never logging the secret value.

### 3. Configuration validation (`src/itgraph/config.py`) — **not covered by the requirements**

- Add `telegram_webhook_secret: SecretStr | None = None` to `Settings`.
- Add `"telegram_webhook_secret"` to `_a_blank_value_is_unset` (`mode="before"`), consistent with `telegram_api_hash`, `youtube_api_key`, and `youtube_summaries_api_key` so unset or blank `.env` entries yield `None` (polling mode).
- Add `@field_validator("telegram_webhook_secret", mode="after")` validating `^[A-Za-z0-9_-]{1,256}$` on `.get_secret_value()` when not `None`. Invalid non-blank secrets fail at import/settings validation (`ValidationError`) without echoing the secret.
- Document `# TELEGRAM_WEBHOOK_SECRET=` in `.env.example`.

### 4. Role inputs, stream placement, and optional Ingress/CRD rendering (`deploy/ansible/itgraph/`) — **not covered by the requirements**

*Defaults (`defaults/main.yml`) and specs (`meta/argument_specs.yml`):*
- `itgraph_public_host: ""`
- `itgraph_public_path: /itgraph`
- `itgraph_webhook_secret: ""` (`no_log: true` in `argument_specs.yml`)
- `itgraph_cluster_issuer: ""`
- `itgraph_ingress_class: traefik`
- `itgraph_ingress_namespace: kube-system`
- `itgraph_ingress_labels: {app.kubernetes.io/name: traefik}`
- `itgraph_webhook_drop_pending: false`

*Input checks (`tasks/inputs.yml`):*
- Enforce atomic pair: `(itgraph_public_host | length > 0) == (itgraph_webhook_secret | length > 0)`, failing before any cluster call while naming both variables and never printing the secret (`no_log: true` on tasks reading `itgraph_webhook_secret`).
- Validate the forms — `itgraph_public_path is match('^/[A-Za-z0-9._~-]+$')`, and where the host is set `itgraph_public_host is match('^[A-Za-z0-9.-]+$')` (bare hostname, no scheme or path) and `itgraph_webhook_secret is match('^[A-Za-z0-9_-]{1,256}$')` (`no_log: true`) — in `tasks/webhook_inputs.yml`, which `tasks/inputs.yml` and `tasks/webhook.yml` both import: one place, so a deploy and a registration cannot disagree on what a route is.
- In the same file, for the same reason: a route is given only where Telegram is collected — `itgraph_tg_collection | bool` where the host is set. An environment that does not collect has no public route, and the registration reads the rule too. The variable is read plainly, with no default: the `webhook` entry point's argument spec asks for it, and one missing fails naming it, as a guard should.
- When `itgraph_public_host | length > 0`: `itgraph_cluster_issuer | length > 0` — every route carries its certificate, and the Ingress names no Secret nothing makes — and `itgraph_ingress_class | length > 0`, `itgraph_ingress_namespace | length > 0`, and `itgraph_ingress_labels | length > 0`.
- Each rule is a task of its own, named by its rule: a failure under `no_log: true` shows its task's name and message and nothing of its result.

*Manifests & secrets (`vars/main.yml`, `templates/bot.yaml.j2`, `templates/network-policies.yaml.j2`):*
- Define `__itgraph_has_webhook: "{{ itgraph_public_host | length > 0 }}"` in `vars/main.yml`.
- `__itgraph_webhook_secret_key` holds `'TELEGRAM_WEBHOOK_SECRET': itgraph_webhook_secret` and is combined into `__itgraph_all_secrets['itgraph-bot']` only when `__itgraph_has_webhook | bool`. Because `__itgraph_checksums.bot` hashes `__itgraph_all_secrets['itgraph-bot']`, setting or rotating `itgraph_webhook_secret` restarts `itgraph-bot` alone.
- Update `__itgraph_bot_spec`: declare `ports: [{name: http, containerPort: 8080}]` and `startupProbe` (`httpGet: {path: /healthz, port: http}`, `periodSeconds: 2`, `failureThreshold: 30`), `readinessProbe` (`httpGet: {path: /healthz, port: http}`, `periodSeconds: 10`), and `livenessProbe` (`httpGet: {path: /healthz, port: http}`, `periodSeconds: 30`, `failureThreshold: 3`).
- In `templates/bot.yaml.j2`, add `Service/itgraph-bot` (`type: ClusterIP`, `selector: {app: itgraph-bot}`, `ports: [{name: http, port: 80, targetPort: http}]`). When `__itgraph_has_webhook | bool`, also append:
  - `Middleware/strip-prefix` (`traefik.io/v1alpha1`, `spec.stripPrefix.prefixes: [itgraph_public_path]`)
  - `Ingress/itgraph-bot` (`ingressClassName: itgraph_ingress_class`, annotations `traefik.ingress.kubernetes.io/router.entrypoints: websecure` and `traefik.ingress.kubernetes.io/router.middlewares: <namespace>-strip-prefix@kubernetescrd`, TLS `hosts: [itgraph_public_host]` with `secretName: itgraph-bot-tls`, and two `Exact` paths `<path>/webhook` and `<path>/healthz` backed by `itgraph-bot:80`)
  - With every route, since one is refused without an issuer: `Certificate/itgraph-bot-tls` (`cert-manager.io/v1`, `secretName: itgraph-bot-tls`, `ClusterIssuer` `itgraph_cluster_issuer`, `dnsNames: [itgraph_public_host]`).
- *Why place Ingress/Middleware/Certificate in `templates/bot.yaml.j2` rather than a new `route` stream:* keeps the existing nine-stream contract (`namespace`, `foundation`, `secrets`, `proxy`, `postgres`, `bot`, `metrics`, `watch`, `cronjobs`) tested in `tests/test_deploy_role.py`, keeps `check.yml` / `render.yml` identical, and emits zero CRDs whenever `__itgraph_has_webhook` is false (`test`, `e2e.sh`).
- In `templates/network-policies.yaml.j2`:
  - When `__itgraph_has_webhook | bool`, render `NetworkPolicy/itgraph-bot-ingress` allowing TCP `8080` ingress to `app: itgraph-bot` from `itgraph_ingress_namespace` / `itgraph_ingress_labels`.
  - With every route, for the certificate's HTTP-01 challenge: `NetworkPolicy/itgraph-acme-solver` allowing TCP `8089` ingress to `acme.cert-manager.io/http01-solver: "true"` from `itgraph_ingress_namespace` / `itgraph_ingress_labels`.
- Retiring a route (`__itgraph_retired_webhook` in `vars/main.yml`, `__itgraph_route_crd` beside it, both read by the loop in `deploy.yml`): where the inputs give no route, delete the built-in `['ingress', 'itgraph-bot']` and `['networkpolicy', 'itgraph-bot-ingress']`; and, on a cluster that has their kinds, what it rendered of other kinds — `['middleware', 'strip-prefix']`, `['certificate', 'itgraph-bot-tls']` and with the certificate the `['secret', 'itgraph-bot-tls']` it made, since cert-manager leaves a Secret behind its Certificate unless it runs with `--enable-certificate-owner-ref`. Which kinds a cluster has is asked first, by `kubectl api-resources -o name`: a delete naming a kind the server lacks fails, and the end-to-end cluster has neither Traefik's nor cert-manager's.

### 5. Standalone webhook registration (`deploy/ansible/itgraph/tasks/webhook.yml`)

An entry point of the role's own, `tasks_from: webhook`, with `webhook` in `meta/argument_specs.yml`:
- Refuse check mode, as the restore's entry point does: it is two calls, and nothing to read first.
- Assert `itgraph_public_host`, `itgraph_webhook_secret` and `itgraph_bot_token` are set (`no_log: true`), then import `tasks/webhook_inputs.yml` for the forms.
- Take the webhook off before putting one on: `deleteWebhook` first, whatever is registered now, then `setWebhook`. A registration that fails then leaves none behind rather than one for an address or a token that is no longer the bot's; and a deletion Telegram refuses stops the run before anything is put in its place.
- Both calls are made by one task file, `tasks/webhook_call.yml`, which the deploy that takes a route away reads too (Decision 7). It derives the base URL as `(itgraph_tg_api | default('https://api.telegram.org', true) or 'https://api.telegram.org') | regex_replace('/+$', '')`, and sends `POST {{ base }}/bot{{ itgraph_bot_token }}/<method>` with `ansible.builtin.uri` (`no_log: true`, `failed_when: false`, changed on a `200`); for `setWebhook` the JSON body is `url: "https://" ~ itgraph_public_host ~ itgraph_public_path ~ "/webhook"`, `secret_token: itgraph_webhook_secret`, `allowed_updates: ["message", "callback_query"]`, and `drop_pending_updates: true` when `itgraph_webhook_drop_pending | bool`.
- It asserts `status == 200` and `json.ok`. On failure it reports the status and Telegram's `description` with the token and the secret cut out of it — and never the module's own message, which can name the address of the request, token and all.

### 6. Test updates and e2e verification

- Update the listener test of `tests/test_deploy_role.py` (now `test_the_collector_listens_on_nothing_and_the_bot_on_its_one_port`): assert `itgraph-watch` opens no ports, `itgraph-bot` exposes only HTTP port `8080` (`http`) and no metrics port, and only `src/itgraph/metrics/serve.py` and `src/itgraph/bot/webhook.py` start servers. Keep `test_nothing_is_exposed_outside_the_cluster` green on `a.yml` (`Ingress` absent), and add rendering assertions for webhook-enabled inputs (exact paths, `StripPrefix`, `Certificate`, `itgraph-bot-ingress`, `itgraph-acme-solver`, `TELEGRAM_WEBHOOK_SECRET` isolation and checksum scoping).
- Add unit/integration tests for `Settings.telegram_webhook_secret`, `bot/webhook.py` (`/healthz`, `/webhook` valid/invalid/missing secret, disabled `/webhook` in polling mode), and `cli.bot()` sibling lifecycle in both modes — including the delivery loop, the listener or the poller dying, each ending the bot with its own error and the others stopped.
- Update `deploy/ansible/e2e.sh` (plus `e2e_telegram.py` `setWebhook` stub handler, and `e2e_webhook.py`, which asks the listener from a pod the suite alone brings to its port) to verify `GET /healthz` on `:8080`, `POST /webhook` secret enforcement and `/status` delivery in webhook mode, and `tasks_from=webhook` against the Bot API stub without Traefik CRDs — reading back from the stub that the webhook came off before it was put on.
- Of the rules the operator decided after the first verification (Decisions 4, 5 and 7), in `tests/test_deploy_role_webhook.py` and `tests/test_deploy_role_run.py`: the registration's deletion and what a refused one does; a deploy telling Telegram first where the route goes, and never calling where none stands or in check mode; a route refused where Telegram is not collected and without an issuer; and the route's objects of other kinds retired where the cluster has them, with the TLS Secret, and named in no deletion where it has not.

### 7. A deploy that takes the route away tells Telegram first (`deploy/ansible/itgraph/tasks/deploy.yml`)

Decided by the operator on 2026-12-13, with the refusals and the retirements of Decision 4 and the deletion of Decision 5.

- Where the inputs give no route and `Ingress/itgraph-bot` is on the cluster, the run calls `deleteWebhook` through `tasks/webhook_call.yml` before it applies the bot. Telegram serves nothing to `getUpdates` while a webhook stands, and the bot's new template polls. A deletion Telegram refuses stops the run there, with the route as it was and its webhook with it.
- Whether the route stands is read by `tasks/bot_route.yml` — `kubectl get ingress itgraph-bot -o name --ignore-not-found` — under the lock, since the run that held it before may have put the route on or taken it away. A check, which takes no lock, reads the same task to say what a run would; and nothing is asked of a namespace that does not exist yet.
- Not in check mode, where a run makes no request; and not where no route stands — a test environment, the end-to-end cluster, and every run after the route is gone make no call of the Bot API. A deploy never calls `setWebhook`.
- The call is made from wherever the role runs, as the registration's is.

## Risks / Trade-offs

- [The role deletes a `Middleware` and a `Certificate` it once rendered.] → Only on a cluster that says it has their kinds, asked first, and once the route's `Ingress` is gone with them: nothing routes through either by then, and a route given again renders both anew, with a certificate asked for afresh.
- [Taking the route away puts the bot back on polling while its webhook is registered, and `getUpdates` does not work while one is.] → The same run calls `deleteWebhook` before the bot's new template is applied (Decision 7). The stand-in of the suite hands updates to `getUpdates` regardless, and its cluster never has a route, so `e2e.sh` does not stand in for that step: the role's tests do, against the stand-in.
- [A registration Telegram refuses.] → The webhook came off first, so none is left: for an address or a token that is no longer the bot's there is nothing to post to, and the bot takes no update until a registration succeeds. Alerts are delivered throughout.
- [Turning on `itgraph_public_host` + `itgraph_webhook_secret` disables polling immediately on deploy before Telegram's webhook is registered.] → Runbook documents running the role's `webhook` registration (`tasks/webhook.yml`) right after deploying webhook config (`drop_pending` optional on first setup); alerts continue delivering without interruption regardless of inbound updates.
- [`SimpleRequestHandler` default `handle_in_background=True` could return HTTP `200` slightly before a handler reply finishes.] → Shutdown awaits tracked background tasks cleanly; matches aiogram best practices so Telegram retries are avoided when replies take >1s.

## Migration Plan

1. Implement code, role changes, docs, and pass `make validate` + `make test-e2e`.
2. Tag and release; pin the new version in the infrastructure repository.
3. Deploy first to `test` environment (keeping `itgraph_public_host: ""` and `itgraph_webhook_secret: ""`): verifies polling + `/healthz` probes + `Service/itgraph-bot` without Ingress.
4. Add `itgraph_public_host`, `itgraph_webhook_secret`, `itgraph_cluster_issuer`, webhook registration, and external `/healthz` verification in the infrastructure repository, deploy to production, run webhook registration (`drop_pending=true`) once, and confirm `/status` works over webhook and `https://<host>/itgraph/healthz` answers `200`.

## Not covered by the requirements

Chosen in this design, not specified upfront by the operator:
- `aiohttp.web` + aiogram's `SimpleRequestHandler` (`src/itgraph/bot/webhook.py`), promoting `aiohttp` to direct dependencies in `pyproject.toml`, and `handle_in_background=True` with shutdown task draining (Decision 1).
- The token compared as bytes by a subclass of aiogram's handler, where a header outside ASCII otherwise raises a `500` (found while implementing: aiogram 3.30.0's `verify_secret` passes both to `secrets.compare_digest` as text); and the listener's access log off, for the probes' sake (Decision 1).
- Ordering `check_chats` before binding `:8080` so `/healthz` never returns `200` with an unreachable chat, and a dead poller not asked to stop, so that what killed it is what exits the bot (Decision 2).
- Treating blank `TELEGRAM_WEBHOOK_SECRET` as unset while failing malformed non-blank secrets at settings load (Decision 3).
- Probe timings on `Deployment/itgraph-bot`, and placing Ingress/CRD objects in `templates/bot.yaml.j2` (Decision 4).
- `tasks/webhook_inputs.yml`, the forms of a route read by a deploy and by a registration from one place, and each of those rules a task of its own under `no_log: true` (Decision 4).
- The registration's: refusing check mode, `ansible.builtin.uri` as what calls the Bot API, being changed on a `200`, and cutting the token and the secret out of what it repeats of Telegram (Decision 5).
- Exact `tasks/webhook.yml` API payload (`allowed_updates: ["message", "callback_query"]`) and `itgraph_tg_api` base normalization (Decision 5).

Not among these, being the operator's own decisions of 2026-12-13 after the first verification: a route refused where Telegram is not collected and without an issuer; the route's objects of other kinds, with the TLS Secret, retired where the cluster has them; the registration's `deleteWebhook` before `setWebhook`; and a deploy that takes the route away calling `deleteWebhook` itself, never in check mode. How each is made is in Decisions 4, 5 and 7.
