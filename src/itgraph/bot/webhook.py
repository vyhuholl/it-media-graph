"""The bot's HTTP listener: its health check, and Telegram's way in.

One port, and two paths at most on it. ``GET /healthz`` is what the
cluster's probes ask for, and it reads nothing: an answer that depended
on the database would turn a restart of the database into a restart of
the bot too, which is a cascade with nothing to gain by it. ``POST
/webhook`` is where Telegram pushes updates, and it exists only where a
webhook secret is configured — without one nothing is answered there and
the bot takes its updates by long polling.

Nothing of Prometheus's is served here. The series have a port and a
process of their own, in ``metrics.serve``.
"""

import asyncio
import logging
import secrets

from aiogram import Bot, Dispatcher
from aiogram.webhook.aiohttp_server import SimpleRequestHandler
from aiohttp import web

__all__ = ["BOT_HTTP_PORT", "build_webhook_app", "serve_bot"]

logger = logging.getLogger(__name__)

BOT_HTTP_PORT = 8080


async def _healthz(request: web.Request) -> web.Response:
    return web.Response(text="ok\n")


class _Webhook(SimpleRequestHandler):
    """aiogram's intake of updates, comparing the token as bytes.

    Its own comparison takes the two tokens as text, and text with a
    character outside ASCII in it — which a request from anywhere may
    carry — raises instead of comparing: a 500 and a traceback in the
    log for what is one more wrong token. As bytes, every wrong token is
    the same 401.
    """

    def verify_secret(self, telegram_secret_token: str, bot: Bot) -> bool:
        secret = self.secret_token
        assert secret is not None  # never registered without one
        # As aiohttp decoded the header, which keeps what it could not.
        return secrets.compare_digest(
            telegram_secret_token.encode("utf-8", "surrogateescape"),
            secret.encode("ascii"),
        )

    async def close(self) -> None:
        """Let the updates still being handled finish first.

        An update is answered before its handler has run: Telegram is
        told at once and the handler goes on, so that a slow reply does
        not make Telegram send the update again. A session closed under
        a handler in flight is a reply that fails on its way out. This is
        the shutdown hook ``register`` adds, so it is what runs before
        the session is closed.

        What a handler raised has been logged by aiogram by then, and
        raised again it would fail the shutdown: collected here, and
        counted.
        """
        pending = [*self._background_feed_update_tasks]
        if pending:
            logger.info(
                "waiting for %d update(s) still being handled", len(pending)
            )
            for outcome in await asyncio.gather(
                *pending, return_exceptions=True
            ):
                if isinstance(outcome, BaseException):
                    logger.warning(
                        "an update's handling ended with %s as the bot stopped",
                        type(outcome).__name__,
                    )
        await super().close()


def build_webhook_app(
    dispatcher: Dispatcher,
    bot: Bot,
    *,
    secret: str | None = None,
    handle_in_background: bool = True,
) -> web.Application:
    """The health check, and the webhook where a secret is given.

    ``secret`` is what Telegram sends back in
    ``X-Telegram-Bot-Api-Secret-Token`` once the webhook is registered
    with it. A request without the header, or with another token in it,
    is refused before any handler runs. Without a secret there is no
    route to refuse on.
    """
    app = web.Application()
    app.router.add_get("/healthz", _healthz, allow_head=False)
    if secret is not None:
        _Webhook(
            dispatcher,
            bot,
            handle_in_background=handle_in_background,
            secret_token=secret,
        ).register(app, "/webhook")
    return app


async def serve_bot(
    dispatcher: Dispatcher,
    bot: Bot,
    *,
    stop: asyncio.Event,
    secret: str | None = None,
    host: str = "0.0.0.0",
    port: int = BOT_HTTP_PORT,
    bound: asyncio.Future[int] | None = None,
) -> None:
    """Listen until ``stop`` is set, then stop cleanly.

    ``bound`` receives the port taken. Stopping drains the handlers in
    flight and closes the bot's session, so a caller closing it again
    closes nothing.
    """
    runner = web.AppRunner(
        build_webhook_app(dispatcher, bot, secret=secret),
        # Off: the probes ask for the health check every few seconds,
        # and a line each would be most of what the bot logs.
        access_log=None,
    )
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
        taken = int(runner.addresses[0][1])
        if bound is not None:
            bound.set_result(taken)
        logger.info(
            "serving the bot on port %d (%s)",
            taken,
            "webhook" if secret is not None else "polling",
        )
        await stop.wait()
    finally:
        await runner.cleanup()
