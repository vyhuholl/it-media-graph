#!/usr/bin/env bash
# Run an `itgraph` command in the collection namespace, from this machine.
#
# The working database lives on the collection host; this machine holds nothing
# of it. Review is routine work at volume and happens here, in a local editor —
# so the command runs there, in a Job of its own, and its standard input and
# output come back here. `kubectl exec` keeps the two output streams apart and
# returns the command's exit status:
#
#   scripts/on-host.sh yt review-export > ~/itgraph-review/batch.review.tsv
#   scripts/on-host.sh yt review-apply - < ~/itgraph-review/batch.review.tsv
#   scripts/on-host.sh yt add --from-file - --failures - < seeds.txt > failed.txt
#
# A command that needs the Telegram session — `resolve`, `backfill`, `metadata` —
# asks for it, and cannot run while the loop holds it: stop the loop, run the
# command, start the loop. The lease inside the namespace refuses the second
# holder, which is the safety net if this is forgotten. A pod with the session
# holds the Telegram credentials too, and can reach only the proxy:
#
#   scripts/on-host.sh --loop stop
#   scripts/on-host.sh --session tg resolve
#   scripts/on-host.sh --loop start
#
# `--backups` mounts the dumps instead, for reading one by hand.
#
# `--subtitles` reaches the subtitles' proxy and the database, and holds no
# Telegram credential: for a first run of the subtitles pass by hand, a resume
# after a halt, a video skipped, or the reader of channel links by hand:
#
#   scripts/on-host.sh --subtitles yt subtitles --limit 3
#   scripts/on-host.sh --subtitles yt subtitles --resume
#   scripts/on-host.sh --subtitles yt channel-links --limit 3
#
# `--summaries` reaches the summaries' provider and the database, and holds that
# provider's key and no Telegram credential: for the pilot's run by hand, a
# resume after a halt, or a video asked for again:
#
#   scripts/on-host.sh --summaries yt summarize --limit 3
#   scripts/on-host.sh --summaries yt summarize --resume
#
# Each command gets a Job of its own, made from what the deploy left in the
# namespace, so it runs the deployed image and two commands cannot collide. The
# Job is deleted when the command ends. A machine that goes away leaves it to
# sleep out its time and go by itself. That time is four hours, and it bounds
# the command too: one still running then is cut off.
#
# A long command is left to its Job instead, and this terminal is free: `embed`,
# which cannot run in the console's Job — a first backfill, or a model change,
# is hours against the console's time, and only the nightly increment is
# minutes, nor does the console cap its CPU; a resume of the subtitles pass,
# which is a whole pass by nature; and any command started with `--detach`, for
# a pass a schedule runs that has to be started by hand. There the command is
# the Job's own — `embed` from its CronJob's template, which carries the cores,
# the memory and the deadline the role sized for it; any other from the
# console's manifest, bounded as the console's four hours are — so nothing is
# exec'd into it, its two streams arrive as one, and it reads no standard input.
# The script returns once the Job has held for twenty seconds without failing,
# or at once if the Job has already ended, with what it said and its exit
# status. The Job is left in place — an interrupted pass is resumed by the next
# run, and the Job's own deadline ends a stuck one — and keeps its logs: a day
# for a console's, until they are no longer wanted and it is removed by hand
# for `embed`'s.
#
# Not an SSH tunnel to Postgres: code here could run ahead of the host's schema,
# and DATABASE_URL would switch between the working database and a local one —
# the keystroke-identical hazard db/guard.py exists for.
#
# The host is ITGRAPH_SSH, you@host, your own account, which has sudo. The host's
# login shell is assumed to be bash, which is what `printf %q` quotes for.
set -euo pipefail

NAMESPACE=${ITGRAPH_NAMESPACE:-itgraph}

usage() {
	echo "usage: $0 [--session | --subtitles | --summaries | --backups] [--detach] <itgraph arguments>   e.g. $0 yt channels" >&2
	echo "       $0 embed" >&2
	echo "       $0 --loop stop|start" >&2
}

# One argument as a JSON string. The host is not assumed to hold jq, and an
# argument may hold a quote, a backslash or a newline.
json_string() {
	local text=${1//\\/\\\\} out="" char code i
	text=${text//\"/\\\"}
	for ((i = 0; i < ${#text}; i++)); do
		char=${text:i:1}
		code=$(printf '%d' "'$char")
		if [ "$code" -lt 32 ]; then
			printf -v char '\\u%04x' "$code"
		fi
		out+=$char
	done
	printf '"%s"' "$out"
}

if [ "$#" -eq 0 ]; then
	usage
	exit 64
fi

if [ -z "${ITGRAPH_SSH:-}" ]; then
	echo "ITGRAPH_SSH is not set: set it to your own account on the" \
		"collection host, you@host" >&2
	exit 1
fi

KUBECTL="sudo -n k3s kubectl -n $(printf '%q' "$NAMESPACE")"

if [ "$1" = "--loop" ]; then
	# Scale, then wait for what was scaled to be true: a stopped loop is a pod
	# that is gone, a started one a rollout that finished. Without the wait,
	# the session-needing command right after `--loop stop` races the
	# collector's shutdown — and loses its lease.
	#
	# `wait --for=delete` by label fails when nothing matches, which is also
	# what a loop already stopped looks like; so a failed wait is asked once
	# more, plainly: is any collector pod still there?
	case "${2-}" in
	stop)
		exec ssh -T "$ITGRAPH_SSH" \
			"$KUBECTL scale deploy/itgraph-watch --replicas=0 \
			&& { $KUBECTL wait --for=delete pod \
			-l app=itgraph-watch --timeout=180s \
			|| [ -z \"\$($KUBECTL get pods \
			-l app=itgraph-watch -o name)\" ]; }"
		;;
	start)
		exec ssh -T "$ITGRAPH_SSH" \
			"$KUBECTL scale deploy/itgraph-watch --replicas=1 \
			&& $KUBECTL rollout status \
			deploy/itgraph-watch --timeout=180s"
		;;
	*)
		usage
		exit 64
		;;
	esac
fi

# Which commands are left to their Job: `embed`; a resume of the subtitles pass,
# a whole pass by nature, while the pass's other forms — a few videos, a skip, a
# track printed — are read here; and whatever is started with `--detach`.
DETACH=false
if [ "$1" = embed ]; then
	DETACH=true
else
	VARIANT=plain
	while :; do
		case "${1-}" in
		--session) VARIANT=session; shift ;;
		--subtitles) VARIANT=subtitles; shift ;;
		--summaries) VARIANT=summaries; shift ;;
		--backups) VARIANT=backups; shift ;;
		--detach) DETACH=true; shift ;;
		*) break ;;
		esac
	done
	if [ "$#" -eq 0 ]; then
		usage
		exit 64
	fi
	if [ "$1" = yt ] && [ "${2-}" = subtitles ]; then
		for arg in "$@"; do
			if [ "$arg" = --resume ]; then
				DETACH=true
			fi
		done
	fi
fi

if [ "$DETACH" = true ]; then
	for arg in "$@"; do
		if [ "$arg" = - ]; then
			echo "a command left to its Job reads no standard input," \
				"so \`-\` cannot be its argument" >&2
			exit 64
		fi
	done
fi

# The host's side of a command left to its Job, once the Job is made: the pod
# is waited for in short looks, since one whose command ends at once is never
# seen Ready, and the Job's own end is read in each; then twenty seconds in its
# company, so a run that fails on its first breath is seen here; then what it
# said if the Job has ended, or what it has said so far with its name and how
# to follow it. The `$` are the host's; `$KUBECTL` is put in here. No `case`: a
# heredoc inside `$( )` does not carry one under bash 3.2, which is what a Mac has.
HANDOFF=$(cat <<EOF
echo "starting: \$job" >&2
# How the Job stands, as kubectl prints it: \`1/\` failed, \`/1\` ended, \`/\` running.
state() { $KUBECTL get "\$job" -o jsonpath='{.status.failed}/{.status.succeeded}' </dev/null; }
failed() {
	$KUBECTL logs "\$job" -c itgraph --tail=20 </dev/null >&2 || :
	echo "it failed: \$job" >&2
	exit 1
}
tries=0
until $KUBECTL wait --for=condition=Ready pod \\
	-l "batch.kubernetes.io/job-name=\${job#*/}" --timeout=15s </dev/null >/dev/null 2>&1; do
	tries=\$((tries + 1))
	standing=\$(state)
	if [[ \$standing == 1/* ]]; then
		failed
	elif [[ \$standing == /1 ]]; then
		break
	fi
	if [ "\$tries" -ge 320 ]; then
		echo "it did not start: \$job" >&2
		exit 1
	fi
	sleep 2
done
sleep 20
standing=\$(state)
if [[ \$standing == 1/* ]]; then
	failed
elif [[ \$standing == /1 ]]; then
	$KUBECTL logs "\$job" -c itgraph </dev/null
	exit 0
fi
$KUBECTL logs "\$job" -c itgraph </dev/null
echo "started: \$job — it runs on its own, and this terminal is free." >&2
echo "  follow: $KUBECTL logs -f \$job -c itgraph" >&2
echo "  status: $KUBECTL get \$job" >&2
echo "  remove: $KUBECTL delete \$job   once its logs are no longer wanted" >&2
EOF
)

if [ "$DETACH" = true ]; then
	if [ "$1" = embed ]; then
		CREATE=$(cat <<EOF
job=\$($KUBECTL create job --from=cronjob/itgraph-embed \\
	itgraph-embed-manual-\$(date +%s) -o name </dev/null) || exit 1
EOF
		)
	else
		# The console's manifest with the command in the sleep's place: bounded as
		# the sleep bounded it, and kept a day for its logs instead of a minute.
		# Everything else in the manifest stays as the deploy left it.
		args=""
		for arg in "$@"; do
			args+="${args:+,}$(json_string "$arg")"
		done
		patch="{\"spec\":{\"activeDeadlineSeconds\":14400,\"ttlSecondsAfterFinished\":86400,\"template\":{\"spec\":{\"containers\":[{\"name\":\"itgraph\",\"command\":[\"itgraph\"],\"args\":[$args]}]}}}}"
		CREATE=$(cat <<EOF
manifest=\$($KUBECTL get configmap itgraph-console -o 'jsonpath={.data.$VARIANT\.json}' </dev/null) || exit 1
job=\$(printf '%s' "\$manifest" | $KUBECTL patch --local --type=strategic -f - -p $(printf '%q' "$patch") -o json | $KUBECTL create -f - -o name) || exit 1
EOF
		)
	fi
	exec ssh -T "$ITGRAPH_SSH" "$(cat <<EOF
$CREATE
$HANDOFF
EOF
)"
fi

# Every argument quoted on its own, so one with spaces or quotes arrives as the
# one argument it was here.
COMMAND=""
for arg in "$@"; do
	COMMAND+=" $(printf '%q' "$arg")"
done

# One connection for all of it. Only `exec` reads standard input, which is the
# operator's; everything before it is told to leave it alone. The exit status of
# `exec` is the last one here, and a trap does not change it. The pod takes a
# moment to exist, and `wait` fails until then.
REMOTE=$(
	cat <<EOF
manifest=\$($KUBECTL get configmap itgraph-console -o 'jsonpath={.data.$VARIANT\.json}' </dev/null) || exit 1
job=\$(printf '%s' "\$manifest" | $KUBECTL create -f - -o name) || exit 1
trap '$KUBECTL delete "\$job" --ignore-not-found --wait=false </dev/null >/dev/null 2>&1 || :' EXIT HUP INT TERM
tries=0
until $KUBECTL wait --for=condition=Ready pod -l "batch.kubernetes.io/job-name=\${job#*/}" --timeout=180s </dev/null >/dev/null 2>&1; do
	tries=\$((tries + 1))
	if [ "\$tries" -ge 30 ]; then
		echo "the command's pod did not start: \$job" >&2
		exit 1
	fi
	sleep 2
done
$KUBECTL exec -i "\$job" -c itgraph -- itgraph$COMMAND
EOF
)

# -T: no terminal, so standard input reaches the command byte for byte. exec: ssh's
# exit status, which is the remote command's, is the script's.
exec ssh -T "$ITGRAPH_SSH" "$REMOTE"
