"""The role's MCP server objects, validation rules, TLS reuse, and route cleanup.

No network and no cluster: rendered objects and whole runs against the stub
`kubectl`.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
import yaml
from roleharness import INPUTS, render_set, rule, run_role
from test_deploy_role import (
    SECRET_KEYS,
    containers,
    everything,
    keys_of,
    keys_read,
    named,
    of,
    pods,
)
from test_deploy_role_run import (
    HEAD,
    deleted,
    marks_set,
    standing,
    whole_run_rules,
)

BOT_HOST = "bot.example-invalid"
MCP_HOST = "mcp.example-invalid"
WEBHOOK_SECRET = "test-webhook-secret-for-mcp-role"
TRAEFIK = "middlewares.traefik.io"
CERT_MANAGER = "certificates.cert-manager.io"

BOT_ROUTE = {
    "itgraph_public_host": BOT_HOST,
    "itgraph_webhook_secret": WEBHOOK_SECRET,
    "itgraph_cluster_issuer": "letsencrypt",
}
MCP_ROUTE = {
    "itgraph_mcp_public_host": MCP_HOST,
    "itgraph_cluster_issuer": "letsencrypt",
}
SHARED_ROUTE = {
    **BOT_ROUTE,
    "itgraph_mcp_public_host": BOT_HOST,
    "itgraph_mcp_public_path": "/itgraph-mcp",
}
SHARED_ROOT_ROUTE = {**SHARED_ROUTE, "itgraph_mcp_public_path": ""}
MCP_SERVICE = {"name": "itgraph-mcp", "port": {"name": "http"}}

MCP_ROUTE_BUILT_IN = (
    "ingress.networking.k8s.io/itgraph-mcp",
    "networkpolicy.networking.k8s.io/itgraph-mcp-ingress",
)
# Of kinds not every cluster has, as `kubectl get` names them: the middleware
# of the route's path, and the certificate a name of its own brings.
MCP_MIDDLEWARE = "middlewares.traefik.io/mcp-strip-prefix"
MCP_ROUTE_CRDS = (
    MCP_MIDDLEWARE,
    "certificates.cert-manager.io/itgraph-mcp-tls",
    "secret/itgraph-mcp-tls",
)
# What a shared host leaves behind of a route that had a name of its own.
STALE_MCP_CERT = MCP_ROUTE_CRDS[1:]


def _annotation(streams: dict[str, list[dict[str, Any]]], name: str) -> str:
    obj = named(everything(streams), "Deployment", name)
    checksum: str = obj["spec"]["template"]["metadata"]["annotations"][
        "itgraph/config-checksum"
    ]
    return checksum


@contextmanager
def _fake_telegram_api() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            body = json.dumps(
                {
                    "ok": True,
                    "result": {"url": ""}
                    if self.path.endswith("/getWebhookInfo")
                    else True,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("env_set", ("a", "b"))
def test_mcp_service_runs_isolated_in_every_environment(
    tmp_path: Path, env_set: str
) -> None:
    streams = render_set(env_set, tmp_path / env_set)
    objects = everything(streams)

    dep = named(objects, "Deployment", "itgraph-mcp")
    assert dep["spec"]["replicas"] == 1
    assert dep["spec"]["strategy"]["type"] == "Recreate"
    tmpl = dep["spec"]["template"]
    assert tmpl["metadata"]["labels"] == {
        "app": "itgraph-mcp",
        "itgraph/database": "true",
    }
    [container] = containers(tmpl["spec"])
    assert container["args"] == ["mcp"]
    assert container["ports"] == [{"name": "http", "containerPort": 8080}]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"] == {
            "path": "/healthz",
            "port": "http",
        }
    assert container["resources"] == {
        "requests": {"cpu": "100m", "memory": "1Gi"},
        "limits": {"cpu": 2, "memory": "2Gi"},
    }
    env = {item["name"]: item["value"] for item in container["env"]}
    assert env == {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}

    svc = named(objects, "Service", "itgraph-mcp")["spec"]
    assert svc["type"] == "ClusterIP"
    assert svc["selector"] == {"app": "itgraph-mcp"}
    assert svc["ports"] == [{"name": "http", "port": 80, "targetPort": "http"}]

    secret = named(objects, "Secret", "itgraph-mcp")["stringData"]
    assert list(secret) == ["DATABASE_URL"]
    assert secret["DATABASE_URL"].startswith(
        "postgresql+asyncpg://itgraph_mcp:"
    )

    keys = keys_of(objects, "Deployment", "itgraph-mcp")
    assert keys & SECRET_KEYS == set()
    inputs = yaml.safe_load((INPUTS / f"{env_set}.yml").read_text())
    reader_pw = inputs["itgraph_reader_postgres_password"]
    if reader_pw:
        assert reader_pw not in json.dumps(secret)

    # No route configured: no Ingress, Middleware, Certificate, or MCP ingress NP.
    assert not of(objects, "Ingress")
    assert not of(objects, "Middleware")
    assert not of(objects, "Certificate")
    assert not [
        p
        for p in of(objects, "NetworkPolicy")
        if p["metadata"]["name"] == "itgraph-mcp-ingress"
    ]
    assert (
        "MCP_PUBLIC_URL"
        not in named(objects, "ConfigMap", "itgraph-config")["data"]
    )


def test_mcp_password_and_limits_restart_only_itgraph_mcp(
    tmp_path: Path,
) -> None:
    base = render_set("a", tmp_path / "base")
    pw_changed = render_set(
        "a",
        tmp_path / "pw",
        extra={"itgraph_mcp_postgres_password": "fakeAnotherMcpPasswordAaa"},
    )
    limit_changed = render_set(
        "a",
        tmp_path / "limit",
        extra={
            "itgraph_mcp_daily_vector_limit": 75,
            "itgraph_mcp_max_concurrent_vector": 3,
        },
    )

    for variant in (pw_changed, limit_changed):
        assert _annotation(variant, "itgraph-mcp") != _annotation(
            base, "itgraph-mcp"
        )
        for other in (
            "itgraph-watch",
            "itgraph-bot",
            "itgraph-metrics",
            "itgraph-proxy",
            "itgraph-proxy-youtube",
        ):
            assert _annotation(variant, other) == _annotation(base, other), (
                other
            )

    cfg = named(everything(limit_changed), "ConfigMap", "itgraph-config")[
        "data"
    ]
    assert cfg["MCP_DAILY_VECTOR_LIMIT"] == "75"
    assert cfg["MCP_MAX_CONCURRENT_VECTOR"] == "3"


def test_mcp_route_separate_host_exposes_exact_paths_and_own_cert(
    tmp_path: Path,
) -> None:
    streams = render_set("a", tmp_path / "sep", extra=MCP_ROUTE)
    objects = everything(streams)

    ingress = named(objects, "Ingress", "itgraph-mcp")
    [rule_spec] = ingress["spec"]["rules"]
    assert rule_spec["host"] == MCP_HOST
    assert [
        (p["path"], p["pathType"], p["backend"]["service"])
        for p in rule_spec["http"]["paths"]
    ] == [
        ("/itgraph-mcp/mcp", "Exact", MCP_SERVICE),
        ("/itgraph-mcp/healthz", "Exact", MCP_SERVICE),
    ]
    assert ingress["spec"]["tls"] == [
        {"hosts": [MCP_HOST], "secretName": "itgraph-mcp-tls"}
    ]
    assert (
        ingress["metadata"]["annotations"][
            "traefik.ingress.kubernetes.io/router.middlewares"
        ]
        == "itgraph-mcp-strip-prefix@kubernetescrd"
    )
    assert named(objects, "Middleware", "mcp-strip-prefix")["spec"][
        "stripPrefix"
    ]["prefixes"] == ["/itgraph-mcp"]
    assert named(objects, "Certificate", "itgraph-mcp-tls")["spec"] == {
        "secretName": "itgraph-mcp-tls",
        "issuerRef": {"name": "letsencrypt", "kind": "ClusterIssuer"},
        "dnsNames": [MCP_HOST],
    }
    policy = named(objects, "NetworkPolicy", "itgraph-mcp-ingress")
    assert policy["spec"]["podSelector"] == {
        "matchLabels": {"app": "itgraph-mcp"}
    }
    assert policy["spec"]["ingress"][0]["ports"] == [
        {"protocol": "TCP", "port": 8080}
    ]
    assert named(objects, "NetworkPolicy", "itgraph-acme-solver")
    assert (
        named(objects, "ConfigMap", "itgraph-config")["data"]["MCP_PUBLIC_URL"]
        == f"https://{MCP_HOST}/itgraph-mcp/mcp"
    )
    # Bot gets MCP_PUBLIC_URL in envFrom via ConfigMap; watch/metrics/proxies do not restart.
    base = render_set("a", tmp_path / "base")
    assert _annotation(streams, "itgraph-bot") != _annotation(
        base, "itgraph-bot"
    )
    for other in (
        "itgraph-watch",
        "itgraph-metrics",
        "itgraph-mcp",
        "itgraph-proxy",
    ):
        assert _annotation(streams, other) == _annotation(base, other), other


def test_mcp_route_shared_host_reuses_bot_tls_certificate(
    tmp_path: Path,
) -> None:
    streams = render_set("a", tmp_path / "shared", extra=SHARED_ROUTE)
    objects = everything(streams)

    ingress = named(objects, "Ingress", "itgraph-mcp")
    assert ingress["spec"]["tls"] == [
        {"hosts": [BOT_HOST], "secretName": "itgraph-bot-tls"}
    ]
    certs = [c["metadata"]["name"] for c in of(objects, "Certificate")]
    assert certs == ["itgraph-bot-tls"]
    # Neither MCP secret nor bot secret leaks across pods.
    mcp_keys = keys_read(
        objects,
        containers(
            named(objects, "Deployment", "itgraph-mcp")["spec"]["template"][
                "spec"
            ]
        )[0],
    )
    assert "TELEGRAM_WEBHOOK_SECRET" not in mcp_keys
    for _, _, spec in pods(objects):
        for c in containers(spec):
            assert "itgraph_mcp_postgres_password" not in json.dumps(c)


def test_mcp_route_at_the_hosts_root_exposes_the_server_s_own_paths(
    tmp_path: Path,
) -> None:
    streams = render_set("a", tmp_path / "root", extra=SHARED_ROOT_ROUTE)
    objects = everything(streams)

    ingress = named(objects, "Ingress", "itgraph-mcp")
    [rule_spec] = ingress["spec"]["rules"]
    assert [
        (p["path"], p["pathType"], p["backend"]["service"])
        for p in rule_spec["http"]["paths"]
    ] == [
        ("/mcp", "Exact", MCP_SERVICE),
        ("/healthz", "Exact", MCP_SERVICE),
    ]
    # Nothing comes off on the way in: no middleware of the route's is rendered
    # or named. (The bot's own strip-prefix stands, for the bot's path.)
    assert (
        "traefik.ingress.kubernetes.io/router.middlewares"
        not in ingress["metadata"]["annotations"]
    )
    assert "mcp-strip-prefix" not in [
        m["metadata"]["name"] for m in of(objects, "Middleware")
    ]
    assert (
        named(objects, "ConfigMap", "itgraph-config")["data"]["MCP_PUBLIC_URL"]
        == f"https://{BOT_HOST}/mcp"
    )


@pytest.mark.parametrize(
    ("inputs_name", "extra", "says"),
    [
        ("b", MCP_ROUTE, "itgraph_tg_collection is false"),
        ("a", {"itgraph_mcp_public_host": MCP_HOST}, "itgraph_cluster_issuer"),
        (
            "a",
            {**MCP_ROUTE, "itgraph_ingress_labels": {}},
            "itgraph_ingress_labels",
        ),
        (
            "a",
            {"itgraph_mcp_public_path": "itgraph-mcp"},
            "itgraph_mcp_public_path must be",
        ),
        (
            "a",
            {"itgraph_mcp_public_path": "/itgraph/mcp"},
            "itgraph_mcp_public_path must be",
        ),
        (
            "a",
            {"itgraph_mcp_public_path": "/"},
            "itgraph_mcp_public_path must be",
        ),
        (
            "a",
            {
                **MCP_ROUTE,
                "itgraph_mcp_public_host": f"https://{MCP_HOST}/mcp",
            },
            "itgraph_mcp_public_host must be a bare host name",
        ),
        (
            "a",
            {**SHARED_ROUTE, "itgraph_mcp_public_path": "/itgraph"},
            "itgraph_mcp_public_path must differ",
        ),
        (
            "a",
            {"itgraph_mcp_postgres_password": "short"},
            "itgraph_mcp_postgres_password",
        ),
        ("a", {"itgraph_mcp_daily_vector_limit": 0}, "MCP daily limit"),
        ("a", {"itgraph_mcp_daily_transcript_limit": 0}, "MCP daily limit"),
        ("a", {"itgraph_mcp_daily_read_limit": 0}, "MCP daily limit"),
        ("a", {"itgraph_mcp_rate_per_minute": 0}, "MCP daily limit"),
        ("a", {"itgraph_mcp_vector_rate_per_minute": 0}, "MCP daily limit"),
        ("a", {"itgraph_mcp_max_concurrent_vector": 0}, "MCP daily limit"),
        (
            "a",
            {
                "itgraph_mcp_rate_per_minute": 5,
                "itgraph_mcp_vector_rate_per_minute": 6,
            },
            "itgraph_mcp_vector_rate_per_minute",
        ),
    ],
)
def test_bad_mcp_inputs_fail_before_any_cluster_call(
    tmp_path: Path, inputs_name: str, extra: dict[str, Any], says: str
) -> None:
    run = run_role(tmp_path, "main", inputs=inputs_name, extra=extra)
    assert run.failed
    assert says in run.output
    assert run.calls == []


@pytest.mark.parametrize(
    (
        "extra",
        "has",
        "stands",
        "expect_asked",
        "expect_deleted",
        "expect_api_resources",
    ),
    [
        # Neither route configured: MCP route objects (and acme-solver) are removed.
        (
            {},
            (TRAEFIK, CERT_MANAGER),
            MCP_ROUTE_BUILT_IN
            + MCP_ROUTE_CRDS
            + ("networkpolicy.networking.k8s.io/itgraph-acme-solver",),
            MCP_ROUTE_CRDS,
            MCP_ROUTE_BUILT_IN
            + MCP_ROUTE_CRDS
            + ("networkpolicy.networking.k8s.io/itgraph-acme-solver",),
            True,
        ),
        # Shared host: the separate MCP cert and secret are asked for and deleted
        # where they stand; the middleware of its path and the Ingress stay.
        (
            SHARED_ROUTE,
            (TRAEFIK, CERT_MANAGER),
            STALE_MCP_CERT,
            STALE_MCP_CERT,
            STALE_MCP_CERT,
            True,
        ),
        # Shared host, the route moved to the host's root: the middleware its path
        # needed has left the templates too, and is asked for and deleted where
        # it stands.
        (
            SHARED_ROOT_ROUTE,
            (TRAEFIK, CERT_MANAGER),
            (MCP_MIDDLEWARE,),
            MCP_ROUTE_CRDS,
            (MCP_MIDDLEWARE,),
            True,
        ),
        # Separate hosts for both bot and MCP: nothing retired of routes, no api-resources call.
        (
            {**BOT_ROUTE, **MCP_ROUTE},
            (TRAEFIK, CERT_MANAGER),
            (),
            (),
            (),
            False,
        ),
    ],
    ids=[
        "mcp-removed",
        "shared-host-cleans-old-cert",
        "root-path-retires-its-middleware",
        "both-separate",
    ],
)
def test_mcp_route_cleanup_matches_declared_state(
    tmp_path: Path,
    extra: dict[str, Any],
    has: tuple[str, ...],
    stands: tuple[str, ...],
    expect_asked: tuple[str, ...],
    expect_deleted: tuple[str, ...],
    expect_api_resources: bool,
) -> None:
    """Of the kinds not every cluster has, the run asks by name for what the
    inputs no longer give — and no other — where the cluster has the kind, and
    deletes what the read then names as standing."""

    with (
        _fake_telegram_api()
        if "itgraph_public_host" in extra
        else nullcontext() as api_base
    ):
        run_extra: dict[str, Any] = {**extra, "__itgraph_now_hour": 12}
        if api_base is not None:
            run_extra["itgraph_tg_api"] = api_base
        run = run_role(
            tmp_path,
            "main",
            rules=[
                standing(*stands),
                *whole_run_rules(version=HEAD, marks=marks_set()),
                rule("api-resources", "\n".join(has) + "\n"),
            ],
            extra=run_extra,
        )

    assert not run.failed, run.output
    assert bool(run.called("api-resources")) is expect_api_resources
    [read] = run.called("get", "deployment/itgraph-console")
    asked = " ".join(read["args"])
    assert [name for name in MCP_ROUTE_CRDS if name in asked] == list(
        expect_asked
    )
    actual_deleted = [name for name in deleted(run) if name in set(stands)]
    assert actual_deleted == list(expect_deleted)
