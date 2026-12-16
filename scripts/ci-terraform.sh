#!/usr/bin/env bash
# Runs terraform in a GitHub job, logged in to Snowflake with the job's OIDC token.
# Usage: ci-terraform.sh <terraform arguments>
# For an apply, start it with exec: GitHub signals only a step's first process.
# TERRAFORM_TIMEOUT (default 50m) and TERRAFORM_GRACE (default 5m), added together,
# must be shorter than the step's own limit.
set -euo pipefail

export SNOWFLAKE_AUTHENTICATOR=WORKLOAD_IDENTITY
export SNOWFLAKE_WORKLOAD_IDENTITY_PROVIDER=OIDC
export SNOWFLAKE_TOKEN_FILE_PATH="$RUNNER_TEMP/snowflake-token"

# Joined with && because "get_token ||" below switches off set -e inside it.
get_token() {
  curl --silent --show-error --fail --retry 3 --max-time 30 \
    --header "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
    "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=snowflakecomputing.com" |
    jq --exit-status --raw-output .value > "$SNOWFLAKE_TOKEN_FILE_PATH.new" &&
    mv "$SNOWFLAKE_TOKEN_FILE_PATH.new" "$SNOWFLAKE_TOKEN_FILE_PATH"
}

limit=${TERRAFORM_TIMEOUT:-50m}
grace=${TERRAFORM_GRACE:-5m}
for value in "$limit" "$grace"; do
  if ! [[ $value =~ ^[0-9]+[smh]?$ ]]; then
    echo "::error::$value is not a time limit such as 50m."
    exit 1
  fi
done

helpers=()
cleanup() {
  # Each helper leads a process group, so this ends its sleep or curl too.
  for helper in "${helpers[@]}"; do
    kill -- "-$helper" 2> /dev/null || true
    wait "$helper" 2> /dev/null || true
  done
  rm -f "$SNOWFLAKE_TOKEN_FILE_PATH" "$SNOWFLAKE_TOKEN_FILE_PATH.new"
}
trap cleanup EXIT

umask 077
get_token

# Only this shell signals Terraform, and only until it has seen Terraform end, so a
# reused process ID is never hit. The timer just wakes this shell.
terraform=
woken=
stopping=
timed_out=
send() { [ -n "$terraform" ] && kill -s "$1" "$terraform" 2> /dev/null; }
forward() {
  woken=1
  stopping=1
  send "$1" || true
}
at_limit() {
  woken=1
  # A second signal would make Terraform exit at once instead of stopping cleanly.
  if [ -z "$stopping" ] && send INT; then
    stopping=1
    timed_out=1
  fi
}
after_grace() {
  woken=1
  if send KILL; then
    timed_out=1
  fi
}
trap at_limit USR1
trap after_grace USR2

# With job control, a background command gets its own process group and doesn't
# start with SIGINT ignored.
set -m

# The token lives for minutes and an apply can outlast it. The provider reads the
# file again for each new connection, so keep it fresh.
while sleep 120 > /dev/null 2>&1; do
  get_token || echo "::warning::could not renew the GitHub OIDC token"
done < /dev/null &
helpers+=("$!")

{
  sleep "$limit"
  kill -s USR1 $$
  sleep "$grace"
  kill -s USR2 $$
} < /dev/null > /dev/null 2>&1 &
helpers+=("$!")

early=
trap 'early=INT' INT
trap 'early=TERM' TERM
terraform "$@" < /dev/null &
terraform=$!
set +m
trap 'forward INT' INT
trap 'forward TERM' TERM
[ -z "$early" ] || forward "$early"

# A trapped signal also ends "wait", so wait again until none interrupted it.
while true; do
  woken=
  code=0
  wait "$terraform" || code=$?
  [ -n "$woken" ] || break
done
terraform=

if [ -n "$timed_out" ]; then
  echo "::error::Terraform was stopped at its time limit."
  exit 124
fi
exit "$code"
