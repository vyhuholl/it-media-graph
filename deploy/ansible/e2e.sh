#!/usr/bin/env bash
# The role on a throwaway k3d cluster at the server's k3s version, and what it deploys
# checked from outside. A stand-in for the Bot API runs in the cluster, and one for
# the language model, so that nothing here depends on Telegram or on a model; nothing
# reaches Telegram, YouTube, a model or B2. Nor on the hour: no schedule fires
# (inputs/e2e.yml), and where the clock would hold the bot, the suite takes it off.
# It fails, never skips, without its tools, and deletes its cluster on the way out.
# `make test-e2e`.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"

cluster=itgraph-e2e
k3s_image=rancher/k3s:v1.36.5-k3s1
registry_port=15113
postgres_upstream=postgres:16
proxy_upstream=ghcr.io/xtls/xray-core:26.10.21
namespace=itgraph
takeover=itgraph-takeover
class=e2e-retaining

work="$(mktemp -d "${TMPDIR:-/tmp}/itgraph-e2e.XXXXXX")"
cleanup() {
	if [ -z "${E2E_KEEP:-}" ]; then
		k3d cluster delete "$cluster" >/dev/null 2>&1 || true
		rm -rf "$work"
	fi
}
trap cleanup EXIT

pass=0
ok() {
	pass=$((pass + 1))
	printf 'e2e: ok - %s\n' "$*"
}
say() { printf 'e2e: %s\n' "$*"; }
fail() {
	printf 'e2e: FAILED - %s\n' "$*" >&2
	exit 1
}
until_true() { # <tries of a second> <what failed> <command...>
	local tries=0 limit=$1 what=$2
	shift 2
	until "$@"; do
		tries=$((tries + 1))
		[ "$tries" -lt "$limit" ] || fail "$what"
		sleep 1
	done
}

for tool in docker k3d kubectl jq uv; do
	command -v "$tool" >/dev/null 2>&1 || fail "needs $tool"
done
docker info >/dev/null 2>&1 || fail 'the Docker daemon is not running'

# --- setup -----------------------------------------------------------------------

k3d cluster delete "$cluster" >/dev/null 2>&1 || true
say 'creating the cluster, with a registry of its own'
k3d cluster create "$cluster" \
	--image "$k3s_image" \
	--registry-create "$cluster-registry:127.0.0.1:$registry_port" \
	--k3s-arg '--disable=traefik@server:0' \
	--kubeconfig-update-default=false --kubeconfig-switch-context=false \
	--wait --timeout 5m >/dev/null
k3d kubeconfig get "$cluster" >"$work/kubeconfig"
# Never the developer's own cluster.
export KUBECONFIG="$work/kubeconfig"
registry="$(k3d registry list -o json | jq -r --arg c "$cluster" '.[] | select(.name | contains($c)) | .name'):5000"

push() { # <local image> <name:tag>: pushes, prints repo:tag@digest as the cluster pulls it
	docker tag "$1" "localhost:$registry_port/$2"
	local digest
	digest="$(docker push "localhost:$registry_port/$2" | sed -n 's/.*digest: \(sha256:[0-9a-f]\{64\}\).*/\1/p')"
	[ -n "$digest" ] || fail "pushing $2 gave no digest"
	printf '%s/%s@%s\n' "$registry" "$2" "$digest"
}

say 'building the image, and pushing the three the role is given'
docker build -q -t itgraph-e2e:local "$root" >/dev/null
docker pull -q "$postgres_upstream" >/dev/null
docker pull -q "$proxy_upstream" >/dev/null
image="$(push itgraph-e2e:local it-media-graph:e2e)"
postgres_image="$(push "$postgres_upstream" postgres:16)"
proxy_image="$(push "$proxy_upstream" xray-core:e2e)"

kubectl apply -f - >/dev/null <<YAML
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: $class
provisioner: rancher.io/local-path
reclaimPolicy: Retain
volumeBindingMode: WaitForFirstConsumer
YAML

say 'the stand-in for the Bot API'
kubectl create namespace e2e-telegram >/dev/null
kubectl -n e2e-telegram create configmap stub --from-file="$here/e2e_telegram.py" >/dev/null
kubectl -n e2e-telegram apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata:
  name: telegram
spec:
  replicas: 1
  selector:
    matchLabels: {app: telegram}
  template:
    metadata:
      labels: {app: telegram}
    spec:
      containers:
        - name: telegram
          image: $image
          command: [python3, -u, /stub/e2e_telegram.py]
          volumeMounts: [{name: stub, mountPath: /stub}]
      volumes: [{name: stub, configMap: {name: stub}}]
---
apiVersion: v1
kind: Service
metadata:
  name: telegram
spec:
  selector: {app: telegram}
  ports: [{port: 8081, targetPort: 8081}]
YAML
kubectl -n e2e-telegram rollout status deployment/telegram --timeout=180s >/dev/null
telegram_api=http://telegram.e2e-telegram.svc:8081

telegram_calls() {
	kubectl -n e2e-telegram exec deployment/telegram -- python3 -c \
		'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8081/calls").read().decode())'
}

say 'the stand-in for the language model, answering every translation alike'
kubectl -n e2e-telegram create configmap model --from-file="$here/e2e_model.py" >/dev/null
kubectl -n e2e-telegram apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata:
  name: model
spec:
  replicas: 1
  selector:
    matchLabels: {app: model}
  template:
    metadata:
      labels: {app: model}
    spec:
      containers:
        - name: model
          image: $image
          command: [python3, -u, /stub/e2e_model.py]
          volumeMounts: [{name: stub, mountPath: /stub}]
      volumes: [{name: stub, configMap: {name: model}}]
---
apiVersion: v1
kind: Service
metadata:
  name: model
spec:
  selector: {app: model}
  ports: [{port: 8082, targetPort: 8082}]
YAML
kubectl -n e2e-telegram rollout status deployment/model --timeout=180s >/dev/null
model_api=http://model.e2e-telegram.svc:8082

# What the stand-in was asked, a JSON line a request.
model_calls() {
	kubectl -n e2e-telegram exec deployment/model -- python3 -c \
		'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8082/calls").read().decode())'
}

# Steers the stand-in: enqueue an update, refuse a topic, or reset what it saw.
telegram_control() { # <action> [json body]
	kubectl -n e2e-telegram exec deployment/telegram -- python3 -c \
		'import sys, urllib.request; urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8081/control/" + sys.argv[1], data=sys.argv[2].encode(), method="POST")).read()' \
		"$1" "${2:-{\}}" >/dev/null
}

# How many messages the stand-in was sent for a chat and a topic, "none" for no topic.
sent_to() { # <chat id> <topic id | none>
	telegram_calls | jq -s --arg chat "$1" --arg topic "$2" '
		[.[] | select(.method == "sendMessage" and .fields.chat_id == $chat
			and (.fields.message_thread_id // "none") == $topic)] | length'
}

# The bot may reach the two stand-ins: a policy the suite alone applies.
allow_stub() { # <namespace>
	kubectl apply -f - >/dev/null <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: e2e-bot-reaches-the-stub
  namespace: $1
spec:
  podSelector:
    matchLabels: {app: itgraph-bot}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: e2e-telegram}
      ports: [{protocol: TCP, port: 8081}, {protocol: TCP, port: 8082}]
YAML
}

role() { # <entry> [ansible-playbook arguments]
	local entry=$1
	shift
	(
		cd "$here" &&
			ANSIBLE_NOCOLOR=1 ANSIBLE_ROLES_PATH="$here" ANSIBLE_LOCALHOST_WARNING=False \
				ANSIBLE_INVENTORY_UNPARSED_WARNING=False ANSIBLE_CONFIG="$work/none.cfg" \
				uv run --project "$root" ansible-playbook "$here/e2e.yml" \
				-e entry="$entry" \
				-e "{\"itgraph_kubectl\": [\"kubectl\"]}" \
				-e itgraph_image="$image" \
				-e itgraph_postgres_image="$postgres_image" \
			-e itgraph_proxy_image="$proxy_image" \
			-e itgraph_tg_api="$telegram_api" \
			-e itgraph_bot_translation_api_url="$model_api" \
			"$@"
	)
}

psql_in() { # <namespace> <sql>: one value
	kubectl -n "$1" exec -i statefulset/itgraph-postgres -c postgres -- \
		psql -X -U itgraph -d itgraph -tA -v ON_ERROR_STOP=1 -c "$2"
}

# A pod in the namespace with these labels, under what restricted asks, running a
# command of the application's image to its end. Prints its logs; returns its outcome.
probe() { # <namespace> <name> <labels json> <command as json array> [extra spec json] [extra container json]
	local extra='{}'
	local container_extra='{}'
	[ "$#" -lt 5 ] || extra=$5
	[ "$#" -lt 6 ] || container_extra=$6
	kubectl -n "$1" delete pod "$2" --ignore-not-found >/dev/null
	jq -n --arg ns "$1" --arg name "$2" --arg image "$image" \
		--argjson labels "$3" --argjson command "$4" --argjson extra "$extra" \
		--argjson container_extra "$container_extra" '
		{apiVersion: "v1", kind: "Pod",
		 metadata: {name: $name, namespace: $ns, labels: $labels},
		 spec: ({restartPolicy: "Never", activeDeadlineSeconds: 120,
		   automountServiceAccountToken: false,
		   securityContext: {runAsNonRoot: true, runAsUser: 3000, runAsGroup: 3000,
		     seccompProfile: {type: "RuntimeDefault"}},
		   initContainers: [{name: "settle", image: $image, command: ["sleep", "3"],
		     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false,
		       capabilities: {drop: ["ALL"]}}}],
		   containers: [({name: "probe", image: $image, command: $command,
		     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false,
		       capabilities: {drop: ["ALL"]}}} * $container_extra)]} * $extra)}' |
		kubectl create -f - >/dev/null || fail "probe $2 could not be created"
	local tries=0 phase=""
	while :; do
		phase="$(kubectl -n "$1" get pod "$2" -o jsonpath='{.status.phase}')"
		case "$phase" in Succeeded | Failed) break ;; esac
		tries=$((tries + 1))
		[ "$tries" -lt 150 ] || fail "probe $2 never ended"
		sleep 2
	done
	kubectl -n "$1" logs "pod/$2" 2>&1 || true
	kubectl -n "$1" delete pod "$2" --ignore-not-found --wait=false >/dev/null
	[ "$phase" = Succeeded ]
}

connects() { # <host> <port>, as a command for a probe
	printf '["python3", "-c", "import socket; socket.create_connection((\\"%s\\", %s), 5)"]' "$1" "$2"
}

uids() { # <namespace> the long-running pods' uids
	kubectl -n "$1" get pods -l 'app in (itgraph-bot,itgraph-metrics,itgraph-proxy,itgraph-postgres)' \
		-o jsonpath='{range .items[*]}{.metadata.name}={.metadata.uid}{"\n"}{end}' | sort
}

# A Job of the application's image, under what restricted asks and reaching nothing,
# that sleeps for a time under a deadline.
sleeping_job() { # <namespace> <name> <deadline seconds> <seconds to sleep>
	kubectl -n "$1" delete job "$2" --ignore-not-found >/dev/null
	jq -n --arg ns "$1" --arg image "$image" --arg name "$2" --argjson deadline "$3" --arg command "sleep $4" '
		{apiVersion: "batch/v1", kind: "Job", metadata: {name: $name, namespace: $ns},
		 spec: {backoffLimit: 0, activeDeadlineSeconds: $deadline,
		   template: {spec: {restartPolicy: "Never", automountServiceAccountToken: false,
		     securityContext: {runAsNonRoot: true, runAsUser: 3000, runAsGroup: 3000, seccompProfile: {type: "RuntimeDefault"}},
		     containers: [{name: "sleep", image: $image, command: ["sh", "-c", $command],
		       securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}}}]}}}}' |
		kubectl create -f - >/dev/null
	local tries=0
	until [ -n "$(kubectl -n "$1" get job "$2" -o 'jsonpath={.status.startTime}')" ]; do
		tries=$((tries + 1))
		[ "$tries" -lt 30 ] || fail "job $2 never started"
		sleep 2
	done
}

suspensions() { # <namespace> what each schedule is set to
	kubectl -n "$1" get cronjobs -o json | jq -r '.items[] | "\(.metadata.name)=\(.spec.suspend // false)"' | sort
}

# What the helper says, asked the way the role asks it; and how it names a
# process of this machine, as a lock does. Nothing it reads is written beside it.
holder_says() { # <me | alive> [a name]
	uv run --project "$root" python -B "$here/itgraph/files/holder.py" "$@"
}
named() { # <pid>
	uv run --project "$root" python -B -c '
import importlib.util, sys
spec = importlib.util.spec_from_file_location("holder", sys.argv[1])
holder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(holder)
found = holder.read(int(sys.argv[2]))
print(f"{holder.machine()}/{found.pid}/{found.started}")' "$here/itgraph/files/holder.py" "$1"
}
now_as_the_lock_writes_it() {
	uv run --project "$root" python -c 'from datetime import UTC, datetime; print(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))'
}

# --- a fresh install -------------------------------------------------------------

say 'a check on a new cluster says what it leaves out, and changes nothing'
role main --check >"$work/check-new.log" 2>&1 || {
	cat "$work/check-new.log" >&2
	fail 'a check on a new cluster failed'
}
grep -q 'does not exist yet' "$work/check-new.log" || fail 'a check on a new namespace did not say so'
[ -z "$(kubectl get namespace "$namespace" -o name --ignore-not-found)" ] || fail 'a check created the namespace'
ok 'a check on a new cluster'

kubectl create namespace "$namespace" >/dev/null
allow_stub "$namespace"

say 'the role on a fresh volume'
role main >"$work/fresh.log" 2>&1 || {
	tail -60 "$work/fresh.log" >&2
	kubectl -n "$namespace" get pods >&2 || true
	fail 'the role failed on a fresh volume'
}
ok 'the role runs on a fresh volume, with the collector pod failing closed as it must'

[ "$(kubectl get namespace "$namespace" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}')" = restricted ] ||
	fail 'the namespace does not enforce restricted'
ok 'the namespace enforces restricted'

[ "$(kubectl -n "$namespace" get deployment itgraph-watch -o jsonpath='{.spec.replicas}')" = 0 ] ||
	fail 'the collector is not at zero replicas'
ok 'the collector is at zero replicas'

[ "$(psql_in "$namespace" 'SELECT count(*) FROM alembic_version')" = 1 ] || fail 'no schema'
kubectl -n "$namespace" exec statefulset/itgraph-postgres -c postgres -- sh -c 'id -u; touch /should-not-be-written 2>/dev/null && echo writable' >"$work/pg.txt" || true
[ "$(cat "$work/pg.txt")" = 999 ] || fail "the database's container: $(cat "$work/pg.txt")"
ok 'Postgres runs as uid 999 with a read-only root, on a fresh volume'

kubectl -n "$namespace" get events --field-selector reason=FailedCreate -o name 2>/dev/null | grep -q . &&
	fail 'a pod was not admitted'
ok 'every pod admitted'

say 'a second run changes nothing'
before="$(uids "$namespace")"
role main >"$work/second.log" 2>&1 || {
	tail -40 "$work/second.log" >&2
	fail 'a second run failed'
}
[ "$(uids "$namespace")" = "$before" ] || fail 'a second run restarted something'
grep -q 'restarted: none' "$work/second.log" || fail 'a second run did not say it restarted nothing'
grep -qE 'TASK \[itgraph : Apply ' "$work/second.log" || fail 'a second run did not reach the applies'
ok 'a second run keeps the pods'

say 'a new bot token restarts the bot alone'
bot_before="$(kubectl -n "$namespace" get pods -l app=itgraph-bot -o jsonpath='{.items[0].metadata.uid}')"
others_before="$(kubectl -n "$namespace" get pods -l 'app in (itgraph-metrics,itgraph-proxy,itgraph-postgres)' -o jsonpath='{range .items[*]}{.metadata.uid}{"\n"}{end}' | sort)"
role main -e itgraph_bot_token=333:fakeNewBotTokenSetE >"$work/token.log" 2>&1 || {
	tail -40 "$work/token.log" >&2
	fail 'a run with a new token failed'
}
[ "$(kubectl -n "$namespace" get pods -l app=itgraph-bot -o jsonpath='{.items[0].metadata.uid}')" != "$bot_before" ] || fail 'the bot did not restart'
[ "$(kubectl -n "$namespace" get pods -l 'app in (itgraph-metrics,itgraph-proxy,itgraph-postgres)' -o jsonpath='{range .items[*]}{.metadata.uid}{"\n"}{end}' | sort)" = "$others_before" ] ||
	fail 'something else restarted'
ok 'a new bot token restarts the bot alone'
role main >"$work/token-back.log" 2>&1 || fail 'putting the token back failed'

say 'a check on a namespace with a change to show'
role main --check --diff -e itgraph_alert_chat_id=-100000009 >"$work/check.log" 2>&1 || {
	tail -30 "$work/check.log" >&2
	fail 'a check with a change failed'
}
[ "$(kubectl -n "$namespace" get secret itgraph-bot -o jsonpath='{.data.ALERT_CHAT_ID}' | base64 -d)" = -100000003 ] ||
	fail 'a check changed something'
ok 'a check changes nothing'

say 'two runs at once'
role main >"$work/one.log" 2>&1 &
first=$!
role main >"$work/two.log" 2>&1 &
second=$!
first_status=0
second_status=0
wait "$first" || first_status=$?
wait "$second" || second_status=$?
if [ "$first_status" -ne 0 ] && [ "$second_status" -ne 0 ]; then
	tail -20 "$work/one.log" "$work/two.log" >&2
	fail 'of two runs at once, neither finished'
fi
[ -z "$(kubectl -n "$namespace" get lease itgraph-deploy -o name --ignore-not-found)" ] || fail 'the lock was left held'
ok 'of two runs at once, one finishes and the lock is released'

say 'a lock a run that ended left is taken over at once, and not by delete'
role lock >"$work/lock-first.log" 2>&1 || {
	tail -20 "$work/lock-first.log" >&2
	fail 'taking the lock failed'
}
lease="$(kubectl -n "$namespace" get lease itgraph-deploy -o json | jq -c '{uid: .metadata.uid, holder: .spec.holderIdentity}')"
[ "$(holder_says alive "$(jq -r .holder <<<"$lease")")" = dead ] || fail 'the lock does not name the run that took it, which has ended'
took_at=$SECONDS
role lock -e __itgraph_lock_life=120 >"$work/lock-again.log" 2>&1 || {
	tail -20 "$work/lock-again.log" >&2
	fail 'taking over the lock a run that ended left failed'
}
# Two minutes are given for its age: the age is not what let it be taken.
[ $((SECONDS - took_at)) -lt 90 ] || fail 'a lock a run that ended left was waited for'
again="$(kubectl -n "$namespace" get lease itgraph-deploy -o json | jq -c '{uid: .metadata.uid, holder: .spec.holderIdentity}')"
[ "$(jq -r .uid <<<"$again")" = "$(jq -r .uid <<<"$lease")" ] || fail 'the lock was taken over by a delete and a create'
[ "$(jq -r .holder <<<"$again")" != "$(jq -r .holder <<<"$lease")" ] || fail 'the lock still names the run that ended'
ok 'a lock a run that ended left is taken over at once, in the name of the run taking it'

say 'a lock held by a run that is still going is waited for, until its age runs out'
kubectl -n "$namespace" delete lease itgraph-deploy >/dev/null
kubectl -n "$namespace" create -f - >/dev/null <<YAML
apiVersion: coordination.k8s.io/v1
kind: Lease
metadata:
  name: itgraph-deploy
  namespace: $namespace
spec:
  holderIdentity: "$(named $$)"
  leaseDurationSeconds: 12
  acquireTime: $(now_as_the_lock_writes_it)
YAML
held="$(kubectl -n "$namespace" get lease itgraph-deploy -o jsonpath='{.metadata.uid}')"
held_since=$((SECONDS - 1))
role lock -e __itgraph_lock_life=12 -e __itgraph_lock_poll=2 >"$work/lock-waited.log" 2>&1 || {
	tail -20 "$work/lock-waited.log" >&2
	fail 'taking over a lock held by a run that is going failed'
}
# Its age is what opened it, twelve seconds after it was taken: it was waited for.
[ $((SECONDS - held_since)) -ge 10 ] || fail 'a lock held by a run that is still going was taken at once'
[ "$(kubectl -n "$namespace" get lease itgraph-deploy -o jsonpath='{.metadata.uid}')" = "$held" ] || fail 'the lock was taken over by a delete and a create'
ok 'a lock held by a run that is still going is waited for, and taken over once its age has run out'
kubectl -n "$namespace" delete lease itgraph-deploy >/dev/null

say 'schedules a run that did not finish left suspended are put back; an operator'"'"'s stay'
# The baselines as an interrupted run leaves one: suspended, and marked. The
# detection as an operator leaves one: suspended, and not marked.
kubectl -n "$namespace" patch cronjob itgraph-tg-baselines --type=merge -p '{"spec": {"suspend": true}, "metadata": {"annotations": {"itgraph/suspended-by-run": "true"}}}' >/dev/null
kubectl -n "$namespace" patch cronjob itgraph-detect --type=merge -p '{"spec": {"suspend": true}}' >/dev/null
wanted="$(suspensions "$namespace" | sed 's/=.*$/=false/' | sed 's/^itgraph-detect=false$/itgraph-detect=true/')"
role main >"$work/left-suspended.log" 2>&1 || {
	tail -40 "$work/left-suspended.log" >&2
	fail 'a run over schedules a run left suspended failed'
}
[ "$(suspensions "$namespace")" = "$wanted" ] || fail "the schedules after the run: $(suspensions "$namespace" | tr '\n' ' ')"
[ -z "$(kubectl -n "$namespace" get cronjob itgraph-tg-baselines -o jsonpath='{.metadata.annotations.itgraph/suspended-by-run}')" ] || fail 'the mark was left on a schedule put back'
grep -q '1 schedule a run that did not finish left suspended' "$work/left-suspended.log" || fail 'the run did not say what it found left suspended'
grep -q 'put back: 1' "$work/left-suspended.log" || fail 'the run did not say how many schedules it put back'
kubectl -n "$namespace" patch cronjob itgraph-detect --type=merge -p '{"spec": {"suspend": false}}' >/dev/null
ok 'schedules a run that did not finish left suspended are put back and unmarked, and an operator'"'"'s stay'

# --- the network -----------------------------------------------------------------

say 'what each label may reach'
database="$(connects itgraph-postgres 5432)"
proxy="$(connects itgraph-proxy 1080)"
public="$(connects 1.1.1.1 443)"
reach_database='{"itgraph/database": "true"}'
reach_proxy='{"itgraph/telegram": "true"}'
reach_internet='{"itgraph/internet": "true"}'
collector='{"itgraph/database": "true", "itgraph/telegram": "true"}'

probe "$namespace" e2e-collector-db "$collector" "$database" >/dev/null || fail 'the collector cannot reach the database'
ok 'the collector reaches the database'
probe "$namespace" e2e-collector-proxy "$collector" "$proxy" >/dev/null || fail 'the collector cannot reach the proxy'
ok 'the collector reaches the proxy'
probe "$namespace" e2e-collector-out "$collector" "$public" >/dev/null && fail 'the collector reached the internet directly'
ok 'the collector cannot go direct'
probe "$namespace" e2e-analysis-out "$reach_database" "$public" >/dev/null && fail 'an analysis job reached the internet'
ok 'an analysis job cannot go out'
probe "$namespace" e2e-analysis-proxy "$reach_database" "$proxy" >/dev/null && fail 'an analysis job reached the proxy'
ok 'an analysis job cannot reach the proxy'
probe "$namespace" e2e-nothing-db '{"itgraph/none": "true"}' "$database" >/dev/null && fail 'a pod with no label reached the database'
ok 'a pod with no label reaches nothing'
probe "$namespace" e2e-nothing-bot '{"itgraph/none": "true"}' "$(connects itgraph-bot 80)" >/dev/null &&
	fail "a pod with no label reached the bot's port"
ok 'a pod with no label does not reach the bot either'
probe "$namespace" e2e-internet "$reach_internet" "$public" >/dev/null || fail 'a pod with internet could not leave'
ok 'a pod labelled so reaches the internet'
probe "$namespace" e2e-internet-db "$reach_internet" "$database" >/dev/null && fail 'internet alone reached the database'
ok 'internet alone does not reach the database'

say 'the fixed address, as a tunnel reaches it'
kubectl create namespace e2e-host >/dev/null 2>&1 || true
probe e2e-host e2e-host-network '{}' "$(connects 10.43.0.250 5432)" '{"hostNetwork": true, "securityContext": {"runAsNonRoot": true, "runAsUser": 3000}}' >/dev/null ||
	fail 'the node cannot reach the fixed address'
ok 'the node reaches the fixed address'
tunnel() { # <the environment psql runs under>: as a tunnel's other end would connect
	probe e2e-host e2e-host-psql '{}' \
		"[\"sh\", \"-c\", \"$1 psql -X -w -h 10.43.0.250 -U itgraph -d itgraph -tAc 'SELECT 1' 2>&1\"]" \
		'{"hostNetwork": true, "securityContext": {"runAsNonRoot": true, "runAsUser": 3000}}'
}
tunnel PGPASSWORD=fakeOwnerPasswordSetEeeee >/dev/null || fail "the fixed address refused a role's password"
ok "the fixed address takes a role's password"
if refused="$(tunnel PGPASSWORD=fake-wrong-password)"; then
	fail 'the fixed address took a wrong password'
fi
case "$refused" in *'password authentication failed'*) ;; *) fail "not refused for its password: $refused" ;; esac
if refused="$(tunnel PGPASSWORD=)"; then
	fail 'the fixed address took no password'
fi
case "$refused" in *'no password supplied'*) ;; *) fail "not refused for lack of a password: $refused" ;; esac
ok 'the fixed address refuses a wrong password, and none'

# --- the reader --------------------------------------------------------------------

host_pod='{"hostNetwork": true, "securityContext": {"runAsNonRoot": true, "runAsUser": 3000}}'
as_reader() { # <password> <sql>...: each statement its own transaction, through the tunnel's end
	local cmd="PGPASSWORD=$1 psql -X -w -h 10.43.0.250 -U itgraph_reader -d itgraph -v ON_ERROR_STOP=1 -tA"
	shift
	for sql in "$@"; do cmd="$cmd -c \"$sql\""; done
	probe e2e-host e2e-host-reader '{}' "$(jq -cn --arg cmd "$cmd 2>&1" '["sh", "-c", $cmd]')" "$host_pod"
}
reader_logs_in() { [ "$(psql_in "$namespace" "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'itgraph_reader'")" = t ]; }
reader_sessions() { psql_in "$namespace" "SELECT count(*) FROM pg_stat_activity WHERE usename = 'itgraph_reader'"; }
hold_reader() { # <password>: a session of the reader, kept open by a pod of its own
	kubectl -n e2e-host delete pod e2e-host-held --ignore-not-found >/dev/null
	jq -n --arg image "$image" \
		--arg cmd "PGPASSWORD=$1 psql -X -w -h 10.43.0.250 -U itgraph_reader -d itgraph -c 'SELECT pg_sleep(300)' 2>&1" '
		{apiVersion: "v1", kind: "Pod", metadata: {name: "e2e-host-held", namespace: "e2e-host"},
		 spec: {restartPolicy: "Never", activeDeadlineSeconds: 400, automountServiceAccountToken: false, hostNetwork: true,
		   securityContext: {runAsNonRoot: true, runAsUser: 3000, seccompProfile: {type: "RuntimeDefault"}},
		   containers: [{name: "held", image: $image, command: ["sh", "-c", $cmd],
		     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}}}]}}' |
		kubectl create -f - >/dev/null || fail 'the held session could not be created'
	local tries=0
	until [ "$(reader_sessions)" = 1 ]; do
		tries=$((tries + 1))
		[ "$tries" -lt 90 ] || fail "the reader's session never opened"
		sleep 2
	done
}
held_was_ended() { # the held session ended by the server, not by its own end
	local tries=0 phase=""
	while :; do
		phase="$(kubectl -n e2e-host get pod e2e-host-held -o jsonpath='{.status.phase}')"
		case "$phase" in Succeeded | Failed) break ;; esac
		tries=$((tries + 1))
		[ "$tries" -lt 30 ] || return 1
		sleep 2
	done
	kubectl -n e2e-host logs pod/e2e-host-held 2>&1 | grep -q 'terminating connection due to administrator command'
}
drop_held() {
	# Ended from the server's side too: a backend inside pg_sleep notices its client
	# gone only when the sleep is over.
	psql_in "$namespace" "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'itgraph_reader'" >/dev/null
	kubectl -n e2e-host delete pod e2e-host-held --ignore-not-found >/dev/null
	local tries=0
	until [ "$(reader_sessions)" = 0 ]; do
		tries=$((tries + 1))
		[ "$tries" -lt 30 ] || fail "the held session outlived its pod"
		sleep 2
	done
}
reader_run() { # <log> [ansible-playbook arguments]: a run that must restart nothing
	local log=$1
	shift
	role main "$@" >"$log" 2>&1 || {
		tail -40 "$log" >&2
		fail "a run for the reader's login failed"
	}
	grep -q 'restarted: none' "$log" || fail "a run for the reader's login restarted something"
}
first=fakeReaderPasswordSetEeee
second=fakeReaderPasswordSetEeeeTwo

say 'the reader with no password given'
as_reader "$first" 'SELECT 1' >/dev/null && fail 'the reader logged in with no password given'
reader_logs_in && fail 'the reader may log in with no password given'
ok 'with no password given, the reader cannot log in'

say 'the reader with a password'
reader_run "$work/reader-set.log" -e itgraph_reader_postgres_password="$first"
ok 'setting the reader'\''s password restarts nothing'
started="$(as_reader "$first" 'SHOW transaction_read_only' 'SHOW work_mem' 'SHOW statement_timeout' \
	'SHOW idle_in_transaction_session_timeout' 'SELECT count(*) >= 0 FROM tg_channels')" ||
	fail "the reader could not log in: $started"
# kubectl names the container it read the logs of, since the probe has an init one.
[ "$(printf '%s\n' "$started" | grep -v '^Defaulted container' | tr '\n' ' ')" = 'on 16MB 10min 5min t ' ] ||
	fail "the reader's session started as: $started"
ok 'the reader logs in through the tunnel, reads, and starts read-only with its guards'
if refused="$(as_reader "$first" 'INSERT INTO tg_channels DEFAULT VALUES')"; then
	fail 'the reader wrote'
fi
case "$refused" in *'read-only transaction'*) ;; *) fail "a write was not refused as read-only: $refused" ;; esac
if refused="$(as_reader "$first" 'SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE' 'INSERT INTO tg_channels DEFAULT VALUES')"; then
	fail 'the reader wrote once read-only was lifted'
fi
case "$refused" in *'permission denied'*) ;; *) fail "a write after lifting read-only was not refused for privilege: $refused" ;; esac
ok 'a write is refused as read-only, and for privilege once read-only is lifted'

say 'a run that leaves the reader as it was'
hold_reader "$first"
reader_run "$work/reader-same.log" -e itgraph_reader_postgres_password="$first"
[ "$(reader_sessions)" = 1 ] || fail "a run that changed nothing ended the reader's session"
[ "$(kubectl -n e2e-host get pod e2e-host-held -o jsonpath='{.status.phase}')" = Running ] || fail 'the held session ended'
drop_held
ok "a run that changes nothing leaves the reader's session open"

say 'a new password for the reader'
hold_reader "$first"
reader_run "$work/reader-new.log" -e itgraph_reader_postgres_password="$second"
held_was_ended || fail "a new password left the reader's session open"
drop_held
if refused="$(as_reader "$first" 'SELECT 1')"; then
	fail 'the old password still logs in'
fi
case "$refused" in *'password authentication failed'*) ;; *) fail "the old password was not refused for itself: $refused" ;; esac
as_reader "$second" 'SELECT 1' >/dev/null || fail 'the new password does not log in'
ok "a new password ends the reader's sessions, refuses the old one and takes the new"

say "the reader's password taken away"
hold_reader "$second"
reader_run "$work/reader-gone.log"
held_was_ended || fail "taking the password away left the reader's session open"
drop_held
as_reader "$second" 'SELECT 1' >/dev/null && fail 'the reader logged in after its password was taken away'
reader_logs_in && fail 'the reader may still log in'
ok "taking the password away ends the reader's sessions and its login"

say 'the series, for the scraper alone'
kubectl create namespace monitoring >/dev/null 2>&1 || true
scrape='["python3", "-c", "import urllib.request; r = urllib.request.urlopen(\"http://itgraph-metrics.itgraph.svc:9090/metrics\", timeout=10); print(r.read().decode())"]'
probe monitoring e2e-scraper '{"app.kubernetes.io/name": "prometheus"}' "$scrape" >"$work/series.txt" ||
	fail "the scraper cannot read the series: $(cat "$work/series.txt")"
grep -q '^itgraph_telegram_quiet_hours ' "$work/series.txt" || fail 'no series in the scrape'
grep -q '^itgraph_youtube_oldest_payload_age_seconds' "$work/series.txt" && fail 'an age series with no API data'
ok 'the scraper reads the series'
probe monitoring e2e-not-scraper '{"app": "something-else"}' "$scrape" >/dev/null && fail 'another pod read the series'
ok 'another pod in that namespace cannot'

say 'itgraph-mcp answers /healthz and refuses unauthenticated /mcp calls'
probe "$namespace" e2e-nothing-mcp '{"itgraph/none": "true"}' "$(connects itgraph-mcp 80)" >/dev/null &&
	fail "a pod with no label reached the MCP server's port"
ok 'a pod with no label does not reach the MCP server'
kubectl apply -f - >/dev/null <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: e2e-probe-asks-mcp
  namespace: $namespace
spec:
  podSelector:
    matchLabels: {e2e/probe-mcp: "true"}
  policyTypes: [Egress]
  egress:
    - to:
        - podSelector:
            matchLabels: {app: itgraph-mcp}
      ports: [{protocol: TCP, port: 8080}]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: e2e-probe-reaches-mcp
  namespace: $namespace
spec:
  podSelector:
    matchLabels: {app: itgraph-mcp}
  policyTypes: [Ingress]
  ingress:
    - from:
        - podSelector:
            matchLabels: {e2e/probe-mcp: "true"}
      ports: [{protocol: TCP, port: 8080}]
YAML
mcp_probe_script="$(cat <<'PY'
import json
import sys
import urllib.error
import urllib.request

base = "http://itgraph-mcp.itgraph.svc"
payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()

def ask(method, path, headers=None, data=None):
    req = urllib.request.Request(base + path, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode().strip()
    except urllib.error.HTTPError as err:
        return err.code, ""

checks = [
    ("healthz", ask("GET", "/healthz"), (200, "ok")),
    ("no-token", ask("POST", "/mcp", {"Content-Type": "application/json"}, payload), (401, "")),
    ("bad-token", ask("POST", "/mcp", {"Content-Type": "application/json", "Authorization": "Bearer itg_fake-unknown"}, payload), (401, "")),
]
failed = False
for name, got, want in checks:
    print(f"{name} {got[0]} {got[1]}")
    if got != want:
        failed = True
sys.exit(1 if failed else 0)
PY
)"
mcp_out="$(probe "$namespace" e2e-mcp-listener '{"e2e/probe-mcp": "true"}' \
	"$(jq -n --arg script "$mcp_probe_script" '["python3", "-c", $script]')")" || {
	printf '%s\n' "$mcp_out" >&2
	kubectl -n "$namespace" delete networkpolicy e2e-probe-asks-mcp e2e-probe-reaches-mcp --ignore-not-found >/dev/null
	fail 'itgraph-mcp did not answer /healthz with 200 and /mcp with 401'
}
kubectl -n "$namespace" delete networkpolicy e2e-probe-asks-mcp e2e-probe-reaches-mcp --ignore-not-found >/dev/null
ok 'itgraph-mcp answers /healthz and returns 401 without a valid Bearer token'

# --- the door for operators ------------------------------------------------------

say 'scripts/on-host.sh, through a stub ssh, on the real cluster'
mkdir -p "$work/bin"
cat >"$work/bin/ssh" <<'STUB'
#!/usr/bin/env bash
exec bash -c "${@: -1}"
STUB
cat >"$work/bin/sudo" <<'STUB'
#!/usr/bin/env bash
shift
exec "$@"
STUB
cat >"$work/bin/k3s" <<'STUB'
#!/usr/bin/env bash
shift
exec kubectl "$@"
STUB
chmod +x "$work/bin/ssh" "$work/bin/sudo" "$work/bin/k3s"
on_host() {
	PATH="$work/bin:$PATH" ITGRAPH_SSH=e2e@nowhere.invalid "$root/scripts/on-host.sh" "$@"
}
on_host tg channels >"$work/channels.txt" || fail 'a command through the script failed'
ok 'a command runs through the script, and comes back'
on_host tg channels --nonsense >/dev/null 2>&1 && fail 'a failing command did not fail through the script'
ok 'a failing command fails through the script'
# The reader of channel links refuses without a route as the subtitles pass does:
# no key is configured here, so there is no exit to YouTube's site, and the command
# says so before any request. Its job rides with the key: without one, nothing schedules it.
links_out="$(on_host yt channel-links --limit 3 2>&1)" && fail 'the reader of channel links ran with no route to the site'
case "$links_out" in
	*'no proxy is configured for the subtitles (PROXY_HOST and PROXY_PORT)'*) ;;
	*) fail "the reader of channel links with no route said: $links_out" ;;
esac
ok 'the reader of channel links, run by hand with no route configured, refuses before any request, naming the setting'
kubectl -n "$namespace" get cronjob itgraph-yt-channel-links >/dev/null 2>&1 && fail 'a CronJob runs the reader of channel links where no key is configured'
ok 'without a key nothing schedules the reader of channel links: its job rides with the key'
sleep 3
[ -z "$(kubectl -n "$namespace" get jobs -l itgraph/console=true -o name)" ] || fail 'a console Job was left behind'
ok 'nothing of it is left behind'

# A long command is left to its Job, on the real kubectl: `embed`, from its
# CronJob's template, and a command started with `--detach`, from the console's
# manifest. Both end inside the script's twenty seconds here, so the script
# prints what they said; a run that outlives them is the operator's to follow,
# and the script's own tests cover that side.
say 'a long command is left to its Job through the script'
embed_out="$(on_host embed 2>&1)" || fail "embed through the script failed: $embed_out"
case "$embed_out" in
	*'embedded '*|*'started: job.batch/itgraph-embed-manual-'*) ;;
	*) fail "embed through the script said nothing of the pass: $embed_out" ;;
esac
manual="$(kubectl -n "$namespace" get jobs -o name | sed -n 's|^job.batch/\(itgraph-embed-manual-[0-9]*\)$|\1|p' | head -n 1)"
[ -n "$manual" ] || fail 'the by-hand embedding Job is not left in place for its logs'
kubectl -n "$namespace" wait --for=condition=complete "job/$manual" --timeout=300s >/dev/null || fail 'the by-hand embedding pass failed on the copy'
kubectl -n "$namespace" delete job "$manual" >/dev/null
ok 'embed is left to its Job through the script, and the pass runs to its end there'
on_host --detach tg channels >"$work/detached.txt" 2>&1 || fail "a command left to its Job failed through the script: $(cat "$work/detached.txt")"
kubectl -n "$namespace" wait --for=condition=complete job -l itgraph/console=true --timeout=180s >/dev/null || fail 'the command left to its Job did not end'
left="$(kubectl -n "$namespace" get job -l itgraph/console=true -o jsonpath='{.items[0].spec.activeDeadlineSeconds} {.items[0].spec.ttlSecondsAfterFinished} {.items[0].spec.template.spec.containers[0].command} {.items[0].spec.template.spec.containers[0].args}')"
[ "$left" = '14400 86400 ["itgraph"] ["tg","channels"]' ] || fail "the Job is not the console's with the command in the sleep's place: $left"
if [ -s "$work/channels.txt" ]; then
	grep -qxF -- "$(tail -n 1 "$work/channels.txt")" "$work/detached.txt" || fail "the command left to its Job says other than it says when read: $(cat "$work/detached.txt")"
fi
kubectl -n "$namespace" delete job -l itgraph/console=true >/dev/null
ok 'a command left to its Job runs as the Job'"'"'s own, bounded by four hours, kept a day, and says what it says when read'

# --- restoring -------------------------------------------------------------------

say 'a dump of seeded rows, as a backup run of the previous release makes it'
# The previous release's database, made for real: one of its own, brought by Alembic to
# the revision before the one that clears people from the raw layer, seeded, and dumped
# by the backup job pointed at it. The restore then has to run that revision. Setting
# the version back on a database at head would stop working at the first later
# revision that changes the schema.
clearing="$root/src/itgraph/db/migrations/versions/fb31bd0b6656_clear_people_from_the_raw_layer.py"
previous="$(sed -n 's/^down_revision: .* = "\(.*\)"$/\1/p' "$clearing")"
[ -n "$previous" ] || fail 'the revision before the one that clears people could not be read'
kubectl -n "$namespace" exec statefulset/itgraph-postgres -c postgres -- \
	psql -X -q -U itgraph -d postgres -v ON_ERROR_STOP=1 \
	-c 'DROP DATABASE IF EXISTS itgraph_previous' -c 'CREATE DATABASE itgraph_previous OWNER itgraph' >/dev/null
owner_url="$(kubectl -n "$namespace" get secret itgraph-database -o jsonpath='{.data.DATABASE_URL}' | base64 -d)"
previous_url="${owner_url%/*}/itgraph_previous"
jq -n --arg ns "$namespace" --arg image "$image" --arg url "$previous_url" --arg revision "$previous" '
	{apiVersion: "v1", kind: "Pod",
	 metadata: {name: "e2e-previous", namespace: $ns, labels: {"itgraph/database": "true"}},
	 spec: {restartPolicy: "Never", activeDeadlineSeconds: 300, automountServiceAccountToken: false,
	   securityContext: {runAsNonRoot: true, runAsUser: 3000, runAsGroup: 3000, seccompProfile: {type: "RuntimeDefault"}},
	   initContainers: [{name: "settle", image: $image, command: ["sleep", "3"],
	     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}}}],
	   containers: [{name: "itgraph", image: $image, command: ["alembic", "upgrade", $revision],
	     env: [{name: "DATABASE_URL", value: $url}, {name: "ITGRAPH_SKIP_BACKUP", value: "1"}],
	     envFrom: [{configMapRef: {name: "itgraph-config"}}],
	     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}},
	     volumeMounts: [{name: "tmp", mountPath: "/tmp"}]}],
	   volumes: [{name: "tmp", emptyDir: {}}]}}' |
	kubectl create -f - >/dev/null
tries=0
until phase="$(kubectl -n "$namespace" get pod e2e-previous -o jsonpath='{.status.phase}')" &&
	{ [ "$phase" = Succeeded ] || [ "$phase" = Failed ]; }; do
	tries=$((tries + 1))
	[ "$tries" -lt 150 ] || fail 'the previous release'\''s schema never came'
	sleep 2
done
[ "$phase" = Succeeded ] || {
	kubectl -n "$namespace" logs pod/e2e-previous --all-containers >&2 || true
	fail 'the previous release'\''s schema could not be made'
}
kubectl -n "$namespace" delete pod e2e-previous --wait=false >/dev/null
kubectl -n "$namespace" exec -i statefulset/itgraph-postgres -c postgres -- \
	psql -X -q -U itgraph -d itgraph_previous -v ON_ERROR_STOP=1 -f - <"$here/e2e_seed.sql"
kubectl -n "$namespace" delete job --all >/dev/null
# The tier asked for by name: a scheduled run takes what is due, and this job is
# to dump the seeded rows in full, whatever is due of this cluster's own database.
kubectl -n "$namespace" get cronjob itgraph-backup -o json |
	jq --arg url "$previous_url" '{apiVersion: "batch/v1", kind: "Job",
		metadata: {name: "e2e-dump", namespace: .metadata.namespace},
		spec: (.spec.jobTemplate.spec
			| .template.spec.containers[0].env = [{name: "DATABASE_URL", value: $url}]
			| .template.spec.containers[0].args = ["backup", "--full"])}' |
	kubectl create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-dump --timeout=180s >/dev/null || {
	kubectl -n "$namespace" logs job/e2e-dump >&2 || true
	fail 'the backup did not complete'
}
kubectl -n "$namespace" delete job e2e-dump >/dev/null
kubectl -n "$namespace" exec statefulset/itgraph-postgres -c postgres -- \
	psql -X -q -U itgraph -d postgres -c 'DROP DATABASE itgraph_previous WITH (FORCE)' >/dev/null
dump_from_claim() { # <file on this machine>
	kubectl -n "$namespace" delete pod e2e-cat --ignore-not-found >/dev/null
	jq -n --arg ns "$namespace" --arg image "$image" '
		{apiVersion: "v1", kind: "Pod", metadata: {name: "e2e-cat", namespace: $ns},
		 spec: {restartPolicy: "Never", activeDeadlineSeconds: 300, automountServiceAccountToken: false,
		   securityContext: {runAsNonRoot: true, runAsUser: 3000, runAsGroup: 3000, seccompProfile: {type: "RuntimeDefault"}},
		   containers: [{name: "cat", image: $image, command: ["sleep", "280"],
		     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}},
		     volumeMounts: [{name: "backups", mountPath: "/backups", readOnly: true}]}],
		   volumes: [{name: "backups", persistentVolumeClaim: {claimName: "itgraph-backups"}}]}}' |
		kubectl create -f - >/dev/null
	kubectl -n "$namespace" wait --for=condition=Ready pod/e2e-cat --timeout=120s >/dev/null
	kubectl -n "$namespace" exec e2e-cat -- cat /backups/weekly/full-LATEST.dump >"$1"
	kubectl -n "$namespace" delete pod e2e-cat --wait=false >/dev/null
}
dump_from_claim "$work/seeded.dump"
[ -s "$work/seeded.dump" ] || fail 'no dump came out of the claim'
# The previous release's own, by the names of its tables — from before Telegram's
# took `tg` — where a dump of the database of this cluster carries today's.
toc="$(kubectl -n "$namespace" exec -i statefulset/itgraph-postgres -c postgres -- \
	pg_restore --list <"$work/seeded.dump")"
grep -q 'TABLE DATA public raw_messages ' <<<"$toc" ||
	fail 'what came off the claim is not a dump of the seeded previous release'
ok 'a backup made a dump of the seeded rows'

say 'bad files are refused, and touch nothing'
counts_before="$(psql_in "$namespace" 'SELECT count(*) FROM tg_channels')"
role restore -e itgraph_restore_from="$work/no-such-file.dump" >"$work/missing.log" 2>&1 && fail 'a missing file was restored'
printf 'not a dump\n' >"$work/text.dump"
role restore -e itgraph_restore_from="$work/text.dump" >"$work/text.log" 2>&1 && fail 'a text file was restored'
grep -q 'is not a dump pg_restore can read' "$work/text.log" || fail 'a text file was not named as such'
head -c 400 "$work/seeded.dump" >"$work/cut-toc.dump"
role restore -e itgraph_restore_from="$work/cut-toc.dump" >"$work/cut-toc.log" 2>&1 && fail 'a dump cut in its table of contents was restored'
[ "$(psql_in "$namespace" 'SELECT count(*) FROM tg_channels')" = "$counts_before" ] || fail 'a refused file changed the database'
ok 'a missing file, a text file and a dump cut in its table of contents touch nothing'

say 'a dump cut short past its table of contents reads as a dump, and fails in the load'
# Halfway: past the table of contents `pg_restore --list` reads, so that only the load
# can find it out, and into the rows. A dump written to a file ends in a second copy
# of its table of contents, so a little off the end costs nothing, as it should.
size="$(wc -c <"$work/seeded.dump" | tr -d ' ')"
head -c $((size / 2)) "$work/seeded.dump" >"$work/cut-data.dump"
role restore -e itgraph_restore_from="$work/cut-data.dump" >"$work/cut-data.log" 2>&1 && fail 'a dump cut in its data was restored'
grep -q 'emptied' "$work/cut-data.log" || fail 'the failure did not say the database was emptied'
[ "$(psql_in "$namespace" "SELECT coalesce(to_regclass('public.tg_channels'), to_regclass('public.channels')) IS NULL")" = t ] || fail 'a partial load was kept'
[ "$(kubectl -n "$namespace" get cronjob itgraph-detect -o jsonpath='{.spec.suspend}')" = false ] || fail 'a failed restore left a schedule suspended'
[ -z "$(kubectl -n "$namespace" get lease itgraph-deploy -o name --ignore-not-found)" ] || fail 'a failed restore left the lock held'
ok 'a dump cut past its table of contents leaves the database empty, the schedules back and the lock free'

# The bot's quiet hours are taken off from here to the end of the routes: a
# restore raises an alert through the bot and reads it delivered, and at night
# the bot would hold it. The role reads the same window and is given none
# (inputs/e2e.yml), so it proves its alerts at any hour.
kubectl -n "$namespace" set env deployment/itgraph-bot \
	ALERT_QUIET_FROM_HOUR=0 ALERT_QUIET_TO_HOUR=0 \
	YOUTUBE_ALERT_QUIET_FROM_HOUR=0 YOUTUBE_ALERT_QUIET_TO_HOUR=0 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null ||
	fail 'the bot did not come back without quiet hours'

say 'a suspended schedule stays so'
kubectl -n "$namespace" patch cronjob itgraph-tg-baselines --type=merge -p '{"spec": {"suspend": true}}' >/dev/null

say 'the restore'
role restore -e itgraph_restore_from="$work/seeded.dump" >"$work/restore.log" 2>&1 || {
	tail -40 "$work/restore.log" >&2
	kubectl -n "$namespace" get pods >&2 || true
	fail 'the restore failed'
}
grep -q 'every table.s rows matching it' "$work/restore.log" || fail 'the restore did not say it compared the rows'
ok 'the restore completes'

[ "$(kubectl -n "$namespace" get cronjob itgraph-tg-baselines -o jsonpath='{.spec.suspend}')" = true ] || fail 'a suspended schedule was resumed'
[ "$(kubectl -n "$namespace" get cronjob itgraph-detect -o jsonpath='{.spec.suspend}')" = false ] || fail 'a schedule was left suspended'
kubectl -n "$namespace" patch cronjob itgraph-tg-baselines --type=merge -p '{"spec": {"suspend": false}}' >/dev/null
ok 'the schedules are as they were found'

read_rows() { psql_in "$namespace" "$1"; }
[ "$(read_rows "SELECT count(*) FROM tg_channels WHERE discovered_via = 'own_subscriptions'")" = 0 ] || fail 'subscriptions in the copy'
[ "$(read_rows 'SELECT count(*) FROM tg_channels')" = 3 ] || fail "channels in the copy: $(read_rows 'SELECT count(*) FROM tg_channels')"
[ "$(read_rows 'SELECT count(*) FROM tg_pending_mentions')" = 0 ] || fail 'pending mentions in the copy'
[ "$(read_rows "SELECT count(*) FROM yt_channels WHERE reject_note IS NOT NULL OR kind_note IS NOT NULL")" = 0 ] || fail 'notes in the copy'
[ "$(read_rows 'SELECT count(*) FROM tg_affiliation_candidates WHERE decision_note IS NOT NULL')" = 0 ] || fail 'a note on a pair in the copy'
# The dump's own pair, by its channels.
[ "$(read_rows 'SELECT count(*) FROM tg_affiliation_candidates WHERE channel_a = 4 AND channel_b = 5')" = 1 ] ||
	fail 'the decision on a pair did not come across'
# The dump's own records and payload, by their ids: the families pass buys a
# payload for a channel about to be named on a card and holding none, and the
# day's offers give a record to a channel the inventory does not hold.
[ "$(read_rows "SELECT count(*) FROM yt_channels WHERE channel_id IN ('UCfake000000000000000000', 'UCfakeSeedEnglish0000000', 'UCfakeSeedRussian0000000')")" = 3 ] ||
	fail 'the YouTube records did not come across'
[ "$(read_rows "SELECT count(*) FROM yt_raw_channels WHERE channel_id = 'UCfake000000000000000000'")" = 1 ] ||
	fail 'the YouTube data did not come across'
payload="$(read_rows "SELECT payload FROM tg_raw_messages WHERE msg_id = 10")"
case "$payload" in *777000111* | *"A Fake"* | *"Another Fake"*) fail "a person in the copy: $payload" ;; esac
case "$payload" in *"a public post"*) ;; *) fail 'the text did not come across' ;; esac
[ "$(read_rows "SELECT payload->'fwd_from'->'from_id'->>'channel_id' FROM tg_raw_messages WHERE msg_id = 11")" = 4 ] || fail 'the graph did not come across'
[ "$(read_rows "SELECT payload->'reactions'->'top_reactors'->0->'peer_id'->>'channel_id' FROM tg_raw_messages WHERE msg_id = 10")" = 4 ] ||
	fail 'the paid reactors did not come across as the channel alone'
[ "$(read_rows "SELECT jsonb_array_length(payload->'reactions'->'top_reactors') FROM tg_raw_messages WHERE msg_id = 10")" = 1 ] ||
	fail 'a paid reactor who is a person came across'
ok 'on the real rows, the copy names nobody, and the YouTube data and the graph are there'

# Over the local socket, as the owner: the reader's grants, not its login.
reader_reads_the_copy() {
	[ "$(read_rows "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'
		AND NOT has_table_privilege('itgraph_reader', format('%I.%I', table_schema, table_name), 'SELECT')")" = 0 ] ||
		fail 'a table of the copy the reader cannot read'
	[ "$(read_rows "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
		AND has_table_privilege('itgraph_reader', format('%I.%I', table_schema, table_name), 'INSERT, UPDATE, DELETE, TRUNCATE')")" = 0 ] ||
		fail 'a table of the copy the reader can write'
	[ "$(read_rows "SELECT count(*) FROM pg_default_acl d, aclexplode(d.defaclacl) a
		WHERE a.grantee = 'itgraph_reader'::regrole AND a.privilege_type = 'SELECT'")" = 1 ] ||
		fail 'the copy grants the reader no default privilege'
	[ "$(read_rows 'SET ROLE itgraph_reader; SELECT count(*) FROM tg_channels' | tail -n 1)" = 3 ] || fail 'the reader does not read the copy'
}
reader_reads_the_copy
ok 'a dump older than the reader comes out readable by it, and by nothing more'

# By what each trial raised, and not by how many messages a topic holds.
[ "$(read_rows 'SELECT count(*) FROM tg_alerts WHERE band = 2147483647 AND delivered_at IS NOT NULL')" = 1 ] ||
	fail 'the bot did not deliver the synthetic alert'
telegram_calls >"$work/telegram.txt"
synthetic="$(read_rows 'SELECT message_id FROM tg_alerts WHERE band = 2147483647')"
jq -s -e --argjson id "$synthetic" '[.[] | select(.method == "sendMessage" and .answered == $id
	and .fields.message_thread_id == "7303")] | length == 1' "$work/telegram.txt" >/dev/null ||
	fail "the synthetic alert was not sent to the Telegram topic: $(jq -c -s '[.[] | select(.method == "sendMessage")
		| {topic: .fields.message_thread_id, answered}]' "$work/telegram.txt")"
[ "$(read_rows 'SELECT count(*) FROM tg_alerts WHERE band <> 2147483647 AND message_id IS NOT NULL')" = 0 ] ||
	fail 'an alert of the dump was sent'
ok "the bot delivers one alert, the synthetic one, and none of the dump, to the chat's Telegram topic"
grep -q 'YouTube: to the topics en,ru' "$work/restore.log" || fail 'the YouTube trial did not reach both topics'
# What the trial raised: a synthetic video of a seed of each language.
for raised in 'itgTrialEn0 7301 English' 'itgTrialRu0 7302 Russian'; do
	read -r video topic name <<<"$raised"
	jq -s -e --arg video "$video" --arg topic "$topic" '[.[] | select(.method == "sendMessage"
		and .fields.message_thread_id == $topic and (.fields.text | contains("watch?v=" + $video)))] | length == 1' \
		"$work/telegram.txt" >/dev/null || fail "the $name topic did not receive the alert on $video"
done
# The trial's own videos.
[ "$(read_rows "SELECT count(*) FROM yt_raw_videos WHERE video_id LIKE 'itgTrial%'")" = 0 ] ||
	fail 'the synthetic videos were left behind'
ok "a synthetic YouTube alert reaches each of the chat's YouTube topics, and is removed after"
[ "$(read_rows 'SELECT count(*) FROM tg_baseline_runs WHERE completed_at IS NOT NULL')" -ge 1 ] || fail 'no baseline run on the copy'
[ "$(read_rows 'SELECT count(*) FROM yt_baseline_runs WHERE completed_at IS NOT NULL')" -ge 1 ] || fail 'no YouTube baseline run on the copy'
grep -q 'A baseline run of each platform' "$work/restore.log" || fail 'the restore did not report a run of each platform'
ok 'a baseline run of each platform was written on the copy'
grep -q 'the weekly list computed by preview' "$work/restore.log" || fail 'the restore did not report the weekly list'
[ "$(read_rows 'SELECT count(*) FROM yt_weekly_lists WHERE delivered_at IS NULL')" = 0 ] ||
	fail 'a weekly list of the copy is left to send'
ok 'the weekly list is computed on the copy by preview, and nothing of it is left to send'
grep -q "Telegram's weekly list computed by preview" "$work/restore.log" || fail "the restore did not report Telegram's weekly list"
[ "$(read_rows 'SELECT count(*) FROM tg_weekly_lists')" = 0 ] || fail "the trial wrote a Telegram weekly list"
ok "Telegram's weekly list is computed on the copy by preview, and writes nothing"

say 'the passes on a copy that receives nothing new'
kubectl -n "$namespace" create job e2e-detect --from=cronjob/itgraph-detect >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-detect --timeout=180s >/dev/null || fail 'detection failed on the copy'
kubectl -n "$namespace" delete job e2e-detect >/dev/null
ok 'detection runs on the copy'
detect_containers="$(kubectl -n "$namespace" get cronjob itgraph-detect -o json |
	jq -r '[.spec.jobTemplate.spec.template.spec.containers[].name] | join(",")')"
[ "$detect_containers" = tg-alerts,tg-score,reviews ] || fail "detection's containers: $detect_containers"
ok 'detection applies the decisions pressed in the bot, beside derivation and scoring'
if psql_in "$namespace" "SET ROLE itgraph_bot; UPDATE tg_channels SET kind = kind" >/dev/null 2>&1; then
	fail "the bot's role changed the inventory"
fi
ok "the bot's role cannot change the copy's inventory"
kubectl -n "$namespace" get cronjob itgraph-yt-watch >/dev/null 2>&1 && fail 'a YouTube collection job without a key'
# The subtitles' proxy, its password and the two jobs that read YouTube's site ride with
# the key: without one no pod could reach the proxy, and none may hold the password.
for gone in cronjob/itgraph-yt-subtitles cronjob/itgraph-yt-channel-links deployment/itgraph-proxy-youtube service/itgraph-proxy-youtube secret/itgraph-proxy-youtube secret/itgraph-youtube-exit; do
	kubectl -n "$namespace" get "$gone" >/dev/null 2>&1 && fail "$gone without a key"
done
kubectl -n "$namespace" get configmap itgraph-console -o 'jsonpath={.data}' | grep -q 'subtitles' && fail "a console variant reaching the subtitles' proxy without a key"
ok 'without a key there is no subtitles job, no reader of channel links, no second proxy and no password of its own'
# The summaries' job and the Secret that holds its provider's key ride with
# their own key: a restored copy collects nothing, and nothing on it may send
# what was collected to the summaries' provider.
for gone in cronjob/itgraph-yt-summaries secret/itgraph-yt-summaries; do
	kubectl -n "$namespace" get "$gone" >/dev/null 2>&1 && fail "$gone without a key"
done
kubectl -n "$namespace" get configmap itgraph-console -o 'jsonpath={.data}' | grep -q 'summaries' && fail 'a console variant reaching the summaries provider without a key'
ok 'without a key there is no summaries job and no Secret that holds a provider key: nothing on the copy reaches the provider'
for job in yt-baselines yt-score; do
	kubectl -n "$namespace" create job "e2e-$job" --from="cronjob/itgraph-$job" >/dev/null
	kubectl -n "$namespace" wait --for=condition=complete "job/e2e-$job" --timeout=180s >/dev/null || fail "$job failed on the copy"
	kubectl -n "$namespace" delete job "e2e-$job" >/dev/null
done
ok "YouTube's scoring and its refresh run on the copy, with no key"
# Scheduled here as everywhere, and run below on readings of the suite's own: a run
# now would write the lists of the week that ended, which that scenario may need.
kubectl -n "$namespace" get cronjob itgraph-yt-weekly >/dev/null 2>&1 || fail 'no weekly list job without a key'
ok 'the weekly list is scheduled on the copy, with no key'
kubectl -n "$namespace" get cronjob itgraph-tg-weekly >/dev/null 2>&1 || fail "no Telegram weekly list job where nothing is collected"
ok "Telegram's weekly list is scheduled on the copy, which collects nothing"
kubectl -n "$namespace" get cronjob itgraph-tg-offer >/dev/null 2>&1 || fail "no rising selection job where nothing is collected"
kubectl -n "$namespace" create job e2e-offer --from=cronjob/itgraph-tg-offer >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-offer --timeout=180s >/dev/null || fail 'the rising selection failed on the copy'
kubectl -n "$namespace" delete job e2e-offer >/dev/null
[ "$(read_rows "SELECT count(*) FROM tg_rising_offer_days WHERE day = (now() AT TIME ZONE 'Europe/Moscow')::date")" = 1 ] ||
	fail "the copy's selection of the day was not recorded"
ok "Telegram's rising selection is scheduled on the copy, and a run records its day"
kubectl -n "$namespace" get cronjob itgraph-embed >/dev/null 2>&1 || fail "no embedding job where nothing is collected"
# A synthetic track on a synthetic video, for the pass to chunk, and a summary
# of it — with the same in Russian beside it, as a summary of an English track
# carries one — for the pass to embed whole: the image's tokenizer, the chunker
# and the model meet nowhere else. Three hundred made-up lines, a line every
# 2.3 seconds as a generated track has them.
psql_in "$namespace" "
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	VALUES ('e2eChunk001', jsonb_build_object('snippet', jsonb_build_object('title', 'A synthetic talk to chunk')),
	        now(), now(), 'count');
	INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
	SELECT 'e2eChunk001', 'en', 'en', 'asr',
	       jsonb_agg(jsonb_build_object('start', number * 2300, 'duration', 4300,
	                                     'text', 'an invented line about kubernetes evicting pods number ' || number)
	                 ORDER BY number),
	       now()
	  FROM generate_series(0, 299) AS number;
	INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key, text, text_ru, input_tokens, output_tokens, summarized_at)
	VALUES ('e2eChunk001', 'en', now(), 'e2e-synthetic',
	        'An invented summary of a synthetic talk about kubernetes evicting pods.',
	        'Выдуманная аннотация синтетического доклада о киллинге подов в Kubernetes.',
	        400, 80, now());" >/dev/null
kubectl -n "$namespace" create job e2e-embed --from=cronjob/itgraph-embed >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-embed --timeout=300s >/dev/null || fail 'the embedding pass failed on the copy'
kubectl -n "$namespace" delete job e2e-embed >/dev/null
[ "$(read_rows 'SELECT count(*) FROM tg_post_embeddings')" -gt 0 ] ||
	fail "the copy's texts were not embedded"
# Chunked whole: every one of the 300 lines in exactly one chunk — their runs
# sum to 300 — in order, from the first to the last.
chunked="$(read_rows "SELECT COALESCE(sum(last_line - first_line + 1), 0) || ' lines in ' || count(*) || ' chunks, the last ending at line ' || COALESCE(max(last_line), -1) FROM yt_subtitle_chunk_embeddings WHERE video_id = 'e2eChunk001'")"
[ "$chunked" != "0 lines in 0 chunks, the last ending at line -1" ] || fail "the copy's subtitles were not chunked"
[ "$chunked" = "300 lines in ${chunked#300 lines in }" ] && [ "${chunked##*line }" = 299 ] ||
	fail "the copy's subtitle track was not chunked whole: $chunked"
[ "$(read_rows "SELECT count(*) FROM yt_video_summaries WHERE video_id = 'e2eChunk001' AND vec IS NOT NULL AND vec_ru IS NOT NULL AND model_key IS NOT NULL")" = 1 ] ||
	fail "the copy's summary was not embedded whole, both its texts"
psql_in "$namespace" "DELETE FROM yt_raw_videos WHERE video_id = 'e2eChunk001'" >/dev/null
ok "the embedding pass is scheduled on the copy, a run embeds its texts with the model from the image, a summary whole and a subtitle track in chunks: $chunked"

say 'a second restore, from a dump of the neutralised copy'
dump_from_claim "$work/neutralised.dump"
# The dump at head names the reader, so that the restore below replays its grants
# rather than leaving them to a migration. Read to its end, as the role reads a dump.
kubectl -n "$namespace" exec -i statefulset/itgraph-postgres -c postgres -- \
	bash -c 'pg_restore --schema-only -f -; cat >/dev/null' <"$work/neutralised.dump" >"$work/neutralised.sql"
grep -q 'GRANT SELECT ON TABLE public.tg_channels TO itgraph_reader;' "$work/neutralised.sql" ||
	fail "the dump at head carries no grant to the reader"
grep -q 'ALTER DEFAULT PRIVILEGES FOR ROLE itgraph IN SCHEMA public GRANT SELECT ON TABLES TO itgraph_reader;' \
	"$work/neutralised.sql" || fail "the dump at head carries no default privilege for the reader"
role restore -e itgraph_restore_from="$work/neutralised.dump" >"$work/restore2.log" 2>&1 || {
	tail -40 "$work/restore2.log" >&2
	fail 'a second restore failed'
}
[ "$(read_rows 'SELECT count(*) FROM tg_channels')" = 3 ] || fail 'the second restore lost channels'
ok 'a dump of the neutralised copy restores'
reader_reads_the_copy
ok "a dump that carries the reader's grants restores whole, and the reader reads the copy"

say 'a copy through age and back, restored as any other dump'
docker run --rm -i --entrypoint sh itgraph-e2e:local -c '
	cd /tmp || exit 1
	age-keygen -o identity 2>recipient
	recipient=$(sed -n "s/^Public key: //p" recipient)
	cat >dump
	age -r "$recipient" -o dump.age dump
	age -d -i identity -o back dump.age
	cat back' <"$work/seeded.dump" >"$work/through-age.dump" 2>"$work/age.log" || {
	cat "$work/age.log" >&2
	fail 'age could not take the dump through and back'
}
cmp -s "$work/seeded.dump" "$work/through-age.dump" || fail 'the dump came back from age changed'
role restore -e itgraph_restore_from="$work/through-age.dump" >"$work/restore3.log" 2>&1 || {
	tail -40 "$work/restore3.log" >&2
	fail 'a restore of a copy through age failed'
}
ok 'a copy through age restores as any other dump'

say 'a person at head empties the database rather than keeping it'
# A person at head means production holds one: the collector's rule missed a shape,
# at a path no statement ever named. Dumped while the copy is whole, then taken out.
psql_in "$namespace" "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) VALUES (4, 12, '{\"_\": \"Message\", \"id\": 12, \"reply_to\": {\"_\": \"MessageReplyHeader\", \"reply_to_peer_id\": {\"_\": \"PeerUser\", \"user_id\": 777000111}}}')" >/dev/null
kubectl -n "$namespace" exec statefulset/itgraph-postgres -c postgres -- \
	pg_dump -U itgraph -d itgraph --format=custom >"$work/with-a-person.dump"
psql_in "$namespace" "DELETE FROM tg_raw_messages WHERE msg_id = 12" >/dev/null
role restore -e itgraph_restore_from="$work/with-a-person.dump" >"$work/restore5.log" 2>&1 && fail 'a dump naming a person at head was restored'
grep -q 'users in posts: 1' "$work/restore5.log" || fail 'the failure did not name the person it found'
grep -q 'emptied' "$work/restore5.log" || fail 'the failure did not say the database was emptied'
[ "$(read_rows "SELECT coalesce(to_regclass('public.tg_channels'), to_regclass('public.channels')) IS NULL")" = t ] || fail 'the database was not emptied'
ok 'a dump at head naming a person is refused, and leaves the database empty'
role main >"$work/after.log" 2>&1 || {
	tail -40 "$work/after.log" >&2
	fail 'the role could not bring the emptied environment back'
}
ok 'the next run brings an emptied environment back'

# --- the bot's routes ----------------------------------------------------------------

say 'the routes, a digest in parts, a refused topic, /status in a topic'
# Settings of the suite's own on the bot, taken off at the end with the quiet hours
# the restore took off: the digest due at once, a quick poll, so that nothing here
# waits on the clock. Seeded with the bot stopped, so that its first pass sees the
# rows: a first digest with nothing held counts as today's. Twenty-four alerts for
# the digest — two messages' worth, one taking eighteen of them since an alert was
# trimmed to Telegram's shape.
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=0 >/dev/null
kubectl -n "$namespace" wait --for=delete pod -l app=itgraph-bot --timeout=120s >/dev/null 2>&1 || true
telegram_control reset
telegram_control refuse '{"thread": 7302}'
psql_in "$namespace" "
	INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via) VALUES
	  ('UCfakeSeedEnglish0000000', 'seed', 'personal', 'en', 'manual'),
	  ('UCfakeSeedRussian0000000', 'seed', 'personal', 'ru', 'manual'),
	  ('UCfakeSeedOther000000000', 'seed', 'personal', 'other', 'manual');
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	SELECT video, jsonb_build_object('snippet', jsonb_build_object('channelId', channel,
	         'title', 'A synthetic video for the suite, number ' || video || ', long enough to fill a digest',
	         'publishedAt', to_char((now() - interval '3 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'))),
	       now(), now(), 'count'
	FROM (SELECT 'e2eDigest' || lpad(n::text, 2, '0') AS video, 'UCfakeSeedEnglish0000000' AS channel
	      FROM generate_series(1, 24) n
	      UNION ALL SELECT 'e2eRefused0', 'UCfakeSeedRussian0000000'
	      UNION ALL SELECT 'e2eOther000', 'UCfakeSeedOther000000000') v;
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views, likes, comments)
	SELECT video_id, date_trunc('second', now()), 1000, 10, 1 FROM yt_raw_videos WHERE video_id LIKE 'e2e%';
	INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, held_at)
	SELECT 'views_spike', video_id, observed_at, 1, 5.0,
	       CASE WHEN video_id LIKE 'e2eDigest%' THEN now() END
	FROM yt_raw_video_stats WHERE video_id LIKE 'e2e%'" >/dev/null
kubectl -n "$namespace" set env deployment/itgraph-bot \
	YOUTUBE_ALERT_DIGEST_HOUR=0 ALERT_POLL_SECONDS=2 >/dev/null
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=1 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back'

digest_sent() { [ "$(read_rows "SELECT count(*) FROM yt_alerts WHERE video_id LIKE 'e2eDigest%' AND delivery = 'digest' AND route = 'en'")" = 24 ]; }
until_true 120 'the digest of twenty-four held alerts did not go out' digest_sent
telegram_calls >"$work/routes.txt"
parts="$(jq -s '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301")] | length' "$work/routes.txt")"
[ "$parts" -ge 2 ] || fail "the digest of twenty-four went as $parts message(s), not in parts"
[ "$(jq -s '[.[] | select(.method == "sendMessage") | .fields.text | length | select(. > 4096)] | length' "$work/routes.txt")" = 0 ] ||
	fail 'a message longer than Telegram takes'
jq -s -r '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301")][0].fields.text' "$work/routes.txt" |
	grep -q '24 оповещение' || fail 'the first part does not say how many it covers'
[ "$(jq -s '[.[] | select(.method == "sendMessage") | .fields.text | select(test("e2eDigest"))] | length' "$work/routes.txt")" -ge 2 ] ||
	fail 'the digest names no video'
ok 'twenty-four held alerts arrive as a digest in parts, in the English topic, each part one Telegram takes'

[ "$(read_rows "SELECT delivery FROM yt_alerts WHERE video_id = 'e2eOther000'")" = excluded ] || fail 'the other-language alert was not excluded'
jq -s -e '[.[] | select(.method == "sendMessage") | .fields.text | select(test("e2eOther000"))] | length == 0' "$work/routes.txt" >/dev/null ||
	fail 'the other-language alert was sent'
ok 'an alert of another language is excluded and sent nowhere'

refused_enough() { [ "$(read_rows "SELECT attempts >= 3 FROM yt_alerts WHERE video_id = 'e2eRefused0'")" = t ]; }
until_true 120 'the alert for the refused topic was not tried and failed' refused_enough
[ "$(read_rows "SELECT delivered_at IS NULL FROM yt_alerts WHERE video_id = 'e2eRefused0'")" = t ] || fail 'the refused alert counts as delivered'
telegram_calls >"$work/routes.txt"
# The stand-in records the refused sends too: what matters is that none went elsewhere.
jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id != "7302")
	| .fields.text | select(test("e2eRefused0"))] | length == 0' "$work/routes.txt" >/dev/null ||
	fail 'the refused alert went somewhere else'
# A few tries, as the scraper itself retries: the database was dropped and made anew
# above, and the exporter's first query after that meets a connection the drop ended.
scraped=0
for _ in 1 2 3; do
	if probe monitoring e2e-scraper '{"app.kubernetes.io/name": "prometheus"}' "$scrape" >"$work/series2.txt"; then
		scraped=1
		break
	fi
	sleep 5
done
[ "$scraped" = 1 ] || {
	kubectl -n "$namespace" logs deployment/itgraph-metrics --tail=20 >&2 || true
	fail "the scraper cannot read the series: $(tail -3 "$work/series2.txt")"
}
grep -Eq '^itgraph_alerts_failing\{platform="youtube"\} 1(\.0)?$' "$work/series2.txt" ||
	fail "the refused topic does not show in the series: $(grep itgraph_alerts_failing "$work/series2.txt")"
ok 'a refused topic fails the send, goes nowhere else, and shows in the series'

# A baseline run of the suite's own, newest of all, for an English seed of its own:
# the digest's alerts above are another seed's open event, which these would fold
# into. Its long-form videos reach a hundred views a day; two of its talks a day
# old read five thousand.
psql_in "$namespace" "INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
	VALUES ('UCfakeSeedScoring0000000', 'seed', 'personal', 'en', 'manual')" >/dev/null
yt_run="$(read_rows "
	WITH run AS (
	  INSERT INTO yt_baseline_runs (completed_at, window_days, mature_days, mature_max_days,
	    min_channel_videos, recent_videos, recent_min_videos, recent_max_days, min_band_samples,
	    min_band_spread_posts, channels_in_scope, channels_with_baseline, channels_on_fallback)
	  VALUES (now(), 28, 29, 120, 10, 20, 10, 180, 20, 100, 1, 1, 0) RETURNING id),
	ref AS (INSERT INTO yt_channel_baselines (run_id, channel_id, format, metric, median, samples, reference)
	  SELECT id, 'UCfakeSeedScoring0000000', 'long', 'views', 100, 20, 'recent' FROM run),
	ruler AS (INSERT INTO yt_metric_baselines (run_id, kind, format, metric, factor, spread, samples)
	  SELECT id, 'personal', 'long', 'views', 1, 0.5, 500 FROM run),
	point AS (INSERT INTO yt_curve_points (run_id, kind, format, metric, band, fraction, samples)
	  SELECT id, 'personal', 'long', 'views', '1260m', 1, 500 FROM run)
	SELECT id FROM run")"
psql_in "$namespace" "
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	SELECT video, jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedScoring0000000',
	         'title', 'A synthetic talk ' || video,
	         'publishedAt', to_char((now() - interval '26 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')),
	         'contentDetails', jsonb_build_object('duration', 'PT42M')),
	       now(), now(), 'count'
	FROM (VALUES ('e2eScoreA01'), ('e2eScoreA02')) v(video);
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views, likes, comments)
	SELECT video_id, date_trunc('second', now() - interval '2 hours'), 5000, NULL, NULL
	FROM yt_raw_videos WHERE video_id LIKE 'e2eScoreA%'" >/dev/null
kubectl -n "$namespace" create job e2e-yt-score-raise --from=cronjob/itgraph-yt-score >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-yt-score-raise --timeout=180s >/dev/null || fail 'the YouTube scoring pass failed'
kubectl -n "$namespace" delete job e2e-yt-score-raise >/dev/null
[ "$(read_rows "SELECT count(*) || '/' || count(folded_into) FROM yt_alerts WHERE video_id LIKE 'e2eScoreA%'")" = 2/1 ] ||
	fail "the two talks were not raised as one event: $(read_rows "SELECT count(*) || '/' || count(folded_into) FROM yt_alerts WHERE video_id LIKE 'e2eScoreA%'")"
event_sent() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301"
		and (.fields.text | test("e2eScoreA0")) and (.fields.text | test("ещё 1 видео")))] | length == 1' >/dev/null
}
until_true 120 'the scored event did not reach the English topic as one message' event_sent
ok 'a scoring pass raises two talks of one channel as one event, told once in its topic'

# The weekly list of the week the two talks were published in, as of 10:00 on the
# Monday after. Each reading is scored against the run in force when it was taken,
# so the suite's run is moved to before their reading.
psql_in "$namespace" "UPDATE yt_baseline_runs SET completed_at = now() - interval '150 minutes' WHERE id = $yt_run" >/dev/null
week="$(read_rows "SELECT to_char(date_trunc('week', (now() - interval '26 hours') AT TIME ZONE 'Europe/Moscow'), 'YYYY-MM-DD')")"
# Or now, when that Monday 10:00 has passed: on a Monday afternoon the talks of last
# Sunday were read after it, and a pass as of 10:00 would not see the reading.
monday="$(read_rows "SELECT to_char(GREATEST(date_trunc('week', (now() - interval '26 hours') AT TIME ZONE 'Europe/Moscow')
	+ interval '7 days 10 hours', now() AT TIME ZONE 'Europe/Moscow'), 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+03:00'")"
psql_in "$namespace" "DELETE FROM yt_weekly_lists WHERE week_start = '$week'" >/dev/null
kubectl -n "$namespace" create job e2e-yt-weekly --from=cronjob/itgraph-yt-weekly --dry-run=client -o json |
	jq --arg week "$week" --arg now "$monday" '.spec.template.spec.containers[0].args = ["yt", "weekly", "--week", $week, "--now", $now]' |
	kubectl -n "$namespace" create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-yt-weekly --timeout=180s >/dev/null || fail 'the weekly list failed'
kubectl -n "$namespace" delete job e2e-yt-weekly >/dev/null
[ "$(read_rows "SELECT count(*) FROM yt_weekly_lists WHERE week_start = '$week'")" = 2 ] || fail 'the week has no list per language'
listed="$(read_rows "SELECT l.route || ':' || e.video_id || ':' || e.others FROM yt_weekly_entries e
	JOIN yt_weekly_lists l ON l.id = e.list_id WHERE e.channel_id = 'UCfakeSeedScoring0000000'")"
[ "$listed" = en:e2eScoreA01:1 ] || fail "the channel is not listed once, by its first talk: $listed"
list_sent() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301"
		and (.fields.text | test("выше нормы за неделю")) and (.fields.text | test("e2eScoreA01"))
		and (.fields.text | test("ещё 1 видео канала выше нормы"))
		and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true")))] | length == 1' >/dev/null
}
until_true 120 'the weekly list did not reach the English topic, once and without a preview' list_sent
psql_in "$namespace" "DELETE FROM yt_baseline_runs WHERE id = $yt_run" >/dev/null
ok 'the weekly list names the channel once, by its best talk, and reaches its topic without a preview'

# A YouTube list computed with its second wind shown, stored as the pass stores one:
# an older talk of the suite's channel, read three times a week apart, and no entry.
# Its views are YouTube's, read from those readings at sending.
psql_in "$namespace" "
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	VALUES ('e2eWindA001', jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedScoring0000000',
	          'title', 'A synthetic talk that sped up',
	          'publishedAt', to_char((now() - interval '60 days') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')),
	          'contentDetails', jsonb_build_object('duration', 'PT42M')),
	        now(), now(), 'count');
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
	SELECT 'e2eWindA001', date_trunc('second', now() - age), views
	FROM (VALUES (interval '15 days', 5000), (interval '8 days', 5070), (interval '1 hour', 5770)) r(age, views);
	WITH list AS (
	  INSERT INTO yt_weekly_lists (week_start, route, computed_at, threshold, size, comments_min, videos_scored,
	    channels_above, second_wind_shown, second_wind_acceleration, second_wind_norm_share, second_wind_size)
	  VALUES ('2026-01-05', 'en', now(), 2, 10, 10, 0, 0, true, 3, 0.5, 5) RETURNING id)
	INSERT INTO yt_weekly_revivals (list_id, rank, channel_id, video_id, before_at, start_at, end_at,
	  acceleration, share, others)
	SELECT id, 1, 'UCfakeSeedScoring0000000', 'e2eWindA001', date_trunc('second', now() - interval '15 days'),
	       date_trunc('second', now() - interval '8 days'), date_trunc('second', now() - interval '1 hour'), 10, 7, 0
	FROM list" >/dev/null
wind_sent() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301"
		and (.fields.text | test("Второе дыхание.*\n1\\. <b>A synthetic talk that sped up</b>"))
		and (.fields.text | test("watch\\?v=e2eWindA001")) and (.fields.text | test("\\(\\+700\\)"))
		and (.fields.text | test("в 10 раз быстрее прошлой недели"))
		and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true")))] | length == 1' >/dev/null
}
until_true 120 "the YouTube list's second wind did not reach the English topic, once and without a preview" wind_sent
[ "$(read_rows "SELECT count(*) FROM yt_weekly_revivals WHERE delivered_at IS NULL")" = 0 ] ||
	fail "the YouTube list's second wind went and is not marked delivered"
psql_in "$namespace" "DELETE FROM yt_raw_videos WHERE video_id = 'e2eWindA001'" >/dev/null
ok "a YouTube list's second wind reaches its topic, with YouTube's views at its two readings"

# Telegram's weekly list, of the last week that has ended: a channel of the suite's
# own with two posts of that week's Wednesday, three hours apart, each read once at
# 110 minutes, against a run of its own completed before both. A median of 100 views,
# a factor and a fraction of 1 and a spread of 0.5: 2,000 views score 6.0 and 1,000
# score 4.6, both past the alerts' 3.7.
#
# And its second wind, switched on for this pass alone: a post of the channel twelve
# days older than the week, read a day before each of the two Mondays before it and
# six days in. Ten views a day the week before, a hundred this week: ten times faster,
# and a week at that pace seven times the channel's eight-hour norm of 100.
tg_week="$(read_rows "SELECT to_char(date_trunc('week', now() AT TIME ZONE 'Europe/Moscow') - interval '7 days', 'YYYY-MM-DD')")"
tg_noon="((DATE '$tg_week' + 2)::timestamp + interval '12 hours') AT TIME ZONE 'Europe/Moscow'"
tg_start="((DATE '$tg_week')::timestamp AT TIME ZONE 'Europe/Moscow')"
psql_in "$namespace" "
	INSERT INTO tg_channels (tg_id, username, title, discovered_via, status, kind)
	VALUES (9900000001, 'fake_e2e_weekly', 'A synthetic channel', 'manual', 'seed', 'personal');
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT 9900000001, msg, jsonb_build_object('_', 'Message', 'id', msg, 'message', 'A synthetic post ' || msg,
	         'date', to_char(published AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))
	FROM (VALUES (9001, $tg_noon), (9002, $tg_noon + interval '3 hours'),
	             (9003, $tg_start - interval '12 days')) v(msg, published);
	INSERT INTO tg_message_metrics (channel_id, msg_id, observed_at, views)
	VALUES (9900000001, 9001, $tg_noon + interval '110 minutes', 2000),
	       (9900000001, 9002, $tg_noon + interval '3 hours 110 minutes', 1000),
	       (9900000001, 9003, $tg_start - interval '8 days', 1000),
	       (9900000001, 9003, $tg_start - interval '1 day', 1070),
	       (9900000001, 9003, $tg_start + interval '6 days', 1770)" >/dev/null
tg_suite_run() { # <completed at>: a run of the suite's own, for its channel alone
	read_rows "
	WITH run AS (
	  INSERT INTO tg_baseline_runs (completed_at, mature_days, min_channel_posts, min_band_samples,
	    channels_in_scope, channels_with_baseline)
	  VALUES ($1, 28, 30, 20, 1, 1) RETURNING id),
	ref AS (INSERT INTO tg_channel_baselines (run_id, channel_id, metric, median, samples, reference)
	  SELECT id, 9900000001, 'views', 100, 40, 'mature' FROM run),
	ruler AS (INSERT INTO tg_metric_baselines (run_id, kind, metric, factor, spread, samples)
	  SELECT id, 'personal', 'views', 1, 0.5, 500 FROM run),
	point AS (INSERT INTO tg_curve_points (run_id, kind, metric, band, fraction, samples)
	  SELECT id, 'personal', 'views', band, 1, 500 FROM run, (VALUES ('105m'), ('420m')) b(band))
	SELECT id FROM run"
}
tg_run="$(tg_suite_run "$tg_noon - interval '1 hour'")"
# The second wind reads its norm from the newest run, which a restore's own refresh
# otherwise is: the same run again, completed now.
tg_newest="$(tg_suite_run 'now()')"
tg_monday="$(read_rows "SELECT to_char((DATE '$tg_week' + 7)::timestamp + interval '10 hours', 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+03:00'")"
psql_in "$namespace" "DELETE FROM tg_weekly_lists WHERE week_start = '$tg_week'" >/dev/null
kubectl -n "$namespace" create job e2e-weekly --from=cronjob/itgraph-tg-weekly --dry-run=client -o json |
	jq --arg week "$tg_week" --arg now "$tg_monday" '.spec.template.spec.containers[0].args = ["tg", "weekly", "--week", $week, "--now", $now]
		| .spec.template.spec.containers[0].env = (.spec.template.spec.containers[0].env // [])
			+ [{"name": "WEEKLY_SECOND_WIND_ENABLED", "value": "true"}]' |
	kubectl -n "$namespace" create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-weekly --timeout=180s >/dev/null || fail "Telegram's weekly list failed"
kubectl -n "$namespace" delete job e2e-weekly >/dev/null
tg_listed="$(read_rows "SELECT e.msg_id || ':' || e.others FROM tg_weekly_entries e JOIN tg_weekly_lists l ON l.id = e.list_id
	WHERE l.week_start = '$tg_week' AND e.channel_id = 9900000001")"
[ "$tg_listed" = 9001:1 ] || fail "the channel is not listed once, by its best post: $tg_listed"
tg_revived="$(read_rows "SELECT r.msg_id || ':' || l.second_wind_shown FROM tg_weekly_revivals r JOIN tg_weekly_lists l ON l.id = r.list_id
	WHERE l.week_start = '$tg_week' AND r.channel_id = 9900000001")"
[ "$tg_revived" = 9003:true ] || fail "the older post is not the list's second wind, shown: $tg_revived"
tg_list_sent() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "-100000003"
		and .fields.message_thread_id == "7303"
		and (.fields.text | test("Telegram — выше нормы за неделю")) and (.fields.text | test("t.me/fake_e2e_weekly/9001"))
		and (.fields.text | test("ещё 1 пост канала выше порога"))
		and (.fields.text | test("Второе дыхание.*\n1\\. .*\nhttps://t\\.me/fake_e2e_weekly/9003"))
		and (.fields.text | test("в 10 раз быстрее прошлой недели"))
		and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true")))] | length == 1' >/dev/null
}
until_true 120 "Telegram's weekly list did not reach its chat with its second wind, once and without a preview" tg_list_sent
[ "$(read_rows "SELECT count(*) FROM tg_weekly_revivals WHERE channel_id = 9900000001 AND delivered_at IS NULL")" = 0 ] ||
	fail 'the second wind went and is not marked delivered'
psql_in "$namespace" "DELETE FROM tg_baseline_runs WHERE id IN ($tg_run, $tg_newest); DELETE FROM tg_channels WHERE tg_id = 9900000001" >/dev/null
ok "Telegram's weekly list names the channel once, by its best post, then its older post that sped up, in its chat without a preview"

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 5, date: $at,
	chat: {id: -100000003, type: "supergroup", is_forum: true}, message_thread_id: 7301, is_topic_message: true,
	from: {id: 100000093, is_bot: false, first_name: "fake"}, text: "/status@fake_bot",
	entities: [{type: "bot_command", offset: 0, length: 16}]}}')"
status_answered() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7301"
		and (.fields.text | test("оповещений YouTube всего")))] | length == 1' >/dev/null
}
until_true 60 '/status in the English topic was not answered there' status_answered
ok '/status in a topic is answered in that topic, about YouTube'

# --- the bot's listener, and the webhook behind its token -----------------------------

say "the bot's health check answers, and its webhook takes /status once its token names the request"
telegram_control reset
# The suite alone brings a pod of its to the bot's port, both ways: the bot has
# no route here, so no policy of the role's lets anything leave for it or
# reach it. The listener is asked from such a pod, by what it answers; the
# answers to what it dispatches are the stand-in's to see.
bot=http://itgraph-bot.itgraph.svc
webhook_secret=fakeWebhookSecretSetE
kubectl apply -f - >/dev/null <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: e2e-probe-asks-the-bot
  namespace: $namespace
spec:
  podSelector:
    matchLabels: {e2e/probe: "true"}
  policyTypes: [Egress]
  egress:
    - to:
        - podSelector:
            matchLabels: {app: itgraph-bot}
      ports: [{protocol: TCP, port: 8080}]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: e2e-probe-reaches-the-bot
  namespace: $namespace
spec:
  podSelector:
    matchLabels: {app: itgraph-bot}
  policyTypes: [Ingress]
  ingress:
    - from:
        - podSelector:
            matchLabels: {e2e/probe: "true"}
      ports: [{protocol: TCP, port: 8080}]
YAML
ask_listener() { # [the webhook's token]: what the listener answered, a line each
	probe "$namespace" e2e-bot-listener '{"e2e/probe": "true"}' \
		"$(jq -n --arg script "$(cat "$here/e2e_webhook.py")" --arg address "$bot" --arg secret "${1:-}" \
			'["python3", "-c", $script, $address] + (if $secret != "" then [$secret] else [] end)')"
}
if answers="$(ask_listener)"; then
	:
else
	printf '%s\n' "$answers" >&2
	fail 'the listener did not answer as it does where the bot polls'
fi
ok 'the health check answers where the bot polls, and there is no webhook to post to'

# On its webhook: the token in the bot's environment, as the role gives it with a
# route. No route is rendered here — the cluster has neither Traefik nor cert-manager.
kubectl -n "$namespace" set env deployment/itgraph-bot TELEGRAM_WEBHOOK_SECRET="$webhook_secret" >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back on its webhook'
if answers="$(ask_listener "$webhook_secret")"; then
	:
else
	printf '%s\n' "$answers" >&2
	fail 'the webhook did not refuse a request with no token or another, and take the secret'
fi
ok 'the health check answers on the webhook too; no token or another is refused; the secret is taken'
until_true 60 '/status posted to the webhook was not answered' status_answered
ok '/status posted to the webhook is answered in its topic, and nothing is answered to a refused request'

# A route belongs where Telegram is collected, and with an issuer, and this cluster
# has neither: refused before anything is asked. The address given is one nothing
# listens on, so a refusal that failed to stop a run would reach no one.
telegram_control reset
role webhook -e itgraph_tg_api=http://127.0.0.1:1 -e itgraph_public_host=bot.example-invalid \
	-e itgraph_webhook_secret="$webhook_secret" >"$work/webhook-uncollected.log" 2>&1 &&
	fail 'a webhook was registered for an environment that does not collect'
grep -q 'itgraph_tg_collection is false' "$work/webhook-uncollected.log" ||
	fail 'the registration was not refused for not collecting'
role main -e itgraph_tg_api=http://127.0.0.1:1 -e itgraph_public_host=bot.example-invalid \
	-e itgraph_webhook_secret="$webhook_secret" >"$work/route-uncollected.log" 2>&1 &&
	fail 'a route was deployed for an environment that does not collect'
grep -q 'itgraph_tg_collection is false' "$work/route-uncollected.log" ||
	fail 'the deploy was not refused for not collecting'
role main -e itgraph_tg_api=http://127.0.0.1:1 -e itgraph_tg_collection=true \
	-e itgraph_public_host=bot.example-invalid -e itgraph_webhook_secret="$webhook_secret" >"$work/route-unissued.log" 2>&1 &&
	fail 'a route was deployed with no issuer for its certificate'
grep -q 'itgraph_cluster_issuer' "$work/route-unissued.log" || fail 'the deploy was not refused for having no issuer'
telegram_calls | jq -s -e 'map(select(.method == "deleteWebhook" or .method == "setWebhook")) == []' >/dev/null ||
	fail 'a refused run asked something of the Bot API'
ok 'a route is refused where nothing is collected and where no issuer is given, before anything is asked'

# The registration: a run of the role's own, from this machine to the stand-in, which
# the cluster alone can name — so through a port forwarded for it. Asked for an
# environment that collects.
kubectl -n e2e-telegram port-forward deployment/telegram :8081 >"$work/forward.log" 2>&1 &
forward=$!
forwarded=""
for _ in $(seq 30); do
	forwarded="$(sed -n 's/^Forwarding from 127\.0\.0\.1:\([0-9]*\) -> 8081$/\1/p' "$work/forward.log" | head -1)"
	[ -n "$forwarded" ] && break
	sleep 1
done
[ -n "$forwarded" ] || {
	cat "$work/forward.log" >&2
	fail 'the stand-in could not be forwarded'
}
role webhook -e itgraph_tg_collection=true -e itgraph_tg_api="http://127.0.0.1:$forwarded" \
	-e itgraph_public_host=bot.example-invalid -e itgraph_webhook_secret="$webhook_secret" >"$work/webhook.log" 2>&1 || {
	tail -20 "$work/webhook.log" >&2
	fail 'registering the webhook failed'
}
telegram_calls | jq -s -e --arg secret "$webhook_secret" '
	[.[] | select(.method == "deleteWebhook" or .method == "setWebhook")
	 | if .method == "setWebhook" then {method, fields} else {method} end]
	== [{method: "deleteWebhook"},
	    {method: "setWebhook", fields: {url: "https://bot.example-invalid/itgraph/webhook",
	                                    secret_token: $secret, allowed_updates: ["message", "callback_query"]}}]' >/dev/null ||
	fail "the webhook was not taken off and put on as the role is asked to: $(telegram_calls |
		jq -c -s '[.[] | select(.method == "deleteWebhook" or .method == "setWebhook")]')"
grep -qF "Telegram posts the bot's updates to https://bot.example-invalid/itgraph/webhook" "$work/webhook.log" ||
	fail 'the registration did not say where the updates are posted'
ok 'the webhook entry point takes the webhook off, then registers the address, the token and the two update types'
role webhook -e itgraph_tg_collection=true -e itgraph_tg_api="http://127.0.0.1:$forwarded" \
	-e itgraph_public_host=bot.example-invalid -e itgraph_webhook_secret="$webhook_secret" \
	-e itgraph_webhook_drop_pending=true >"$work/webhook-dropped.log" 2>&1 || {
	tail -20 "$work/webhook-dropped.log" >&2
	fail 'registering the webhook to drop the pending updates failed'
}
telegram_calls | jq -s -e '
	([.[] | select(.method == "deleteWebhook" or .method == "setWebhook") | .method]
	 == ["deleteWebhook", "setWebhook", "deleteWebhook", "setWebhook"])
	and ([.[] | select(.method == "setWebhook") | .fields.drop_pending_updates] == [null, true])' >/dev/null ||
	fail 'the pending updates were not dropped where asked alone'
# Quoted in the set of inputs, as a token with a colon in it is.
bot_token="$(sed -n 's/^itgraph_bot_token: //p' "$here/inputs/e2e.yml" | tr -d "'\"")"
[ -n "$bot_token" ] || fail "the suite's set of inputs names no bot token"
for log in "$work/webhook.log" "$work/webhook-dropped.log" "$work/webhook-uncollected.log" \
	"$work/route-uncollected.log" "$work/route-unissued.log"; do
	! grep -qF "$bot_token" "$log" || fail 'a run about the route showed the bot token'
	! grep -qF "$webhook_secret" "$log" || fail 'a run about the route showed the webhook secret'
done
ok 'the pending updates are dropped only where asked, and no run about the route shows either token or secret'
kill "$forward" 2>/dev/null || true
wait "$forward" 2>/dev/null || true

# Back on polling, and the object as the role renders it: `set env` leaves an empty
# list behind where there was none. The suite takes the webhook off the bot by hand,
# where a deploy that took the route away would tell Telegram first: this cluster
# never has a route, and the stand-in serves `getUpdates` whatever is registered, so
# it stands in for nothing of that step.
kubectl -n "$namespace" set env deployment/itgraph-bot TELEGRAM_WEBHOOK_SECRET- >/dev/null
if kubectl -n "$namespace" get deployment itgraph-bot -o json | jq -e '.spec.template.spec.containers[0].env == []' >/dev/null; then
	kubectl -n "$namespace" patch deployment itgraph-bot --type=json \
		-p '[{"op": "remove", "path": "/spec/template/spec/containers/0/env"}]' >/dev/null
fi
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back on polling'
kubectl -n "$namespace" delete networkpolicy e2e-probe-asks-the-bot e2e-probe-reaches-the-bot >/dev/null
telegram_control reset
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 6, date: $at,
	chat: {id: -100000003, type: "supergroup", is_forum: true}, message_thread_id: 7301, is_topic_message: true,
	from: {id: 100000093, is_bot: false, first_name: "fake"}, text: "/status@fake_bot",
	entities: [{type: "bot_command", offset: 0, length: 16}]}}')"
until_true 60 'the bot did not take updates by polling again' status_answered
ok 'the bot is back on polling'

# --- the top-comments button under an alert ------------------------------------------

say 'the top-comments button is put under an alerted post, and a press answers it'
# Two posts of a channel of the suite's own, their threads read, each alerted about by a message
# the bot remembers: the first sent on its own, the second carried by a digest. Seeded with the
# bot stopped, so that its first pass sees the rows.
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=0 >/dev/null
kubectl -n "$namespace" wait --for-delete pod -l app=itgraph-bot --timeout=120s >/dev/null 2>&1 || true
telegram_control reset
psql_in "$namespace" "
	INSERT INTO tg_channels (tg_id, username, title, discovered_via, status, kind)
	VALUES (9900000003, 'fake_e2e_buttons', 'A synthetic channel', 'manual', 'seed', 'personal');
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT 9900000003, msg, jsonb_build_object('_', 'Message', 'id', msg, 'message', 'A synthetic post ' || msg,
	         'date', to_char((now() - interval '3 days') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))
	FROM (VALUES (9101), (9102)) v(msg);
	INSERT INTO tg_comment_threads (channel_id, msg_id, published_at, newest_comments, first_read_at, first_stored)
	SELECT 9900000003, msg, now() - interval '3 days', 2, now(), 2 FROM (VALUES (9101), (9102)) v(msg);
	INSERT INTO tg_raw_comments (channel_id, msg_id, comment_id, read_at, payload)
	SELECT t.channel_id, t.msg_id, t.msg_id * 10 + n, t.first_read_at,
	       jsonb_build_object('_', 'Message', 'id', t.msg_id * 10 + n, 'message', 'A synthetic comment, number ' || n,
	         'date', to_char((now() - interval '2 days') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'),
	         'reactions', jsonb_build_object('results', jsonb_build_array(
	           jsonb_build_object('reaction', jsonb_build_object('emoticon', '👍'), 'count', count))))
	FROM tg_comment_threads t, (VALUES (1, 5), (2, 1)) v(n, count) WHERE t.msg_id = 9101;
	INSERT INTO tg_raw_comments (channel_id, msg_id, comment_id, read_at, payload)
	SELECT t.channel_id, t.msg_id, 91021, t.first_read_at,
	       jsonb_build_object('_', 'Message', 'id', 91021, 'message', 'A synthetic comment, never shown')
	FROM tg_comment_threads t WHERE t.msg_id = 9102;
	INSERT INTO tg_alerts (kind, channel_id, msg_id, band, value, raised_at, delivered_at, delivery, message_id)
	VALUES ('views_spike', 9900000003, 9101, 1, 4.2, now() - interval '2 days', now() - interval '2 days', 'direct', 700001),
	       ('views_spike', 9900000003, 9102, 1, 4.2, now() - interval '2 days', now() - interval '2 days', 'digest', 700002)" >/dev/null
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=1 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back'
button_alert=$(read_rows "SELECT id FROM tg_alerts WHERE channel_id = 9900000003 AND msg_id = 9101")
button_put() {
	telegram_calls | jq -s -e --arg data "tg:$button_alert" '[.[] | select(.method == "editMessageReplyMarkup"
		and .fields.chat_id == "-100000003" and .fields.message_id == "700001"
		and ((.fields.reply_markup | fromjson | .inline_keyboard) == [[{text: "👄 Топ комментариев", callback_data: $data}]]))] | length == 1' >/dev/null
}
until_true 120 'the top-comments button was not put under the message that carried the alert' button_put
# Under the one message sent on its own, and by an edit alone: nothing else was edited, no
# top comments were sent without a press, and the digest's alert is left as it was.
[ "$(telegram_calls | jq -s '[.[] | select(.method == "editMessageReplyMarkup")] | length')" = 1 ] ||
	fail "keyboards were put under other messages than the alert's own: $(telegram_calls | jq -c -s '[.[] | select(.method == "editMessageReplyMarkup") | {chat: .fields.chat_id, message: .fields.message_id}]')"
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and ((.fields.text // "") | test("Топ комментариев")))] | length')" = 0 ] ||
	fail 'the top comments were sent without a press'
[ "$(read_rows "SELECT count(*) FROM tg_alerts WHERE channel_id = 9900000003 AND msg_id = 9101 AND comments_button_at IS NOT NULL AND message_id = 700001")" = 1 ] ||
	fail 'the alert whose message got the button is not marked, or lost the id of that message'
[ "$(read_rows "SELECT count(*) FROM tg_alerts WHERE channel_id = 9900000003 AND msg_id = 9102 AND comments_button_at IS NOT NULL")" = 0 ] ||
	fail 'a button was put under a digest'
# A press on the button, as Telegram delivers one: the top comments answer it under the alert,
# as a reply to its message and without a preview. The button stays — nothing is edited away,
# and a second press sends them again — and each press is answered once.
press() { # <id of the callback query>
	telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" --arg data "tg:$button_alert" --arg id "$1" '{callback_query: {id: $id,
		from: {id: 7, is_bot: false, first_name: "fake"},
		message: {message_id: 700001, date: $at, chat: {id: -100000003, type: "supergroup", is_forum: true},
			message_thread_id: 7303, is_topic_message: true, text: "a synthetic alert"},
		chat_instance: "fake-instance", data: $data}}')"
}
answered() { # <how many times the top comments were sent under the alert>
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.message_thread_id == "7303"
		and (.fields.text | test("^👄 <b>Топ комментариев</b> к посту A synthetic channel\nhttps://t.me/fake_e2e_buttons/9101\n\n"))
		and (.fields.text | test("5👍 <i>A synthetic comment, number 1</i>\n\n1👍 <i>A synthetic comment, number 2</i>$"))
		and ((.fields.reply_parameters // "") | test("\"message_id\": ?700001"))
		and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true")))] | length == '"$1" >/dev/null
}
press fake-press-1
until_true 120 'a press on the button did not send the top comments under the alert' answered 1
[ "$(telegram_calls | jq -s '[.[] | select(.method == "answerCallbackQuery")] | length')" = 1 ] ||
	fail 'the press was not answered'
press fake-press-2
until_true 120 'a second press did not send the top comments again: the button did not stay' answered 2
[ "$(telegram_calls | jq -s '[.[] | select(.method == "answerCallbackQuery")] | length')" = 2 ] ||
	fail 'the presses were not each answered once'
[ "$(telegram_calls | jq -s '[.[] | select(.method == "editMessageReplyMarkup")] | length')" = 1 ] ||
	fail 'a press edited the message the button is on'
ok "the top-comments button is put under an alert's own message by an edit and nothing else, a press sends the top comments under it as a reply, and the button stays"
psql_in "$namespace" "DELETE FROM tg_raw_messages WHERE channel_id = 9900000003; DELETE FROM tg_channels WHERE tg_id = 9900000003" >/dev/null

# --- possible families offered to the bot ---------------------------------------------

say 'three pairs of one group are offered to the bot, a press confirms one and seeds its candidate, and the other two cards are closed'
# Four channels of the suite's own: two seeds and two candidates, each candidate joined to a
# seed by a pair confirmed already, and two descriptions naming a candidate. The job raises the
# three pairs that await review with a seed on a side, and the bot sends each as a card into
# the Telegram topic. «Да» on the first sends the candidate's card under it, where a kind is
# pressed; `apply-reviews`, run by hand, lands both in the inventory, which makes the four one
# family — and the two cards whose pair that decided are closed by an edit.
telegram_control reset
psql_in "$namespace" "
	INSERT INTO tg_channels (tg_id, username, title, discovered_via, status, kind, resolved_at) VALUES
	  (9900000011, 'fake_e2e_kern_hub', 'Kernel Hub', 'manual', 'seed', 'personal', now()),
	  (9900000012, 'fake_e2e_kern_notes', 'Kernel Notes', 'manual', 'seed', 'personal', now()),
	  (9900000013, 'fake_e2e_acme_talks', 'Acme Talks', 'manual', 'candidate', NULL, now()),
	  (9900000014, 'fake_e2e_acme_radio', 'Acme Radio', 'manual', 'seed', 'personal', now());
	INSERT INTO tg_raw_channels (channel_id, payload) VALUES
	  (9900000011, '{\"full_chat\": {\"about\": \"Our talks: @fake_e2e_acme_talks, and our radio: @fake_e2e_acme_radio\"}}'),
	  (9900000012, '{\"full_chat\": {\"about\": \"Talks by the team: @fake_e2e_acme_talks\"}}');
	INSERT INTO tg_affiliation_candidates (channel_a, channel_b, score, decision, decided_at) VALUES
	  (9900000011, 9900000012, 0.5, 'confirmed', now()),
	  (9900000013, 9900000014, 0.5, 'confirmed', now())" >/dev/null
kubectl -n "$namespace" create job e2e-families --from=cronjob/itgraph-offer-families >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-families --timeout=180s >/dev/null || fail 'the job that offers possible families failed'
kubectl -n "$namespace" delete job e2e-families >/dev/null
raised="$(read_rows "SELECT string_agg(channel_a::text || '+' || channel_b::text, ' ' ORDER BY id) FROM tg_affiliation_offers")"
[ "$raised" = '9900000011+9900000013 9900000011+9900000014 9900000012+9900000013' ] || fail "the job raised: ${raised:-nothing}"
ok 'the job run by hand raises the three pairs that await review with a seed on a side, and neither pair confirmed already'
family_cards_in_topic() { [ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000093"
	and (.fields | has("message_thread_id") | not)
	and (.fields.text | test("^🌳 Возможно, семья: ")))] | length')" = 3 ]; }
until_true 120 'the bot did not send the three cards' family_cards_in_topic
read -r family_hub family_radio family_notes <<<"$(read_rows "SELECT string_agg(id::text, ' ' ORDER BY id) FROM tg_affiliation_offers")"
read -r family_hub_message family_radio_message family_notes_message <<<"$(read_rows "SELECT string_agg(message_id::text, ' ' ORDER BY id) FROM tg_affiliation_offers")"

# What a card says, as `bot/family.py` spells it: a channel linked wherever the card names it.
family_pair_text() { # <the channel whose description names the other> <the other>: a pair's card
	printf '🌳 Возможно, семья: <a href="https://t.me/%s">@%s</a> и <a href="https://t.me/%s">@%s</a>\nВ описании <a href="https://t.me/%s">@%s</a> есть ссылка на <a href="https://t.me/%s">@%s</a>.' "$1" "$1" "$2" "$2" "$1" "$1" "$2" "$2"
}
family_message() { # <a button the card was sent with> <the recording>: that card as Telegram gives a bot its own message back — its text with every link of it as an entity, not as markup
	jq -c -s --arg chat 100000093 --arg held "$1" '
		def units: explode | map(if . > 65535 then 2 else 1 end) | add;
		def given: . as $call | .fields.text as $html
			| [$html | scan("<a href=\"([^\"]*)\">([^<]*)</a>")] as $links
			| ($html | gsub("<a href=\"[^\"]*\">(?<name>[^<]*)</a>"; "\(.name)")) as $text
			| reduce range(0; $links | length) as $i ({at: 0, entities: []};
				.at as $at | ($text[$at:] | index($links[$i][1])) as $found
				| .entities += [{type: "text_link", offset: ($text[0:($at + $found)] | units), length: ($links[$i][1] | units), url: $links[$i][0]}]
				| .at = ($at + $found + ($links[$i][1] | length)))
			| {text: $text, link_preview_options: ($call.fields.link_preview_options | fromjson), entities: .entities};
		first(.[] | select(.method == "sendMessage" and .fields.chat_id == $chat
			and ((.fields.reply_markup // "") | contains($held))) | given)' "$2"
}
family_press() { # <callback data> <the message it is on> <a button its card was sent with>: a press, as Telegram delivers one
	local message
	message="$(family_message "$3" <(telegram_calls) || true)"
	[ -n "$message" ] && [ "$message" != null ] || fail "no card the stand-in was asked for holds a button $3"
	telegram_control enqueue "$(jq -c -n --argjson at "$(date +%s)" --arg data "$1" --argjson id "$2" --argjson message "$message" '
		{callback_query: {id: ("fake-" + ($data | gsub(":"; "-"))), from: {id: 100000093, is_bot: false, first_name: "fake"},
			message: ({message_id: $id, date: $at, chat: {id: 100000093, type: "private"}} + $message),
			chat_instance: "fake-instance", data: $data}}')"
}
family_hub_talks="$(family_pair_text fake_e2e_kern_hub fake_e2e_acme_talks)"
family_hub_radio="$(family_pair_text fake_e2e_kern_hub fake_e2e_acme_radio)"
family_notes_talks="$(family_pair_text fake_e2e_kern_notes fake_e2e_acme_talks)"
family_talks_card='🌱 Канал из новой семьи
<a href="https://t.me/fake_e2e_acme_talks">@fake_e2e_acme_talks</a> — «Acme Talks»
Теперь в одной семье с <a href="https://t.me/fake_e2e_kern_hub">@fake_e2e_kern_hub</a>. Разметить?'
family_known() { # <a jq program> <the recording>: jq over the recording, told what the database holds of the offers
	local known=(--arg chat 100000093 --arg hub "$family_hub" --arg radio "$family_radio" --arg notes "$family_notes"
		--arg hub_message "$family_hub_message" --arg radio_message "$family_radio_message" --arg notes_message "$family_notes_message"
		--arg talks_message "$family_talks_message" --arg hub_talks "$family_hub_talks" --arg hub_radio "$family_hub_radio"
		--arg notes_talks "$family_notes_talks" --arg talks_card "$family_talks_card")
	jq -s -e "${known[@]}" "$@"
}
# Every call the block asserts, read from a recording of the stand-in: the same checks can be
# replayed on it off the cluster, with a call missing or altered.
family_pressed() { # <the recording>: three cards in the topic; the first decided by a press, and the candidate's card sent under it; a kind pressed there
	local answered
	family_known '
		def card($text; $offer): .[] | select(.method == "sendMessage" and .fields.chat_id == $chat and .fields.text == $text
			and (.fields | has("message_thread_id") | not) and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true"))
			and ((.fields.reply_markup | fromjson | .inline_keyboard) == [[
				{text: "✅ Да", callback_data: "tf:" + $offer + ":yes"}, {text: "❌ Нет", callback_data: "tf:" + $offer + ":no"}]]));
		([card($hub_talks; $hub)] | length == 1) and ([card($hub_radio; $radio)] | length == 1) and ([card($notes_talks; $notes)] | length == 1)
		and ([.[] | select(.method == "sendMessage" and (.fields.text | test("^🌳 Возможно, семья: ")))] | map(.fields.text)
			== [$hub_talks, $hub_radio, $notes_talks])' "$1" >/dev/null ||
		fail 'the three cards did not go into the Telegram topic, strongest first, each naming its pair and its evidence with the two buttons of its own offer and no preview'
	family_known '
		def edit($message; $text): .[] | select(.method == "editMessageText" and .fields.chat_id == $chat and .fields.message_id == $message
			and (.fields | has("reply_markup") | not) and .fields.text == $text);
		([edit($hub_message; $hub_talks + "\n\n✅ Семья")] | length == 1)
		and ([.[] | select(.method == "editMessageText" and .fields.chat_id == $chat and .fields.message_id == $hub_message)] | length == 1)
		and ([.[] | select(.method == "sendMessage" and .fields.chat_id == $chat and (.fields.text | test("^🌱 Канал из новой семьи")))]
			| length == 1 and (.[0].fields | has("message_thread_id") | not) and .[0].fields.text == $talks_card
			and ((.[0].fields.reply_parameters // "") | test("\"message_id\": ?" + $hub_message))
			and ((.[0].fields.link_preview_options // "") | test("\"is_disabled\": ?true"))
			and ((.[0].fields.reply_markup | fromjson | .inline_keyboard) == [[
				{text: "🌱 В сиды", callback_data: "tr:" + $hub + ":seed"}, {text: "🤔 Может быть", callback_data: "tr:" + $hub + ":maybe"},
				{text: "🚫 Отклонить", callback_data: "tr:" + $hub + ":reject"}]]))' "$1" >/dev/null ||
		fail '«Да» did not turn the first card to its decision without buttons and send the candidate'"'"'s card once into the topic, as a reply to it, with the review'"'"'s buttons and no preview'
	family_known '
		"tr:" + $hub as $prefix
		| ([.[] | select(.method == "editMessageReplyMarkup")] | length == 1)
		and ([.[] | select(.method == "editMessageReplyMarkup" and .fields.chat_id == $chat and .fields.message_id == $talks_message)] | length == 1)
		and ([.[] | select(.method == "editMessageReplyMarkup" and .fields.message_id == $talks_message) | .fields.reply_markup | fromjson | .inline_keyboard]
			| first == [[{text: "👤 Личный", callback_data: $prefix + ":kind:personal"}, {text: "📰 Агрегатор", callback_data: $prefix + ":kind:aggregator"}],
				[{text: "🏢 Компания", callback_data: $prefix + ":kind:company"}, {text: "💼 Вакансии", callback_data: $prefix + ":kind:vacancies"}],
				[{text: "📺 Медиа", callback_data: $prefix + ":kind:media"}, {text: "👥 Сообщество", callback_data: $prefix + ":kind:community"}],
				[{text: "📅 Событие", callback_data: $prefix + ":kind:event"}],
				[{text: "↩️ Назад", callback_data: $prefix + ":back"}]])
		and ([.[] | select(.method == "editMessageText" and .fields.chat_id == $chat and .fields.message_id == $talks_message
			and (.fields | has("reply_markup") | not) and .fields.text == ($talks_card + "\n\n✅ В сиды · медиа"))] | length == 1)
		and ([.[] | select(.method == "editMessageText" and .fields.message_id == $talks_message)] | length == 1)' "$1" >/dev/null ||
		fail '«В сиды» did not put the kinds under the candidate'"'"'s card once, and the kind did not turn the card to its decision without buttons'
	answered="$(jq -s '[.[] | select(.method == "answerCallbackQuery")] | length' "$1")"
	[ "$answered" = 3 ] || fail "the presses were answered $answered time(s), not once each"
}
family_closed() { # <the recording>: the other two cards closed, and nothing else asked of their chat
	family_known '
		def closed($message; $text): .[] | select(.method == "editMessageText" and .fields.chat_id == $chat and .fields.message_id == $message
			and (.fields | has("reply_markup") | not) and .fields.text == $text);
		([closed($radio_message; $hub_radio + "\n\nУже в одной семье")] | length == 1)
		and ([closed($notes_message; $notes_talks + "\n\nУже в одной семье")] | length == 1)' "$1" >/dev/null ||
		fail 'the two cards whose pair became one family were not closed by an edit, saying so and losing their buttons'
	# The order of it all, each once: an edit is named by the message it edited and the line it put.
	family_known '
		def asked:
			if .method == "answerCallbackQuery" then "answered"
			elif .method == "sendMessage" and (.fields.text | test("^🌱 Канал из новой семьи")) then "the candidate'"'"'s card"
			elif .method == "editMessageReplyMarkup" then "the kinds"
			elif .method == "editMessageText" then "edited " + .fields.message_id + ": " + (.fields.text | capture("\n\n(?<line>[^\n]+)$") | .line)
			else empty end;
		[.[] | asked] == ["answered", "edited " + $hub_message + ": ✅ Семья", "the candidate'"'"'s card", "answered", "the kinds", "answered",
			"edited " + $talks_message + ": ✅ В сиды · медиа", "edited " + $radio_message + ": Уже в одной семье",
			"edited " + $notes_message + ": Уже в одной семье"]' "$1" >/dev/null ||
		fail 'the calls the stand-in was asked for are not, in order and each once: three presses answered, the first card decided, the candidate'"'"'s card, the kinds, the candidate seeded, the other two closed'
}

family_press "tf:$family_hub:yes" "$family_hub_message" "tf:$family_hub:yes"
family_review_sent() { [ "$(read_rows "SELECT review_delivered_at IS NOT NULL AND review_message_id IS NOT NULL FROM tg_affiliation_offers WHERE id = $family_hub")" = t ]; }
until_true 120 '«Да» did not record the pair'"'"'s decision and send the candidate'"'"'s card' family_review_sent
family_talks_message="$(read_rows "SELECT review_message_id FROM tg_affiliation_offers WHERE id = $family_hub")"
family_press "tr:$family_hub:seed" "$family_talks_message" "tr:$family_hub:seed"
family_kinds_shown() { [ "$(telegram_calls | jq -s --arg message "$family_talks_message" '[.[] | select(.method == "editMessageReplyMarkup" and .fields.message_id == $message)] | length')" = 1 ]; }
until_true 120 '«В сиды» did not put the kinds under the candidate'"'"'s card' family_kinds_shown
family_press "tr:$family_hub:kind:media" "$family_talks_message" "tr:$family_hub:seed"
family_review_recorded() { [ "$(read_rows "SELECT review_decision::text || ':' || review_kind::text FROM tg_affiliation_offers WHERE id = $family_hub")" = seed:media ]; }
until_true 120 'the kind pressed did not record the candidate'"'"'s review' family_review_recorded
telegram_calls >"$work/families.txt"
family_pressed "$work/families.txt"
# The offers and the messages of their cards, as the database holds them, kept beside the recording
# for a replay of the checks off the cluster.
printf 'family_hub=%s\nfamily_radio=%s\nfamily_notes=%s\nfamily_hub_message=%s\nfamily_radio_message=%s\nfamily_notes_message=%s\nfamily_talks_message=%s\n' \
	"$family_hub" "$family_radio" "$family_notes" "$family_hub_message" "$family_radio_message" "$family_notes_message" "$family_talks_message" >"$work/families.env"
ok 'three possible families go to the Telegram topic as cards, «Да» turns the first to its decision and sends the candidate'"'"'s card under it as a reply, and a kind pressed there seeds the candidate'

kubectl -n "$namespace" create job e2e-reviews --from=cronjob/itgraph-detect --dry-run=client -o json |
	jq '.spec.template.spec.containers = [.spec.template.spec.containers[] | select(.name == "reviews")]' |
	kubectl -n "$namespace" create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-reviews --timeout=180s >/dev/null || fail 'apply-reviews failed by hand'
kubectl -n "$namespace" delete job e2e-reviews >/dev/null
family_one="$(read_rows "SELECT count(DISTINCT family_key) || ' family of ' || count(*) || ' channels' FROM tg_channel_families WHERE channel_id BETWEEN 9900000011 AND 9900000014")"
[ "$family_one" = '1 family of 4 channels' ] || fail "after apply-reviews the four channels are: $family_one"
talks="$(read_rows "SELECT status::text || ':' || kind::text FROM tg_channels WHERE tg_id = 9900000013")"
[ "$talks" = seed:media ] || fail "after apply-reviews the candidate is: $talks"
ok 'apply-reviews run by hand lands both decisions: the confirmed pair makes the four channels one family, and the candidate is a seed of the kind pressed'
family_lost() { [ "$(read_rows "SELECT count(*) FROM tg_affiliation_offers WHERE id IN ($family_radio, $family_notes) AND lost_at IS NOT NULL")" = 2 ]; }
until_true 120 'the two cards whose pair became one family were not closed' family_lost
telegram_calls >"$work/families.txt"
family_pressed "$work/families.txt"
family_closed "$work/families.txt"
ok 'the two cards whose pair became one family are closed by an edit that says so and takes their buttons, and nothing else is asked of the chat'
psql_in "$namespace" "DELETE FROM tg_channels WHERE tg_id BETWEEN 9900000011 AND 9900000014" >/dev/null

# --- a pair across the platforms offered to the bot -----------------------------------

say 'a pair across the platforms is offered to the bot, «Да» on its card sends the review of a YouTube channel the inventory does not hold, and a pass makes its record'
# A Telegram seed of the suite's own whose stored description links a YouTube channel by its
# handle, and a stored lookup naming that handle: a channel the inventory holds no record of,
# as such a link often is. The job raises the pair and says so in a line of counts, and the
# bot sends it as one card into the Telegram topic. «Да» sends at once, under it, the card
# that reviews the channel, where «Может быть» is pressed; `apply-reviews`, run by hand,
# makes the channel's record, confirms the pair — one family over the two platforms — and
# lands the review.
telegram_control reset
psql_in "$namespace" "
	INSERT INTO tg_channels (tg_id, username, title, discovered_via, status, kind, resolved_at) VALUES
	  (9900000015, 'fake_e2e_kern_video', 'Kernel Video', 'manual', 'seed', 'personal', now());
	INSERT INTO tg_raw_channels (channel_id, payload) VALUES
	  (9900000015, '{\"full_chat\": {\"about\": \"Our podcast: https://www.youtube.com/@fake_e2e_kern_podcast\"}}');
	INSERT INTO yt_raw_lookups (kind, value, channel_id, fetched_at) VALUES
	  ('handle', 'fake_e2e_kern_podcast', 'UCfakeE2EPodcast00000000', now())" >/dev/null
kubectl -n "$namespace" create job e2e-cross-family --from=cronjob/itgraph-offer-families >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-cross-family --timeout=180s >/dev/null || fail 'the job that offers possible families failed'
said="$(kubectl -n "$namespace" logs "job/e2e-cross-family" | sed -n 's/^cross: //p')"
kubectl -n "$namespace" delete job e2e-cross-family >/dev/null
case "$said" in '1 pair(s) proposed, '*) ;; *) fail "the job said of the pairs across the platforms: ${said:-nothing}" ;; esac
ok 'the job run by hand raises the pair across the platforms, and says so in a line of counts'
cross_card_in_topic() { [ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000093"
	and (.fields | has("message_thread_id") | not)
	and (.fields.text | test("^🌳 Возможно, семья: ")))] | length')" = 1 ]; }
until_true 120 'the bot did not send the pair'"'"'s card into the Telegram topic' cross_card_in_topic
read -r family_cross family_cross_message <<<"$(read_rows "SELECT id::text || ' ' || message_id::text FROM affiliation_offers
	WHERE tg_channel_id = 9900000015 AND yt_channel_id = 'UCfakeE2EPodcast00000000' AND delivered_at IS NOT NULL")"
[ -n "${family_cross_message:-}" ] || fail 'no offer of the pair across the platforms has its card sent'

# What the two cards say, as `bot/family.py` spells them: a channel linked wherever the card names it.
family_cross_card='🌳 Возможно, семья: <a href="https://t.me/fake_e2e_kern_video">@fake_e2e_kern_video</a> и <a href="https://www.youtube.com/channel/UCfakeE2EPodcast00000000">UCfakeE2EPodcast00000000</a>

Склеит: <a href="https://t.me/fake_e2e_kern_video">@fake_e2e_kern_video</a> и <a href="https://www.youtube.com/channel/UCfakeE2EPodcast00000000">UCfakeE2EPodcast00000000</a> — пока по одному.

В описании <a href="https://t.me/fake_e2e_kern_video">@fake_e2e_kern_video</a> есть ссылка на YouTube-канал.'
family_cross_review='🌱 Канал из новой семьи
<a href="https://www.youtube.com/channel/UCfakeE2EPodcast00000000">UCfakeE2EPodcast00000000</a>
Теперь в одной семье с <a href="https://t.me/fake_e2e_kern_video">@fake_e2e_kern_video</a>. Разметить?'
family_press "cf:$family_cross:yes" "$family_cross_message" "cf:$family_cross:yes"
cross_review_sent() { [ "$(read_rows "SELECT review_yt_delivered_at IS NOT NULL AND review_yt_message_id IS NOT NULL FROM affiliation_offers WHERE id = $family_cross")" = t ]; }
until_true 120 '«Да» did not record the pair'"'"'s decision and send the channel'"'"'s card' cross_review_sent
read -r family_cross_review_message <<<"$(read_rows "SELECT review_yt_message_id FROM affiliation_offers WHERE id = $family_cross")"
family_press "cy:$family_cross:maybe" "$family_cross_review_message" "cy:$family_cross:maybe"
cross_review_recorded() { [ "$(read_rows "SELECT review_yt_decision::text FROM affiliation_offers WHERE id = $family_cross")" = maybe ]; }
until_true 120 '«Может быть» did not record the channel'"'"'s review' cross_review_recorded
telegram_calls >"$work/cross.txt"
cross_pressed() { # <the recording>: the pair's card in the topic, decided by a press, the channel's card sent under it, and that decided by a press too
	jq -s -e --arg chat 100000093 --arg cross "$family_cross" --arg cross_message "$family_cross_message" \
		--arg review_message "$family_cross_review_message" --arg card "$family_cross_card" --arg review "$family_cross_review" '
		def sent($text; $reply): .[] | select(.method == "sendMessage" and .fields.chat_id == $chat and .fields.text == $text
			and (.fields | has("message_thread_id") | not) and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true"))
			and (($reply == "" or ((.fields.reply_parameters // "") | test("\"message_id\": ?" + $reply)))));
		def edited($message; $text): .[] | select(.method == "editMessageText" and .fields.chat_id == $chat and .fields.message_id == $message
			and (.fields | has("reply_markup") | not) and .fields.text == $text);
		([sent($card; "")] | length == 1)
		and ([sent($card; "")] | first | (.fields.reply_markup | fromjson | .inline_keyboard) == [[
			{text: "✅ Да", callback_data: "cf:" + $cross + ":yes"}, {text: "❌ Нет", callback_data: "cf:" + $cross + ":no"}]])
		and ([edited($cross_message; $card + "\n\n✅ Семья")] | length == 1)
		and ([.[] | select(.method == "editMessageText" and .fields.message_id == $cross_message)] | length == 1)
		and ([sent($review; $cross_message)] | length == 1)
		and ([sent($review; $cross_message)] | first | (.fields.reply_markup | fromjson | .inline_keyboard) == [[
			{text: "🌱 В сиды", callback_data: "cy:" + $cross + ":seed"}, {text: "🤔 Может быть", callback_data: "cy:" + $cross + ":maybe"},
			{text: "🚫 Отклонить", callback_data: "cy:" + $cross + ":reject"}]])
		and ([edited($review_message; $review + "\n\n🤔 Может быть")] | length == 1)
		and ([.[] | select(.method == "editMessageText" and .fields.message_id == $review_message)] | length == 1)
		and ([.[] | select(.method == "sendMessage" and .fields.chat_id == $chat
			and (.fields.text | test("^🌳 Возможно, семья: |^🌱 Канал из новой семьи")))] | map(.fields.text) == [$card, $review])
		and ([.[] | select(.method == "answerCallbackQuery")] | length == 2)' "$1" >/dev/null ||
		fail 'the pair across the platforms did not go into the Telegram topic as one card naming both channels, what it joins and its evidence, with the two buttons of its offer and no preview; or «Да» did not turn it to its decision and send the channel'"'"'s card once under it, where «Может быть» did not turn that card to its decision'
}
cross_pressed "$work/cross.txt"
ok 'a pair across the platforms goes to the Telegram topic as one card, «Да» turns it to its decision and sends the card of a YouTube channel the inventory does not hold under it as a reply, and «Может быть» there turns that card to its decision'

kubectl -n "$namespace" create job e2e-cross-reviews --from=cronjob/itgraph-detect --dry-run=client -o json |
	jq '.spec.template.spec.containers = [.spec.template.spec.containers[] | select(.name == "reviews")]' |
	kubectl -n "$namespace" create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-cross-reviews --timeout=180s >/dev/null || fail 'apply-reviews failed by hand'
kubectl -n "$namespace" delete job e2e-cross-reviews >/dev/null
cross_record="$(read_rows "SELECT status::text || ':' || discovered_via::text FROM yt_channels WHERE channel_id = 'UCfakeE2EPodcast00000000'")"
[ "$cross_record" = 'maybe:affiliation' ] || fail "after apply-reviews the channel is: ${cross_record:-not recorded}"
cross_one="$(read_rows "SELECT count(DISTINCT family_key) || ' family of ' || count(*) || ' channels' FROM channel_families
	WHERE (platform = 'tg' AND channel_id = '9900000015') OR channel_id = 'UCfakeE2EPodcast00000000'")"
[ "$cross_one" = '1 family of 2 channels' ] || fail "after apply-reviews the two channels are: $cross_one"
ok 'apply-reviews run by hand lands both decisions: the confirmed pair makes the record of a channel the inventory did not hold, with the review pressed for it, and makes the two channels one family'
psql_in "$namespace" "DELETE FROM tg_channels WHERE tg_id = 9900000015; DELETE FROM yt_raw_lookups WHERE value = 'fake_e2e_kern_podcast';
	DELETE FROM yt_channels WHERE channel_id = 'UCfakeE2EPodcast00000000'" >/dev/null

# --- a pair by a listed link, and the name a listed link parks -------------------------

say 'a pair that a YouTube channel'"'"'s listed link proposes goes to the bot as one card saying the link is among its links, and a derivation parks the name of a listed link to a channel the inventory does not hold'
# A Telegram seed of the suite's own, and a YouTube seed whose stored reading — what the
# reader of channel links keeps from the site, seeded here since this environment has no
# route to it — lists that seed and a username the inventory does not hold. The job that
# offers possible families proposes the pair by the listed link alone, and the bot sends it
# as one card whose line says where the link was. The derivation, run by hand, parks the
# unknown name with the YouTube channel as its link source. «Нет» then closes the card, so
# that nothing of the pair is left to ask of the chat.
telegram_control reset
psql_in "$namespace" "
	INSERT INTO tg_channels (tg_id, username, title, discovered_via, status, kind, resolved_at) VALUES
	  (9900000016, 'fake_e2e_kern_notes', 'Kernel Notes', 'manual', 'seed', 'personal', now());
	INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via) VALUES
	  ('UCfakeE2EListed000000000', 'seed', 'personal', 'en', 'manual');
	INSERT INTO yt_raw_channels (channel_id, payload, fetched_at) VALUES
	  ('UCfakeE2EListed000000000', '{\"snippet\": {\"title\": \"Synthetic Talks Hub\", \"customUrl\": \"@synthetic_talks_hub\"}}', now());
	INSERT INTO yt_raw_channel_links (channel_id, links, bytes, fetched_at) VALUES
	  ('UCfakeE2EListed000000000', '[{\"title\": \"Fake Notes (Telegram)\", \"address\": \"t.me/fake_e2e_kern_notes\"},
	    {\"title\": \"Fake Nobody (Telegram)\", \"address\": \"t.me/fake_e2e_linked_nobody\"}]', 0, now())" >/dev/null
kubectl -n "$namespace" create job e2e-listed-family --from=cronjob/itgraph-offer-families >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-listed-family --timeout=180s >/dev/null || fail 'the job that offers possible families failed'
said="$(kubectl -n "$namespace" logs "job/e2e-listed-family" | sed -n 's/^cross: //p')"
kubectl -n "$namespace" delete job e2e-listed-family >/dev/null
case "$said" in '1 pair(s) proposed, '*) ;; *) fail "the job said of the pairs across the platforms: ${said:-nothing}" ;; esac
where="$(read_rows "SELECT description_direction::text || ':' || youtube_link_place::text FROM affiliation_candidates
	WHERE tg_channel_id = 9900000016 AND yt_channel_id = 'UCfakeE2EListed000000000'")"
[ "$where" = yt_to_tg:listed ] || fail "the pair's evidence says the link was: ${where:-nothing}"
ok 'the job run by hand raises the pair a listed link proposes, and its evidence says the YouTube channel wrote its link among its links'

# What the card says, as `bot/family.py` spells it: the link among the channel's links, and
# its description not said to carry it.
family_listed_card='🌳 Возможно, семья: <a href="https://t.me/fake_e2e_kern_notes">@fake_e2e_kern_notes</a> и <a href="https://www.youtube.com/@synthetic_talks_hub">«Synthetic Talks Hub»</a>

Склеит: <a href="https://t.me/fake_e2e_kern_notes">@fake_e2e_kern_notes</a> и <a href="https://www.youtube.com/@synthetic_talks_hub">«Synthetic Talks Hub»</a> — пока по одному.

В ссылках YouTube-канала есть <a href="https://t.me/fake_e2e_kern_notes">@fake_e2e_kern_notes</a>.'
listed_card_in_topic() { [ "$(telegram_calls | jq -s --arg card "$family_listed_card" '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000093" and (.fields | has("message_thread_id") | not) and .fields.text == $card)] | length')" = 1 ]; }
until_true 120 'the bot did not send the pair'"'"'s card into the Telegram topic' listed_card_in_topic
read -r family_listed family_listed_message <<<"$(read_rows "SELECT id::text || ' ' || message_id::text FROM affiliation_offers
	WHERE tg_channel_id = 9900000016 AND yt_channel_id = 'UCfakeE2EListed000000000' AND delivered_at IS NOT NULL")"
[ -n "${family_listed_message:-}" ] || fail 'no offer of the pair by a listed link has its card sent'
telegram_calls >"$work/listed.txt"
listed_sent() { # <the recording>: the card once in the topic, with the two buttons of its offer and no preview, and no other card or review asked of the chat
	jq -s -e --arg chat 100000093 --arg offer "$family_listed" --arg card "$family_listed_card" '
		([.[] | select(.method == "sendMessage" and .fields.chat_id == $chat and .fields.text == $card
			and (.fields | has("message_thread_id") | not) and ((.fields.link_preview_options // "") | test("\"is_disabled\": ?true")))] | length == 1)
		and ([.[] | select(.method == "sendMessage" and (.fields.text | test("^🌳 Возможно, семья: |^🌱 Канал из новой семьи")))] | map(.fields.text) == [$card])
		and ([.[] | select(.method == "sendMessage" and .fields.text == $card)] | first | (.fields.reply_markup | fromjson | .inline_keyboard) == [[
			{text: "✅ Да", callback_data: "cf:" + $offer + ":yes"}, {text: "❌ Нет", callback_data: "cf:" + $offer + ":no"}]])' "$1" >/dev/null ||
		fail 'the pair by a listed link did not go into the Telegram topic as one card saying the link is among the YouTube channel'"'"'s links, with the two buttons of its offer and no preview'
}
listed_sent "$work/listed.txt"
ok 'a pair that a listed link proposes goes to the Telegram topic as one card whose line says the link is among the YouTube channel'"'"'s links'

# The derivation, as its container runs it before the alerts: the unknown name is pending,
# with the YouTube channel as its link source — and the seed'"'"'s, which the inventory holds, is not.
kubectl -n "$namespace" create job e2e-listed-derive --from=cronjob/itgraph-detect --dry-run=client -o json |
	jq '.spec.template.spec.containers = [.spec.template.spec.containers[] | select(.name == "tg-alerts")]' |
	kubectl -n "$namespace" create -f - >/dev/null
kubectl -n "$namespace" wait --for=condition=complete job/e2e-listed-derive --timeout=180s >/dev/null || fail 'the derivation run by hand failed'
kubectl -n "$namespace" delete job e2e-listed-derive >/dev/null
parked="$(read_rows "SELECT string_agg(username, ',' ORDER BY username) FROM tg_pending_link_sources WHERE yt_channel_id = 'UCfakeE2EListed000000000'")"
[ "$parked" = fake_e2e_linked_nobody ] || fail "the names the derivation parked for the reading are: ${parked:-none}"
[ "$(read_rows "SELECT attempts FROM tg_pending_mentions WHERE username = 'fake_e2e_linked_nobody'")" = 0 ] || fail 'the parked name is not waiting for a resolution as a mentioned one does'
ok 'a derivation over a stored reading parks the name of a listed link to a channel the inventory does not hold, with the YouTube channel as its link source, and parks nothing for a channel the inventory holds'

family_press "cf:$family_listed:no" "$family_listed_message" "cf:$family_listed:no"
listed_closed() { [ "$(read_rows "SELECT decision::text FROM affiliation_offers WHERE id = $family_listed")" = rejected ]; }
until_true 120 '«Нет» did not record the pair'"'"'s decision' listed_closed
psql_in "$namespace" "DELETE FROM tg_channels WHERE tg_id = 9900000016; DELETE FROM tg_pending_mentions WHERE username = 'fake_e2e_linked_nobody';
	DELETE FROM yt_channels WHERE channel_id = 'UCfakeE2EListed000000000'" >/dev/null

# --- a summary written into an alert sent without one ----------------------------------

say 'a summary stored after an alert went is written into the message that carried it on its own'
# Two videos of a seed channel of the suite's own, a summary of each stored a day after their
# alerts went two days ago: the first sent on its own by a message the bot remembers, the second
# carried by a digest, whose message it remembers too. Seeded with the bot stopped, so that its
# first pass sees the rows.
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=0 >/dev/null
kubectl -n "$namespace" wait --for=delete pod -l app=itgraph-bot --timeout=120s >/dev/null 2>&1 || true
telegram_control reset
psql_in "$namespace" "
	INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
	VALUES ('UCfakeSeedSummary0000000', 'seed', 'personal', 'en', 'manual');
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	SELECT video, jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedSummary0000000',
	         'title', 'A synthetic video for the suite, ' || video,
	         'publishedAt', to_char((now() - interval '2 days 4 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'))),
	       now(), now(), 'count'
	FROM (VALUES ('e2eSummary1'), ('e2eSummary2')) v(video);
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views, likes, comments)
	SELECT video_id, date_trunc('second', now() - interval '2 days'), 1000, 10, 1
	FROM yt_raw_videos WHERE video_id LIKE 'e2eSummary%';
	INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, raised_at, delivered_at, delivery, route, message_id)
	VALUES ('views_spike', 'e2eSummary1', date_trunc('second', now() - interval '2 days'), 1, 5.0,
	        now() - interval '2 days', now() - interval '2 days', 'direct', 'en', 700101),
	       ('views_spike', 'e2eSummary2', date_trunc('second', now() - interval '2 days'), 1, 5.0,
	        now() - interval '2 days', now() - interval '2 days', 'digest', 'en', 700102);
	INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
	SELECT video, 'en', 'en', 'asr', jsonb_build_array(jsonb_build_object('start', 0, 'duration', 1000, 'text', 'an invented line')),
	       now() - interval '2 days'
	FROM (VALUES ('e2eSummary1'), ('e2eSummary2')) v(video);
	INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key, text, input_tokens, output_tokens, summarized_at)
	VALUES ('e2eSummary1', 'en', now() - interval '2 days', 'e2e-synthetic', 'An invented summary, number one.', 1, 1, now() - interval '1 day'),
	       ('e2eSummary2', 'en', now() - interval '2 days', 'e2e-synthetic', 'An invented summary, number two.', 1, 1, now() - interval '1 day')" >/dev/null
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=1 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back'
summary_written_in() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageText"
		and .fields.chat_id == "-100000003" and .fields.message_id == "700101"
		and (.fields.text | contains("📝 <i>An invented summary, number one.</i>"))
		and (.fields.text | contains("https://www.youtube.com/watch?v=e2eSummary1")))] | length == 1' >/dev/null
}
until_true 120 'the summary was not written into the message that carried the alert on its own' summary_written_in
# Into that one message, by an edit that names the text alone — no keyboard, no preview options —
# and by no message: the digest's message is left as it was, and the alert alone is marked.
[ "$(telegram_calls | jq -s '[.[] | select(.method == "editMessageText")] | length')" = 1 ] ||
	fail "summaries were written into other messages than the alert's own: $(telegram_calls | jq -c -s '[.[] | select(.method == "editMessageText") | {chat: .fields.chat_id, message: .fields.message_id}]')"
[ "$(telegram_calls | jq -s '[.[] | select(.method == "editMessageText") | .fields | keys] | all(. == ["chat_id", "message_id", "parse_mode", "text"])')" = true ] ||
	fail "an edit names more than the text: $(telegram_calls | jq -c -s '[.[] | select(.method == "editMessageText") | .fields | keys]')"
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and ((.fields.text // "") | contains("An invented summary")))] | length')" = 0 ] ||
	fail 'the summary was sent as a message'
[ "$(read_rows "SELECT count(*) FROM yt_alerts WHERE video_id = 'e2eSummary1' AND summary_added_at IS NOT NULL AND message_id = 700101")" = 1 ] ||
	fail 'the alert whose message got its summary is not marked, or lost the id of that message'
[ "$(read_rows "SELECT count(*) FROM yt_alerts WHERE video_id = 'e2eSummary2' AND summary_added_at IS NOT NULL")" = 0 ] ||
	fail 'a summary was written into a digest'
ok "a summary stored after an alert went is written into the message that carried it on its own, by an edit naming the text alone — and into no digest, and by no message"

# --- the chapter list of an alerted video ---------------------------------------------

say 'an alert carries the chapter list of its video'"'"'s description, each timestamp a link to its moment, and a digest of two such lists arrives as two messages'
# Three videos of a seed channel of the suite's own, each with a description listing thirty chapters a minute
# apart, titled shortly enough that all thirty stay within a thousand characters: the first alerted about on its
# own, the other two held for the digest. Seeded with the bot stopped, so that its first pass sees the rows. The
# other blocks' seeds carry no description, so no other message of the suite carries a list.
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=0 >/dev/null
kubectl -n "$namespace" wait --for=delete pod -l app=itgraph-bot --timeout=120s >/dev/null 2>&1 || true
telegram_control reset
psql_in "$namespace" "
	INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
	VALUES ('UCfakeSeedChapters000000', 'seed', 'personal', 'en', 'manual');
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	SELECT video, jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedChapters000000',
	         'title', 'A synthetic video for the suite, ' || video,
	         'publishedAt', to_char((now() - interval '3 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'),
	         'description', (SELECT string_agg(lpad(n::text, 2, '0') || ':00 A synthetic chapter ' || (n + 1), E'\n') FROM generate_series(0, 29) n))),
	       now(), now(), 'count'
	FROM (VALUES ('e2eChaptr01'), ('e2eChaptr02'), ('e2eChaptr03')) v(video);
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views, likes, comments)
	SELECT video_id, date_trunc('second', now() - interval '3 hours'), 1000, 10, 1
	FROM yt_raw_videos WHERE video_id LIKE 'e2eChaptr%';
	INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, raised_at, held_at)
	SELECT 'views_spike', video_id, observed_at, 1, 5.0, observed_at,
	       CASE WHEN video_id = 'e2eChaptr01' THEN NULL ELSE now() END
	FROM yt_raw_video_stats WHERE video_id LIKE 'e2eChaptr%'" >/dev/null
kubectl -n "$namespace" scale deployment itgraph-bot --replicas=1 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back'

carries_its_list() { # <a video of the block>: one message in the English topic carries it, with its thirty chapters after its link, each timestamp a link to its moment
	telegram_calls | jq -s -e --arg video "$1" '
		[.[] | select(.method == "sendMessage" and .fields.chat_id == "-100000003" and .fields.message_thread_id == "7301"
			and (.fields.text | contains("https://www.youtube.com/watch?v=" + $video)))] as $carrying
		| ($carrying | length) == 1
		and (($carrying[0].fields.text | index("🕐 Таймкоды"))
			> ($carrying[0].fields.text | index("https://www.youtube.com/watch?v=" + $video)))
		and [$carrying[0].fields.text | scan("v=" + $video + "&amp;t=([0-9]+)\">([0-9:]+)</a>")]
			== [range(0; 30) | [(60 * . | tostring), (. | tostring | if length < 2 then "0" + . else . end) + ":00"]]' >/dev/null
}
lists_carried() { carries_its_list e2eChaptr01 && carries_its_list e2eChaptr02 && carries_its_list e2eChaptr03; }
until_true 120 'the chapter list of an alerted video did not reach the English topic after its video'"'"'s link' lists_carried
# The alert on its own by one message, and the digest as two — two entries of thirty links are past one message's
# length — each one entry with its list; and no message of the block edited, no summary of these videos being stored.
[ "$(read_rows "SELECT string_agg(delivery::text, ',' ORDER BY video_id) FROM yt_alerts WHERE video_id LIKE 'e2eChaptr%'")" = direct,digest,digest ] ||
	fail "the three alerts were not delivered as one message and a digest: $(read_rows "SELECT string_agg(delivery::text, ',' ORDER BY video_id) FROM yt_alerts WHERE video_id LIKE 'e2eChaptr%'")"
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and ((.fields.text // "") | test("e2eChaptr")))] | length')" = 3 ] ||
	fail 'the three alerts went as other than three messages'
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and ((.fields.text // "") | test("оповещение\\(й\\) \\(1/2\\)|Продолжение \\(2/2\\)")))
	| select(([.fields.text | scan("watch\\?v=e2eChaptr0[0-9]\\n")] | length) != 1)] | length')" = 0 ] ||
	fail 'a part of the digest carries other than one entry with its list'
[ "$(telegram_calls | jq -s '[.[] | select(.method == "editMessageText" and ((.fields.text // "") | test("e2eChaptr")))] | length')" = 0 ] ||
	fail 'the message of an alert about a video with chapters was edited, no summary being due'
ok "an alert carries the chapter list of its video's description after its link, each timestamp a link to its moment, by one message and no edit — and a digest of two such lists arrives as two messages, each one entry with its list"

kubectl -n "$namespace" set env deployment/itgraph-bot ALERT_QUIET_FROM_HOUR- ALERT_QUIET_TO_HOUR- \
	YOUTUBE_ALERT_QUIET_FROM_HOUR- YOUTUBE_ALERT_QUIET_TO_HOUR- YOUTUBE_ALERT_DIGEST_HOUR- ALERT_POLL_SECONDS- >/dev/null
telegram_control reset
psql_in "$namespace" "DELETE FROM yt_raw_videos WHERE video_id LIKE 'e2e%'; DELETE FROM yt_channels WHERE channel_id LIKE 'UCfakeSeed%'" >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null

# --- the topic radar ----------------------------------------------------------------

say 'a listed subscriber starts, the radar passes one video and covers its twin, one message reaches the subscriber with its button, and once they turn the topics off the next passed video makes no copy'
# The subscriber list lives in the bot's Secret alone; the database keeps a hash.
# The role is run again with it, as a deploy would, and the bot restarts holding it.
# The radar's quiet hours are taken off for this block, as the topics' were above,
# and put back at its end: nothing here waits on the clock.
role main -e '{"itgraph_bot_subscribers": [100000001]}' >"$work/radar-role.log" 2>&1 || {
	tail -40 "$work/radar-role.log" >&2
	fail 'the role with a subscriber failed'
}
kubectl -n "$namespace" set env deployment/itgraph-bot YOUTUBE_RADAR_QUIET_FROM_HOUR=0 YOUTUBE_RADAR_QUIET_TO_HOUR=0 >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null || fail 'the bot did not come back with a subscriber'
telegram_control reset
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 9, date: $at,
	chat: {id: 100000001, type: "private", first_name: "fake"},
	from: {id: 100000001, is_bot: false, first_name: "fake"},
	text: "/start", entities: [{type: "bot_command", offset: 0, length: 6}]}}')"
started() { [ "$(sent_to 100000001 none)" = 1 ]; }
until_true 90 'the subscriber was not answered' started
[ "$(read_rows 'SELECT count(*) FROM bot_subscribers')" = 1 ] || fail 'the start was not recorded'
ok 'a listed private chat is answered and recorded'
# The start's answer is the chat's only message so far. Cleared, so that the
# radar's is the one message the stand-in is asked for below.
telegram_control reset

# Two long English videos that alerted: judged by their titles, their subjects
# far apart. Two Russian channels of the suite's, of no family of their own,
# each post the covered video's title exactly: two families, where one alone
# would still pass. A Cyrillic text of each channel's own stands beside it, so
# that the embedding job labels the channel Russian: half its texts are Cyrillic.
# The passed video has a summary stored with its Russian text beside it — under
# a summarizer that is not the configured one, so the candidate is still judged
# by its title — for the message to quote: the bot reads the column under its
# grant here and nowhere else.
psql_in "$namespace" "
	INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
	VALUES ('UCfakeSeedRadar000000000', 'seed', 'personal', 'en', 'manual');
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	SELECT video, jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedRadar000000000',
	         'title', title, 'description', '',
	         'publishedAt', to_char((now() - interval '1 day') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')),
	         'contentDetails', jsonb_build_object('duration', 'PT12M30S')), now(), now(), 'count'
	FROM (VALUES ('e2eRadarP01', 'Cooking sourdough bread at home'),
	             ('e2eRadarC01', 'Quantum computing explained')) v(video, title);
	INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
	VALUES ('e2eRadarP01', 'en', 'en', 'asr',
	        jsonb_build_array(jsonb_build_object('start', 0, 'duration', 1000, 'text', 'an invented line')), now());
	INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key, text, text_ru, input_tokens, output_tokens, summarized_at)
	VALUES ('e2eRadarP01', 'en', now(), 'e2e-synthetic', 'An invented summary, in English.',
	        'Выдуманная аннотация на русском.', 1, 1, now());
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
	SELECT video_id, date_trunc('second', now() - interval '2 hours'), 1000
	FROM yt_raw_videos WHERE video_id LIKE 'e2eRadar%';
	INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, raised_at)
	SELECT 'views_spike', video_id, observed_at, 1, 5.0, observed_at
	FROM yt_raw_video_stats WHERE video_id LIKE 'e2eRadar%';
	INSERT INTO yt_radar_candidates (video_id, alert_id)
	SELECT v.video_id, (SELECT min(a.id) FROM yt_alerts a WHERE a.video_id = v.video_id)
	FROM yt_raw_videos v WHERE v.video_id LIKE 'e2eRadar%';
	INSERT INTO tg_channels (tg_id, username, status, kind, discovered_via) VALUES
	 (9900000001, 'fake_e2e_radar1', 'seed', 'personal', 'manual'),
	 (9900000002, 'fake_e2e_radar2', 'seed', 'personal', 'manual');
	WITH posts AS (SELECT now() - interval '2 hours' AS at)
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT channel, number, jsonb_build_object('_', 'Message', 'id', number, 'message', body,
	   'date', to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))
	FROM posts, (VALUES (9900000001, 1, 'Русский пост о чём угодно'),
	                     (9900000001, 2, 'Quantum computing explained'),
	                     (9900000002, 1, 'Ещё один русский пост ни о чём')) v(channel, number, body)" >/dev/null

# The embedding job, as its CronJob runs it before anything else wakes: it
# labels every channel with the language its texts give it — the radar reads
# the label, and counts nothing — and embeds what is due in the suite's
# database. Its pod reaches the database alone, as the job's does.
probe "$namespace" e2e-embed '{"itgraph/database": "true"}' \
	'["itgraph", "embed"]' '{"activeDeadlineSeconds": 280}' \
	'{"envFrom": [{"configMapRef": {"name": "itgraph-config"}}, {"secretRef": {"name": "itgraph-database"}}]}' ||
	fail 'the embedding job failed'
# The second family's post arrives after the night's run and has no vector: the
# pass makes it itself, as it makes a post of the last hours, and only then is
# the twin covered by two families rather than one.
psql_in "$namespace" "
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT 9900000002, 2, jsonb_build_object('_', 'Message', 'id', 2, 'message', 'Quantum computing explained',
	   'date', to_char((now() - interval '2 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))" >/dev/null

# The radar CronJob exists only where a YouTube key is configured, and this
# cluster has none: the pass runs in a pod of the suite's, reaching the
# database alone, as the job would.
probe "$namespace" e2e-radar '{"itgraph/database": "true"}' \
	'["itgraph", "yt", "radar"]' '{"activeDeadlineSeconds": 300}' \
	'{"envFrom": [{"configMapRef": {"name": "itgraph-config"}}, {"secretRef": {"name": "itgraph-database"}}]}' ||
	fail 'the radar pass failed'
[ "$(read_rows "SELECT verdict::text FROM yt_radar_candidates WHERE video_id = 'e2eRadarP01'")" = passed ] ||
	fail 'the uncovered video did not pass'
[ "$(read_rows "SELECT verdict::text FROM yt_radar_candidates WHERE video_id = 'e2eRadarC01'")" = covered ] ||
	fail 'the covered video did not come out covered'
[ "$(read_rows "SELECT families FROM yt_radar_candidates WHERE video_id = 'e2eRadarC01'")" = 2 ] ||
	fail 'the covered video was not covered by two families'
[ "$(read_rows 'SELECT count(*) FROM yt_radar_deliveries')" = 1 ] || fail 'the covered twin got a copy, or the passed one did not get exactly one'

radar_sent() { [ "$(sent_to 100000001 none)" = 1 ]; }
until_true 120 'the radar alert did not reach the subscriber' radar_sent
# One message to the chat in all, so the one with no thread is the only one,
# and the radar's: its heading first.
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001")] | length')" = 1 ] ||
	fail 'the subscriber was sent other than one message'
telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001")][0].fields.text
	| startswith("🔥")' >/dev/null || fail 'the radar message does not open with its heading'
telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001")][0].fields.text
	| contains("📝 <i>Выдуманная аннотация на русском.</i>") and (contains("An invented summary, in English.") | not)' >/dev/null ||
	fail 'the radar message does not quote the Russian text beside the summary, and the English summary alone'

# A reading stored after the message: the button goes under it on a later pass,
# by an edit alone. (The comments job needs a YouTube key, which this cluster
# has none of, so the reading is seeded as one would leave it.)
psql_in "$namespace" "
	INSERT INTO yt_comment_reads (video_id, urgent_read_at, urgent_stored, urgent_total)
	VALUES ('e2eRadarP01', now(), 1, 1);
	INSERT INTO yt_raw_comment_threads (video_id, thread_id, position, read_at, payload)
	VALUES ('e2eRadarP01', 'fakethread0001', 0, now(), '{}')" >/dev/null
buttoned() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageReplyMarkup"
		and .fields.chat_id == "100000001"
		and ((.fields.reply_markup | fromjson | .inline_keyboard[0][0].callback_data) == "sm:e2eRadarP01")
		and ((.fields.reply_markup | fromjson | .inline_keyboard[0][1].callback_data) | startswith("yt:")))] | length == 1' >/dev/null
}
until_true 120 'the top-comments button was not put under the radar message' buttoned
[ "$(read_rows 'SELECT count(*) FROM yt_radar_deliveries WHERE comments_button_at IS NOT NULL')" = 1 ] ||
	fail 'the copy whose message got the button is not marked'
ok "one direct message reaches the subscriber, opening with the heading, quoting the summary in Russian and with no thread, the covered twin reaches nobody, and both buttons go under it once its reading is stored"

# The subscriber turns the topics off from the keyboard: answered once, with
# the button flipped on the keyboard sent, and the choice on its own column
# alone. A third video passed afterwards then makes no copy for them — read
# by the radar pass under the bot's grant, as the Job reads it.
telegram_control reset
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 10, date: $at,
	chat: {id: 100000001, type: "private", first_name: "fake"},
	from: {id: 100000001, is_bot: false, first_name: "fake"},
	text: "🔥 Темы: вкл"}}')"
topics_off() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001"
		and (.fields.text | startswith("Сообщения о горячих темах выключены"))
		and ((.fields.reply_markup | fromjson | .keyboard[1][0].text) == "🔕 Темы: выкл"))] | length == 1' >/dev/null
}
until_true 60 'turning the topics off was not answered with the flipped keyboard' topics_off
[ "$(read_rows 'SELECT count(*) FROM bot_subscribers WHERE hot_topics_off_at IS NOT NULL AND stopped_at IS NULL')" = 1 ] ||
	fail 'turning the topics off wrote other than its own column'
psql_in "$namespace" "
	INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
	VALUES ('e2eRadarP02', jsonb_build_object('snippet', jsonb_build_object('channelId', 'UCfakeSeedRadar000000000',
	         'title', 'Baking baguettes in a wood-fired oven', 'description', '',
	         'publishedAt', to_char((now() - interval '1 day') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"')),
	         'contentDetails', jsonb_build_object('duration', 'PT12M30S')), now(), now(), 'count');
	INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
	VALUES ('e2eRadarP02', date_trunc('second', now() - interval '2 hours'), 1000);
	INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, raised_at)
	SELECT 'views_spike', video_id, observed_at, 1, 5.0, observed_at
	FROM yt_raw_video_stats WHERE video_id = 'e2eRadarP02';
	INSERT INTO yt_radar_candidates (video_id, alert_id)
	SELECT 'e2eRadarP02', min(id) FROM yt_alerts WHERE video_id = 'e2eRadarP02'" >/dev/null
probe "$namespace" e2e-radar '{"itgraph/database": "true"}' \
	'["itgraph", "yt", "radar"]' '{"activeDeadlineSeconds": 300}' \
	'{"envFrom": [{"configMapRef": {"name": "itgraph-config"}}, {"secretRef": {"name": "itgraph-database"}}]}' ||
	fail 'the second radar pass failed'
[ "$(read_rows "SELECT verdict::text FROM yt_radar_candidates WHERE video_id = 'e2eRadarP02'")" = passed ] ||
	fail 'the video passed after the opt-out did not pass'
[ "$(read_rows 'SELECT count(*) FROM yt_radar_deliveries')" = 1 ] ||
	fail 'a copy was made for a subscriber who turned the topics off'
[ "$(telegram_calls | jq -s '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001")] | length')" = 1 ] ||
	fail 'the subscriber was sent more than the answer to the toggle'
ok "the subscriber turns the topics off from the keyboard and is answered with the flipped button, and a video passed afterwards makes no copy for them"

# --- public bot search, onboarding, early access, and similar search ----------------

say 'an unlisted chat onboards, searches in Russian with the query translated by the model and in English with the real model, switches a filter, asks for early access, subscriber gets similar items, and operator opens access'
# Two more posts of quantum computing beside the block's four, and after them one of a
# made-up word no channel uses. Measured with this model, by meaning alone that post is
# the eighth for the query below, on the second page; "quantum" and "computing" are held
# by more than one post of the few the search may list — past the line of one in five
# hundred, which is one row here — and are not searched, "zorblek" by this post alone,
# and the ranking by the word puts it first.
# Six posts of quantum computing in Russian, in the channel the embedding job labels
# Russian: asked in Russian as written, they fill the first page and the English posts
# of the topic stay below it. The model's stand-in answers the Russian query with its
# English one, and by it the English posts come into the page and fill the English
# filter's list.
psql_in "$namespace" "
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT 9900000001, number, jsonb_build_object('_', 'Message', 'id', number, 'message', body,
	   'date', to_char((now() - interval '2 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))
	FROM (VALUES (3, 'Quantum algorithms and qubits overview'),
	             (4, 'Superconducting quantum processors guide'),
	             (5, 'Quantum error correction fundamentals'),
	             (6, 'Distributed systems consensus basics'),
	             (7, 'Quantum computing explained step by step'),
	             (8, 'Quantum computing explained simply'),
	             (9, 'Zorblek maintenance checklist')) v(number, body);
	INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
	SELECT 9900000002, number, jsonb_build_object('_', 'Message', 'id', number, 'message', body,
	   'date', to_char((now() - interval '2 hours') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'))
	FROM (VALUES (3, 'Квантовые вычисления: основные принципы'),
	             (4, 'Как работают квантовые компьютеры'),
	             (5, 'Квантовые алгоритмы простыми словами'),
	             (6, 'Введение в квантовые вычисления'),
	             (7, 'Квантовые вычисления и криптография'),
	             (8, 'Будущее квантовых компьютеров')) v(number, body)" >/dev/null
probe "$namespace" e2e-embed-search '{"itgraph/database": "true"}' \
	'["itgraph", "embed"]' '{"activeDeadlineSeconds": 280}' \
	'{"envFrom": [{"configMapRef": {"name": "itgraph-config"}}, {"secretRef": {"name": "itgraph-database"}}]}' ||
	fail 'the search embedding job failed'

telegram_control reset
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 21, date: $at,
	chat: {id: 100000002, type: "private", first_name: "Applicant"},
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	text: "/start", entities: [{type: "bot_command", offset: 0, length: 6}]}}')"
unlisted_started() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000002"
		and (.fields.text | contains("10 поисковых запросов")))] | length == 1' >/dev/null
}
until_true 90 'the unlisted chat was not onboarded' unlisted_started

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 22, date: $at,
	chat: {id: 100000002, type: "private", first_name: "Applicant"},
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	text: "🔍 Поиск"}}')"
search_prompted() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000002"
		and (.fields.text | contains("Осталось запросов: 10 из 10")))] | length == 1' >/dev/null
}
until_true 60 'search mode prompt did not arrive' search_prompted

# Asked in Russian: the model is asked once, for the query into English; the page
# holds the Russian posts beside the English ones, which the query as written keeps
# below its first page.
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 23, date: $at,
	chat: {id: 100000002, type: "private", first_name: "Applicant"},
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	text: "Квантовые вычисления"}}')"
translated_edited() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002"
		and ((.fields.text | [scan("fake_e2e_radar1/[0-9]+")] | unique | length) >= 1)
		and ((.fields.text | [scan("fake_e2e_radar2/[0-9]+")] | unique | length) >= 2))] | length >= 1' >/dev/null
}
until_true 180 'the Russian query was not answered with English posts in its page' translated_edited
[ "$(model_calls | jq -s '[.[] | select(.path == "/chat/completions"
	and (.body.messages[0].content | contains("from Russian into English"))
	and .body.messages[1].content == "Квантовые вычисления" and .body.model != null)] | length')" = 1 ] ||
	fail 'the model was not asked once for the Russian query, into English'
translated_msg_id="$(telegram_calls | jq -s '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002")][0].fields.message_id | tonumber')"
[ "$(read_rows 'SELECT used FROM bot_search_trials')" = 1 ] || fail 'the translated search was not spent'
ok 'a Russian query is translated by the model and its page holds the English posts on the topic'

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" --argjson mid "$translated_msg_id" '{callback_query: {
	id: "e2e-filter-en", chat_instance: "1", data: "q:l:en",
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	message: {message_id: $mid, date: $at, chat: {id: 100000002, type: "private"}, text: "results"}}}')"
english_listed() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002"
		and ((.fields.reply_markup | fromjson | [.inline_keyboard[][] | .text] | index("✅ Английский")) != null)
		and ((.fields.text | [scan("fake_e2e_radar1/[0-9]+")] | unique | length) >= 3)
		and ((.fields.text | [scan("fake_e2e_radar2/")] | length) == 0))] | length >= 1' >/dev/null
}
until_true 60 'the English filter did not list the English posts alone' english_listed
ok 'under the English filter the list is the English posts alone, ranked by the translation'

# The stand-in's answer is English whatever it is asked: for the English query below
# it is refused, as written in the query's own language, and that search is as one
# without a translation.
telegram_control reset
telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 25, date: $at,
	chat: {id: 100000002, type: "private", first_name: "Applicant"},
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	text: "🔍 Поиск"}}')"
search_prompted() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000002"
		and (.fields.text | contains("Осталось запросов: 9 из 10")))] | length == 1' >/dev/null
}
until_true 60 'search mode prompt did not arrive the second time' search_prompted

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{message: {message_id: 26, date: $at,
	chat: {id: 100000002, type: "private", first_name: "Applicant"},
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	text: "Quantum computing zorblek"}}')"
# The page holds the post found by the word alone, and the radar's post found by meaning.
search_edited() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002"
		and (.fields.text | contains("fake_e2e_radar1/9") and contains("fake_e2e_radar1/2")))] | length >= 1' >/dev/null
}
until_true 180 'the search placeholder was not edited with the expected hit' search_edited
results_msg_id="$(telegram_calls | jq -s '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002"
		and (.fields.text | contains("fake_e2e_radar1/9") and contains("fake_e2e_radar1/2")))][0].fields.message_id | tonumber')"
[ "$(read_rows 'SELECT used FROM bot_search_trials')" = 2 ] || fail 'trial spend was not recorded as 2'

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" --argjson mid "$results_msg_id" '{callback_query: {
	id: "e2e-filter-1", chat_instance: "1", data: "q:s:tg",
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	message: {message_id: $mid, date: $at, chat: {id: 100000002, type: "private"}, text: "results"}}}')"
filter_edited() {
	telegram_calls | jq -s -e '[.[] | select(.method == "editMessageText" and .fields.chat_id == "100000002"
		and (.fields.reply_markup | fromjson | .inline_keyboard[0][1].text == "✅ Telegram"))] | length >= 1' >/dev/null
}
until_true 60 'the filter press did not edit the results message' filter_edited

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{callback_query: {
	id: "e2e-ea-ask", chat_instance: "1", data: "ea:ask",
	from: {id: 100000002, is_bot: false, first_name: "Applicant", username: "fake_applicant"},
	message: {message_id: 24, date: $at, chat: {id: 100000002, type: "private"}, text: "about"}}}')"
ea_arrived() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000093"
		and (.fields.text | contains("100000002"))
		and (.fields.text | contains("tg://user?id=100000002")))] | length == 1' >/dev/null
}
until_true 60 'the early-access application did not reach the admin DM' ea_arrived

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{callback_query: {
	id: "e2e-similar", chat_instance: "1", data: "sm:e2eRadarP01",
	from: {id: 100000001, is_bot: false, first_name: "fake"},
	message: {message_id: 1, date: $at, chat: {id: 100000001, type: "private"}, text: "radar"}}}')"
similar_replied() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000001"
		and (.fields.text | contains("Похожее"))
		and ((.fields.text | [scan("Открыть (?:пост|видео)")] | length) == 5))] | length >= 1' >/dev/null
}
until_true 180 'the similar-search press was not answered' similar_replied

telegram_control enqueue "$(jq -n --argjson at "$(date +%s)" '{callback_query: {
	id: "e2e-ea-open", chat_instance: "1", data: "ea:100000002",
	from: {id: 100000093, is_bot: false, first_name: "Admin"},
	message: {message_id: 30, date: $at, chat: {id: 100000093, type: "private"}, text: "app"}}}')"
access_opened() {
	telegram_calls | jq -s -e '[.[] | select(.method == "sendMessage" and .fields.chat_id == "100000002"
		and (.fields.text | contains("Доступ открыт")))] | length == 1' >/dev/null
}
until_true 60 'the applicant did not receive the access-opened message' access_opened
ok 'onboarding, real-model search in English, filter edit, trial spend, early-access request, similar search, and access opening all succeeded'

psql_in "$namespace" "
	DELETE FROM tg_raw_messages WHERE channel_id IN (9900000001, 9900000002);
	DELETE FROM tg_channels WHERE tg_id IN (9900000001, 9900000002);
	DELETE FROM yt_raw_videos WHERE video_id LIKE 'e2eRadar%';
	DELETE FROM bot_subscribers;
	DELETE FROM bot_known_chats;
	DELETE FROM bot_search_trials" >/dev/null
kubectl -n "$namespace" set env deployment/itgraph-bot YOUTUBE_RADAR_QUIET_FROM_HOUR- YOUTUBE_RADAR_QUIET_TO_HOUR- >/dev/null
kubectl -n "$namespace" rollout status deployment/itgraph-bot --timeout=180s >/dev/null

# --- taking over what the previous path made ---------------------------------------

say 'a namespace as the previous path left it'
# Its schedules are made days that never come as it is rendered: the takeover retires
# those CronJobs by name, and a tick of one of theirs inside the block would run the
# previous image — what the role is there to prevent, not what the block is to meet.
sed -e "s|NAMESPACE|$takeover|g" -e "s|POSTGRES_IMAGE|$postgres_image|g" -e "s|IMAGE|$image|g" -e "s|CLASS|$class|g" \
	-e 's|^\( *schedule: \).*|\1"0 0 31 2 *"|' \
	"$here/e2e_previous.yaml" |
	kubectl apply --server-side --field-manager=itgraph -f - >/dev/null
[ "$(kubectl -n "$takeover" get cronjob -o json |
	jq '[.items[] | select(.spec.schedule != "0 0 31 2 *")] | length')" = 0 ] ||
	fail 'a schedule of the previous path can fire inside the block'
ok 'the previous path'"'"'s schedules are days that never come, so none fires inside the block'
kubectl -n "$takeover" rollout status statefulset/itgraph-postgres --timeout=300s >/dev/null
kubectl -n "$takeover" rollout status deployment/itgraph-console --timeout=180s >/dev/null
# Its probe, as the previous path wrote it, reads the socket, which answers before
# the image's first initialization is over.
tries=0
until kubectl -n "$takeover" exec statefulset/itgraph-postgres -c postgres -- pg_isready -q -h 127.0.0.1 2>/dev/null; do
	tries=$((tries + 1))
	[ "$tries" -lt 60 ] || fail 'the previous database never listened'
	sleep 2
done
root_owner="$(kubectl -n "$takeover" exec statefulset/itgraph-postgres -c postgres -- sh -c 'stat -c %u /var/lib/postgresql/data/pgdata')"
[ "$root_owner" = 999 ] || fail "a root-started image left pgdata to $root_owner"
kubectl -n "$takeover" exec deployment/itgraph-console -c itgraph -- alembic upgrade a89cb273f885 >"$work/old-schema.log" 2>&1 || {
	cat "$work/old-schema.log" >&2
	fail 'the old schema could not be made'
}
kubectl -n "$takeover" exec -i statefulset/itgraph-postgres -c postgres -- \
	psql -X -q -U itgraph -d itgraph -v ON_ERROR_STOP=1 -f - <"$here/e2e_seed.sql"
psql_in "$takeover" 'CREATE ROLE itgraph_bot NOLOGIN' >/dev/null 2>&1 || true
kubectl -n "$takeover" exec deployment/itgraph-console -c itgraph -- sh -c \
	'printf "a session-shaped file" > /session/itgraph.session; chmod 600 /session/itgraph.session; mkdir -p /backups/weekly; printf "an old dump" > /backups/weekly/full-20260101T000000Z.dump'
checksum_of() { # <namespace>: the session's checksum, read by a pod of its own
	kubectl -n "$1" delete pod e2e-sum --ignore-not-found >/dev/null
	jq -n --arg ns "$1" --arg image "$image" '
		{apiVersion: "v1", kind: "Pod", metadata: {name: "e2e-sum", namespace: $ns},
		 spec: {restartPolicy: "Never", activeDeadlineSeconds: 120, automountServiceAccountToken: false,
		   securityContext: {runAsNonRoot: true, runAsUser: 3000, runAsGroup: 3000, seccompProfile: {type: "RuntimeDefault"}},
		   containers: [{name: "sum", image: $image, command: ["sha256sum", "/session/itgraph.session"],
		     securityContext: {readOnlyRootFilesystem: true, allowPrivilegeEscalation: false, capabilities: {drop: ["ALL"]}},
		     volumeMounts: [{name: "session", mountPath: "/session", readOnly: true}]}],
		   volumes: [{name: "session", persistentVolumeClaim: {claimName: "itgraph-session"}}]}}' |
		kubectl create -f - >/dev/null
	local tries=0
	until [ "$(kubectl -n "$1" get pod e2e-sum -o jsonpath='{.status.phase}')" = Succeeded ]; do
		tries=$((tries + 1))
		[ "$tries" -lt 60 ] || fail 'the checksum pod never ended'
		sleep 2
	done
	kubectl -n "$1" logs pod/e2e-sum | awk '{print $1}'
	kubectl -n "$1" delete pod e2e-sum --wait=false >/dev/null
}
session_before="$(checksum_of "$takeover")"
volumes_before="$(kubectl -n "$takeover" get pvc -o jsonpath='{range .items[*]}{.metadata.name}={.spec.volumeName}{"\n"}{end}' | sort)"
# Counted at the old schema, before Telegram's tables took `tg_`; the takeover migrates it.
rows_before="$(psql_in "$takeover" 'SELECT count(*) FROM raw_messages')"
allow_stub "$takeover"

say 'a Job still running when its hour is up stops the run, naming it'
sleeping_job "$takeover" e2e-still-running 7200 7200
legacy_pods() { # the previous path's long-running pods, by uid
	kubectl -n "$takeover" get pods -l 'app in (itgraph-bot,itgraph-console,itgraph-postgres,itgraph-watch)' \
		-o jsonpath='{range .items[*]}{.metadata.name}={.metadata.uid}{"\n"}{end}' | sort
}
pods_before="$(legacy_pods)"
schedules_before="$(suspensions "$takeover")"
# The hour a run may wait, for this run alone: twenty seconds, three asks.
role main -e itgraph_namespace="$takeover" -e itgraph_postgres_access_ip=10.43.0.251 -e __itgraph_jobs_wait=20 >"$work/unwaited.log" 2>&1 &&
	fail 'a run went on past a Job still running when its hour was up'
grep -q 'e2e-still-running' "$work/unwaited.log" || fail 'the run did not name the Job still running'
grep -q 'still running an hour after this run took its lock' "$work/unwaited.log" || fail 'the run did not say why it stopped waiting'
grep -q 'delete job e2e-still-running' "$work/unwaited.log" || fail 'the run did not say how to stop the Job'
[ "$(legacy_pods)" = "$pods_before" ] || fail 'a run stopped for a Job still running replaced a workload'
[ "$(suspensions "$takeover")" = "$schedules_before" ] || fail 'a run stopped for a Job still running left a schedule suspended'
[ -z "$(kubectl -n "$takeover" get lease itgraph-deploy -o name --ignore-not-found)" ] || fail 'the lock was left held'
ok 'a Job still running an hour after the lock stops the run, which names it and stops nothing'
kubectl -n "$takeover" delete job e2e-still-running >/dev/null

say 'the role takes it over, outwaiting a Job that is running'
sleeping_job "$takeover" e2e-slow 300 90
role main -e itgraph_namespace="$takeover" -e itgraph_postgres_access_ip=10.43.0.251 >"$work/takeover.log" 2>&1 || {
	tail -60 "$work/takeover.log" >&2
	kubectl -n "$takeover" get pods >&2 || true
	fail 'the role could not take over'
}
ok 'the role takes over a namespace the previous path made'

# The Job was running when the run came to it, so the run asked again; and the
# database was replaced once the Job had ended by itself.
grep -qE 'RETRYING: .*itgraph : Wait for the running jobs' "$work/takeover.log" || fail 'the run did not wait for the running Job'
[ "$(kubectl -n "$takeover" get job e2e-slow -o 'jsonpath={.status.conditions[?(@.type=="Complete")].status}')" = True ] ||
	fail 'the running Job was not left to end by itself'
ended="$(kubectl -n "$takeover" get job e2e-slow -o 'jsonpath={.status.completionTime}')"
replaced="$(kubectl -n "$takeover" get pod -l app=itgraph-postgres -o 'jsonpath={.items[0].metadata.creationTimestamp}')"
jq -en --arg ended "$ended" --arg replaced "$replaced" '($ended | fromdate) <= ($replaced | fromdate)' >/dev/null ||
	fail "the database was replaced at $replaced, before the Job ended at $ended"
ok 'a running Job is outwaited before the database is replaced'
kubectl -n "$takeover" delete job e2e-slow >/dev/null

[ "$(kubectl -n "$takeover" exec statefulset/itgraph-postgres -c postgres -- id -u)" = 999 ] || fail 'the database is not uid 999'
ok 'Postgres runs as uid 999 on files a root-started image wrote'
[ "$(psql_in "$takeover" 'SELECT count(*) FROM tg_raw_messages')" = "$rows_before" ] || fail 'rows were lost in the takeover'
ok 'every row is still there'
[ "$(checksum_of "$takeover")" = "$session_before" ] || fail 'the session changed'
ok "the session's checksum is unchanged"
[ "$(kubectl -n "$takeover" get pvc -o jsonpath='{range .items[*]}{.metadata.name}={.spec.volumeName}{"\n"}{end}' | sort)" = "$volumes_before" ] ||
	fail 'a claim moved'
ok 'every claim is bound as it was'
# The last three are the schedules as the release before the Telegram commands
# took the `tg` group named them: retired by name, or each would run the previous
# image beside its `itgraph-tg-*`.
for gone in deployment/itgraph-console cronjob/itgraph-alerts cronjob/itgraph-score secret/itgraph-env networkpolicy/deny-all-ingress cronjob/itgraph-baselines cronjob/itgraph-weekly cronjob/itgraph-offer; do
	[ -z "$(kubectl -n "$takeover" get "$gone" -o name --ignore-not-found)" ] || fail "$gone is still there"
done
ok 'the old objects are gone, each by name'
for now in itgraph-tg-baselines itgraph-tg-weekly itgraph-tg-offer; do
	kubectl -n "$takeover" get cronjob "$now" >/dev/null 2>&1 || fail "no $now where the old schedule was retired"
done
ok 'the schedules the old names held are applied under itgraph-tg-*'
grep -q 'dump at /backups/premigration/premigration-' "$work/takeover.log" || fail 'the migration did not report its dump in its own tier'
ok 'the migration took a dump first, in its own tier, and said where'
[ "$(kubectl -n "$takeover" get namespace "$takeover" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}')" = restricted ] ||
	fail 'the taken-over namespace does not enforce restricted'
ok 'the taken-over namespace enforces restricted'
[ "$(psql_in "$takeover" 'SELECT rolcanlogin FROM pg_roles WHERE rolname = '"'"'itgraph_metrics'"'"'')" = t ] || fail 'the exporter has no login'
kubectl -n "$takeover" rollout status deployment/itgraph-metrics --timeout=60s >/dev/null || fail 'the exporter is not up'
ok 'the exporter is up, through its own role'

# Nothing fired on a schedule during the run, in either namespace: every schedule
# is a day that never comes (inputs/e2e.yml), and none has ever been scheduled —
# which is what makes the suite the same at any hour it starts.
for ns in "$namespace" "$takeover"; do
	[ "$(kubectl -n "$ns" get cronjob -o json |
		jq '[.items[] | select(.spec.schedule != "0 0 31 2 *"
			or .status.lastScheduleTime != null or ((.status.active // []) | length) > 0)] | length')" = 0 ] ||
		fail "a schedule that can fire, or one that fired, in $ns"
done
ok 'no schedule fired during the run: each is a day that never comes'

printf 'e2e: %s checks passed\n' "$pass"
