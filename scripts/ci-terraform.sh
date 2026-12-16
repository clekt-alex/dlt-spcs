#!/usr/bin/env bash
# Runs terraform in a GitHub job, logged in to Snowflake with the job's OIDC token.
# Usage: ci-terraform.sh <terraform arguments>
# For an apply, start it with exec: GitHub signals only a step's first process.
# TERRAFORM_TIMEOUT (default 50m) must be shorter than the step's own limit.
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

umask 077
get_token

# The token lives for minutes and an apply can outlast it. The provider reads the
# file again for each new connection, so keep it fresh.
while sleep 120 > /dev/null 2>&1 && kill -0 $$; do
  get_token || echo "::warning::could not renew the GitHub OIDC token"
done &
refresher=$!
trap 'kill "$refresher" || true; rm -f "$SNOWFLAKE_TOKEN_FILE_PATH"' EXIT

# Pass signals on and keep waiting, so Terraform can finish and write its state.
terraform=
received=
forward() {
  received=$1
  [ -z "$terraform" ] || kill -s "$1" "$terraform" || true
}
trap 'forward INT' INT
trap 'forward TERM' TERM

# --foreground: without it, timeout signals Terraform twice, which makes it stop at once.
timeout --foreground --signal=INT --kill-after=5m "${TERRAFORM_TIMEOUT:-50m}" terraform "$@" &
terraform=$!
[ -z "$received" ] || forward "$received"

# A signal also ends "wait", so wait again until no signal interrupted it.
while true; do
  received=
  code=0
  wait "$terraform" || code=$?
  [ -n "$received" ] || break
done

if [ "$code" = 124 ]; then
  echo "::error::Terraform was stopped at its time limit."
fi
exit "$code"
