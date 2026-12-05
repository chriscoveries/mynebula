#!/usr/bin/env bash
# Stage the exact upstream Coder Incus example for an isolated lab.
# No install, Coder login, template push, provisioning or host mutation.
set -euo pipefail
if [[ $# != 1 || -z "${1:-}" ]]; then
  echo "usage: bash scripts/stage-coder-incus.sh NEW_DIRECTORY" >&2
  exit 2
fi
dest=$1
if [[ -e "$dest" || -L "$dest" ]]; then
  echo "refusing an existing destination: $dest" >&2
  exit 2
fi
revision=88d9ce57e1c2e5255bcd4767faeb7bed27852437
base=https://raw.githubusercontent.com/coder/coder/$revision/examples/templates/incus
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
fetch() {
  local name=$1 expected=$2 actual
  curl --fail --silent --show-error --location --proto '=https' \
    --proto-redir '=https' --output "$tmp/$name" "$base/$name"
  actual=$(git hash-object --no-filters "$tmp/$name")
  if [[ "$actual" != "$expected" ]]; then
    echo "upstream blob mismatch: $name" >&2
    exit 3
  fi
}
fetch main.tf 65e8d3074ff6ced8cda0cc32675d92f1bbe1f385
fetch README.md 603ba764565ddb4f2803dda56db0b4bacb5187c3
# Only create the destination after both pinned inputs verify.
mkdir -- "$dest"
cp -- "$tmp/main.tf" "$tmp/README.md" "$dest/"
printf 'Coder Incus example %s staged in %s (disposable lab only).\n' "$revision" "$dest"
