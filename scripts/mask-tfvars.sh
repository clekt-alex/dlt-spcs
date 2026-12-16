#!/usr/bin/env bash
# Masks the account names and extra hosts from the TFVARS variable in a GitHub job's log.
set -e

for key in organization_name account_name; do
  value=$(sed -nE "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*\"([^\"]+)\".*/\1/p" <<< "$TFVARS")
  if [ -z "$value" ]; then
    echo "::error::the TFVARS secret has no $key"
    exit 1
  fi
  for form in "$value" "${value,,}" "${value^^}"; do
    echo "::add-mask::$form"
    echo "::add-mask::${form//_/-}"
  done
done
# The provider prints each rule's hosts again in an output that isn't marked sensitive.
hosts=$(awk '/^[[:space:]]*extra_egress_hosts[[:space:]]*=/ { on = 1 } on { sub(/#.*/, ""); print } on && /\]/ { exit }' <<< "$TFVARS")
while IFS= read -r host; do
  host="${host//\"/}"
  host="${host#\*.}"
  host="${host%%:*}"
  if [ -n "$host" ]; then
    echo "::add-mask::$host"
  fi
done < <(grep -oE '"[^"]*"' <<< "$hosts")
