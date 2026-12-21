"""The role's `webhook` entry point, run against the Bot API's stand-in.

The stand-in is the end-to-end suite's, `deploy/ansible/e2e_telegram.py`, served
on an address of the test's own: what the role asked of the Bot API is read back
from it. Of the network, that loopback socket alone; and no cluster.
"""

import importlib.util
import json
import sys
import threading
import urllib.request
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from roleharness import ANSIBLE_DIR, INPUTS, Run, rule, run_role
from test_deploy_role_run import (
    HEAD,
    deleted,
    marks_set,
    standing,
    whole_run_rules,
)

# Spelled out, as every fake secret in the suite is. The token is set A's.
HOST = "bot.example-invalid"
SECRET = "test-webhook-secret-for-the-role"
TOKEN: str = yaml.safe_load((INPUTS / "a.yml").read_text())[
    "itgraph_bot_token"
]
ADDRESS = f"https://{HOST}/itgraph/webhook"


def load_stand_in() -> ModuleType:
    """The stand-in as a module. In the cluster it runs as a script and is
    never imported, so it is read here from its path, and nothing of reading
    it is written beside it."""
    path = ANSIBLE_DIR / "e2e_telegram.py"
    spec = importlib.util.spec_from_file_location("e2e_telegram", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


@dataclass
class Telegram:
    """The stand-in as a test reaches it: its address, and what it was asked."""

    module: ModuleType
    address: str

    @property
    def route(self) -> dict[str, Any]:
        """A routed bot, its webhook to be registered against this stand-in."""
        return {
            "itgraph_public_host": HOST,
            "itgraph_webhook_secret": SECRET,
            "itgraph_tg_api": self.address,
        }

    def registered(self) -> list[dict[str, Any]]:
        """Each `setWebhook` the role asked for, with what it asked."""
        with self.module.lock:
            return [
                dict(call["fields"])
                for call in self.module.calls
                if call["method"] == "setWebhook"
            ]

    def asked(self) -> list[str]:
        """What the role asked of the bot's webhook, in the order it asked."""
        with self.module.lock:
            return [
                call["method"]
                for call in self.module.calls
                if call["method"]
                in ("getWebhookInfo", "deleteWebhook", "setWebhook")
            ]

    def seed_webhook(
        self,
        *,
        url: str = ADDRESS,
        allowed_updates: Sequence[str] = ("message", "callback_query"),
    ) -> None:
        """Pre-populate the stand-in's active webhook state."""
        request = urllib.request.Request(
            f"{self.address}/control/set-webhook",
            data=json.dumps(
                {"url": url, "allowed_updates": list(allowed_updates)}
            ).encode(),
            method="POST",
        )
        urllib.request.urlopen(request, timeout=10).read()

    def refuses(self, description: str, *, method: str = "setWebhook") -> None:
        """Have the stand-in refuse the next call of the webhook's in these words."""
        request = urllib.request.Request(
            f"{self.address}/control/refuse-webhook",
            data=json.dumps(
                {"method": method, "description": description}
            ).encode(),
            method="POST",
        )
        urllib.request.urlopen(request, timeout=10).read()


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> Iterator[Telegram]:
    """On an address of this process's alone. No proxy of the machine's may
    come between the role's request and it."""
    for name in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    module = load_stand_in()
    server = module.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), module.Handler
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield Telegram(module, f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()


def shown_neither(run: Run) -> None:
    """Not in anything a run printed, the bot's token nor the webhook's."""
    assert TOKEN not in run.output, "the bot's token"
    assert SECRET not in run.output, "the webhook's secret"


def test_the_webhook_is_registered_and_neither_token_nor_secret_is_shown(
    tmp_path: Path, telegram: Telegram
) -> None:
    """As Telegram takes it: what stood comes off, and then the address, the
    token each update is named by, and the updates the bot's handlers take.
    At the most verbose a run gets."""
    run = run_role(
        tmp_path, "webhook", extra=telegram.route, arguments=("-vvv",)
    )

    assert not run.failed, run.output
    assert telegram.asked() == ["deleteWebhook", "setWebhook"]
    assert telegram.registered() == [
        {
            "url": ADDRESS,
            "secret_token": SECRET,
            "allowed_updates": ["message", "callback_query"],
        }
    ]
    assert f"Telegram posts the bot's updates to {ADDRESS}" in run.output
    shown_neither(run)


@pytest.mark.parametrize(
    ("extra", "arguments", "dropped"),
    [
        ({"itgraph_webhook_drop_pending": True}, (), True),
        # As a command line gives it, which is text.
        ({}, ("-e", "itgraph_webhook_drop_pending=true"), True),
        ({}, ("-e", "itgraph_webhook_drop_pending=false"), False),
    ],
    ids=["set", "set-by-hand", "not-set"],
)
def test_the_updates_telegram_is_holding_are_dropped_only_where_asked(
    tmp_path: Path,
    telegram: Telegram,
    extra: dict[str, Any],
    arguments: tuple[str, ...],
    dropped: bool,
) -> None:
    """For a first registration alone, where nobody ever read them."""
    run = run_role(
        tmp_path,
        "webhook",
        extra={**telegram.route, **extra},
        arguments=arguments,
    )

    assert not run.failed, run.output
    [asked] = telegram.registered()
    assert asked.get("drop_pending_updates") is (True if dropped else None)
    assert (
        "The updates Telegram was holding for the bot are dropped."
        in run.output
    ) is dropped
    shown_neither(run)


@pytest.mark.parametrize(
    "description",
    [
        "Bad Request: bad webhook: An HTTPS URL must be provided for webhook",
        # Should Telegram ever hand a secret back, it is not handed on.
        f"Bad Request: {SECRET} is not a token it takes, {TOKEN}",
    ],
    ids=["refused", "echoing"],
)
def test_a_refusal_by_telegram_fails_saying_what_telegram_said(
    tmp_path: Path, telegram: Telegram, description: str
) -> None:
    telegram.refuses(description)

    run = run_role(tmp_path, "webhook", extra=telegram.route)

    assert run.failed
    assert "Telegram did not take the webhook: HTTP 400: Bad Request" in (
        run.output
    )
    assert f"The address it is given is {ADDRESS}" in run.output
    assert (
        "An HTTPS URL must be provided" in run.output
        or "is not a token" in (run.output)
    )
    # What stood came off first, and nothing was put in its place.
    assert telegram.asked() == ["deleteWebhook", "setWebhook"]
    shown_neither(run)


@pytest.mark.parametrize(
    "description",
    ["Bad Request: something went wrong", f"Bad Request: {TOKEN} {SECRET}"],
    ids=["refused", "echoing"],
)
def test_a_deletion_telegram_refuses_stops_before_anything_is_put_on(
    tmp_path: Path, telegram: Telegram, description: str
) -> None:
    """A webhook the role cannot take off is one it leaves standing, and
    says so: it does not put another over it and hope."""
    telegram.refuses(description, method="deleteWebhook")

    run = run_role(tmp_path, "webhook", extra=telegram.route)

    assert run.failed
    assert "Telegram did not let the webhook go: HTTP 400: Bad Request" in (
        run.output
    )
    assert "Nothing is put in its place" in run.output
    assert telegram.asked() == ["deleteWebhook"]
    shown_neither(run)


def test_an_api_that_does_not_answer_fails_saying_so(
    tmp_path: Path, telegram: Telegram
) -> None:
    """Nothing is listening on that port, so nothing answers the first call."""
    run = run_role(
        tmp_path,
        "webhook",
        extra={**telegram.route, "itgraph_tg_api": "http://127.0.0.1:1"},
    )

    assert run.failed
    assert (
        "Telegram did not let the webhook go: it did not answer" in run.output
    )
    shown_neither(run)


def test_a_webhook_is_registered_nowhere_that_does_not_collect(
    tmp_path: Path, telegram: Telegram
) -> None:
    """An environment that does not collect has no public route, and the
    registration reads that where a deploy does. Read with no default: where
    it is not said, the answer is not that it does."""
    refused = run_role(
        tmp_path,
        "webhook",
        extra={**telegram.route, "itgraph_tg_collection": False},
    )
    unsaid = yaml.safe_load((INPUTS / "a.yml").read_text())
    del unsaid["itgraph_tg_collection"]
    (tmp_path / "unsaid.yml").write_text(yaml.safe_dump(unsaid), "utf-8")
    silent = run_role(
        tmp_path,
        "webhook",
        inputs=str(tmp_path / "unsaid.yml"),
        extra={
            "itgraph_public_host": HOST,
            "itgraph_webhook_secret": SECRET,
            "itgraph_tg_api": telegram.address,
        },
    )

    for run in (refused, silent):
        assert run.failed, run.output
        assert "itgraph_tg_collection" in run.output
        assert "has a blank in it" not in run.output
        shown_neither(run)
    assert "itgraph_tg_collection is false" in refused.output
    assert telegram.asked() == []


@pytest.mark.parametrize(
    ("inputs", "says"),
    [
        ({"itgraph_public_host": HOST}, "Registering the webhook needs"),
        ({"itgraph_webhook_secret": SECRET}, "Registering the webhook needs"),
        (
            {
                "itgraph_public_host": HOST,
                "itgraph_webhook_secret": "has a blank in it and is long",
            },
            "itgraph_webhook_secret must be",
        ),
        (
            {
                "itgraph_public_host": HOST,
                "itgraph_webhook_secret": SECRET,
                "itgraph_public_path": "itgraph",
            },
            "itgraph_public_path must be",
        ),
        (
            {
                "itgraph_public_host": f"https://{HOST}/itgraph",
                "itgraph_webhook_secret": SECRET,
            },
            "itgraph_public_host must be a bare host name",
        ),
    ],
)
def test_a_route_that_is_malformed_is_refused_before_anything_is_asked(
    tmp_path: Path,
    telegram: Telegram,
    inputs: dict[str, Any],
    says: str,
) -> None:
    run = run_role(
        tmp_path,
        "webhook",
        extra={**inputs, "itgraph_tg_api": telegram.address},
    )

    assert run.failed
    assert says in run.output
    assert "has a blank in it and is long" not in run.output
    assert telegram.asked() == []
    shown_neither(run)


def test_the_registration_has_no_check_mode(
    tmp_path: Path, telegram: Telegram
) -> None:
    """Two calls, and nothing to read first."""
    run = run_role(
        tmp_path, "webhook", extra=telegram.route, arguments=("--check",)
    )

    assert run.failed
    assert "The registration has no check mode" in run.output
    assert telegram.asked() == []


def test_a_deploy_routes_the_bot_in_and_registers_its_webhook_once_settled(
    tmp_path: Path, telegram: Telegram
) -> None:
    """A deploy with a route queries getWebhookInfo and sets setWebhook once
    the bot has rolled out and settled, without deleting first or dropping
    pending updates."""
    run = run_role(
        tmp_path,
        "main",
        rules=[rule("^diff ", rc=1), *whole_run_rules(version="a89cb273f885")],
        extra={
            **telegram.route,
            "itgraph_cluster_issuer": "letsencrypt",
            "itgraph_webhook_drop_pending": True,
            "__itgraph_now_hour": 12,
        },
    )

    assert not run.failed, run.output
    applied = [
        document
        for call in run.called("apply")
        for document in yaml.safe_load_all(call["stdin"])
        if document
    ]
    assert {"Ingress", "Middleware", "Certificate"} <= {
        document["kind"] for document in applied
    }
    assert telegram.asked() == ["getWebhookInfo", "setWebhook"]
    assert telegram.registered() == [
        {
            "url": ADDRESS,
            "secret_token": SECRET,
            "allowed_updates": ["message", "callback_query"],
        }
    ]
    assert (
        run.output.index("Apply the bot")
        < run.output.index("Assert none of them restarted")
        < run.output.index("Read the bot's webhook from Telegram")
        < run.output.index("Register the bot's webhook with Telegram")
    )
    shown_neither(run)


def test_an_unchanged_deploy_checks_the_webhook_and_makes_no_write(
    tmp_path: Path, telegram: Telegram
) -> None:
    """When manifests are unchanged and Telegram already matches, getWebhookInfo
    is read-only and no setWebhook runs."""
    telegram.seed_webhook()
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(version=HEAD, marks=marks_set()),
        extra={
            **telegram.route,
            "itgraph_cluster_issuer": "letsencrypt",
            "__itgraph_now_hour": 12,
        },
    )

    assert not run.failed, run.output
    assert run.called("apply") == []
    assert run.called("scale") == []
    assert run.called("patch") == []
    assert "restarted: none" in run.output
    assert telegram.asked() == ["getWebhookInfo"]
    assert telegram.registered() == []
    read_section = run.output.split(
        "TASK [itgraph : Read the bot's webhook from Telegram]"
    )[1].split("TASK [itgraph : Register the bot's webhook with Telegram]")[0]
    assert "ok: [localhost]" in read_section
    assert "changed: [localhost]" not in read_section
    register_section = run.output.split(
        "TASK [itgraph : Register the bot's webhook with Telegram]"
    )[1].split("TASK [itgraph : Report]")[0]
    assert "skipping: [localhost]" in register_section
    shown_neither(run)


@pytest.mark.parametrize(
    ("bot_diff_rc", "seed"),
    [
        # Telegram holds no webhook (or wrong URL/updates) while manifests stayed unchanged.
        (0, {"url": "", "allowed_updates": ()}),
        (0, {"url": "https://other.example-invalid/itgraph/webhook"}),
        (0, {"allowed_updates": ("message",)}),
        # `bot` stream changed (e.g. rotated secret): setWebhook runs even if URL matches.
        (
            1,
            {"url": ADDRESS, "allowed_updates": ("message", "callback_query")},
        ),
    ],
    ids=["missing", "wrong-url", "wrong-updates", "bot-changed"],
)
def test_a_deploy_sets_the_webhook_when_registration_differs_or_bot_changed(
    tmp_path: Path,
    telegram: Telegram,
    bot_diff_rc: int,
    seed: dict[str, Any],
) -> None:
    telegram.seed_webhook(**seed)
    rules = [
        *([rule("^diff ", rc=1)] if bot_diff_rc else []),
        *whole_run_rules(
            version="a89cb273f885" if bot_diff_rc else HEAD,
            marks=marks_set() if not bot_diff_rc else "",
        ),
    ]
    run = run_role(
        tmp_path,
        "main",
        rules=rules,
        extra={
            **telegram.route,
            "itgraph_cluster_issuer": "letsencrypt",
            "__itgraph_now_hour": 12,
        },
    )

    assert not run.failed, run.output
    assert telegram.asked() == ["getWebhookInfo", "setWebhook"]
    assert len(telegram.registered()) == 1
    shown_neither(run)


def test_a_check_with_a_route_asks_nothing_of_telegram(
    tmp_path: Path, telegram: Telegram
) -> None:
    """Check mode with webhook configured never calls getWebhookInfo or setWebhook."""
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            rule("get namespace itgraph", "namespace/itgraph"),
        ],
        extra={
            **telegram.route,
            "itgraph_cluster_issuer": "letsencrypt",
        },
        arguments=("--check",),
    )

    assert not run.failed, run.output
    assert "A run with the bot's route reads Telegram's webhook" in run.output
    assert telegram.asked() == []
    assert run.changing() == []
    shown_neither(run)


def test_a_deploy_scrubs_secrets_if_telegram_refuses_auto_set_webhook(
    tmp_path: Path, telegram: Telegram
) -> None:
    telegram.refuses(
        f"Bad Request: {SECRET} bad cert {TOKEN}", method="setWebhook"
    )

    run = run_role(
        tmp_path,
        "main",
        rules=[rule("^diff ", rc=1), *whole_run_rules(version="a89cb273f885")],
        extra={
            **telegram.route,
            "itgraph_cluster_issuer": "letsencrypt",
            "__itgraph_now_hour": 12,
        },
    )

    assert run.failed
    assert "Telegram did not take the webhook: HTTP 400: Bad Request" in (
        run.output
    )
    assert telegram.asked() == ["getWebhookInfo", "setWebhook"]
    shown_neither(run)


# The bot's route standing on a cluster whose inputs no longer give one: the
# Ingress is read under the lock, and stands when what has left the templates is.
ROUTE_STANDS = (
    rule("get ingress itgraph-bot", "ingress.networking.k8s.io/itgraph-bot"),
    standing("ingress.networking.k8s.io/itgraph-bot"),
)
A_DEPLOY = (rule("^diff ", rc=1), *whole_run_rules(version="a89cb273f885"))


def test_a_deploy_that_takes_the_route_away_tells_telegram_first(
    tmp_path: Path, telegram: Telegram
) -> None:
    """Before anything is changed, and before the bot is put on polling —
    which Telegram serves nothing while a webhook stands. What stands is read
    under the lock, since the run that held it before may have changed it."""
    run = run_role(
        tmp_path,
        "main",
        rules=[*ROUTE_STANDS, *A_DEPLOY],
        extra={"itgraph_tg_api": telegram.address, "__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert telegram.asked() == ["deleteWebhook"]
    looked = run.output.index("Look for the bot's route")
    told = run.output.index("Tell Telegram the route is gone")
    assert (
        run.output.index("Take the lock")
        < looked
        < told
        < run.output.index("Apply the bot")
    )
    assert "ingress.networking.k8s.io/itgraph-bot" in deleted(run)
    shown_neither(run)


def test_a_deploy_where_no_route_stands_calls_telegram_of_no_webhook(
    tmp_path: Path, telegram: Telegram
) -> None:
    """A test environment, a cluster that never had a route, and every run
    after one is gone: the Bot API is asked nothing."""
    run = run_role(
        tmp_path,
        "main",
        rules=A_DEPLOY,
        extra={"itgraph_tg_api": telegram.address, "__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert telegram.asked() == []


def test_a_deploy_whose_deletion_telegram_refuses_leaves_the_route_as_it_is(
    tmp_path: Path, telegram: Telegram
) -> None:
    """The route stays, with its webhook: the bot is not put on polling to be
    served nothing."""
    telegram.refuses("Bad Request: not just now", method="deleteWebhook")

    run = run_role(
        tmp_path,
        "main",
        rules=[*ROUTE_STANDS, *A_DEPLOY],
        extra={"itgraph_tg_api": telegram.address, "__itgraph_now_hour": 12},
    )

    assert run.failed
    assert (
        "Telegram did not let the webhook go: HTTP 400: Bad Request"
        in run.output
    )
    assert "stopped with the route as it is" in run.output
    assert telegram.asked() == ["deleteWebhook"]
    assert "Apply the bot" not in run.output
    assert not run.called("delete", "ingress")


def test_a_check_says_it_would_tell_telegram_and_asks_nothing(
    tmp_path: Path, telegram: Telegram
) -> None:
    """A request a run would make is not a diff of the cluster's objects."""
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            rule("get namespace itgraph", "namespace/itgraph"),
            *ROUTE_STANDS,
        ],
        extra={"itgraph_tg_api": telegram.address},
        arguments=("--check",),
    )

    assert not run.failed, run.output
    assert "a run would take it away, telling Telegram first" in run.output
    assert telegram.asked() == []
    assert run.changing() == []


def test_stand_in_answers_and_records_edit_and_callback_methods(
    telegram: Telegram,
) -> None:
    def post(method: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{telegram.address}/bot{TOKEN}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    edited = post(
        "editMessageText",
        {"chat_id": 123, "message_id": 7, "text": "updated"},
    )
    assert edited["ok"] is True
    assert edited["result"]["message_id"] == 7
    assert edited["result"]["text"] == "updated"

    markup_edit = post(
        "editMessageReplyMarkup",
        {"chat_id": 123, "message_id": 7},
    )
    assert markup_edit["ok"] is True
    assert markup_edit["result"]["message_id"] == 7

    answered = post(
        "answerCallbackQuery",
        {"callback_query_id": "cb1", "text": "ok"},
    )
    assert answered == {"ok": True, "result": True}

    with telegram.module.lock:
        methods = [call["method"] for call in telegram.module.calls]
    assert methods == [
        "editMessageText",
        "editMessageReplyMarkup",
        "answerCallbackQuery",
    ]
