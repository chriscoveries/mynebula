#!/usr/bin/env bash
# MyNebula node standard: let CI guests reach GARM's global metadata/callback
# address by forwarding it to the GARM host over the tailnet.
#
# Every address lives in node config, never in this repository:
#   ${MYNEBULA_GARM_FORWARD_ENV:-/etc/mynebula/garm-forward.env}
#
#   GARM_VIP=<address in GARM's metadata/callback URL, as guests see it>
#   GARM_PORT=<port in that URL>
#   GARM_TARGET=<GARM host's tailnet address>
#   GARM_TARGET_PORT=<optional; defaults to GARM_PORT>
#   CI_BRIDGE=<bridge the CI guests are attached to>
#   CI_SUBNET=<CI guests' IPv4 subnet, CIDR>
#   TAILNET_IF=<optional; defaults to tailscale0>
#
# Usage: garm-forward.sh print|apply|remove
#   print   render the nftables ruleset only
#   apply   replace this script's own table atomically (root)
#   remove  delete this script's own table (root)
#
# The rules live in their own table, so nothing else on the node is touched.
# If the node already drops forwarded traffic in another base chain (tenant
# isolation), that chain needs its own accept for DNATed traffic to
# GARM_TARGET:GARM_TARGET_PORT out TAILNET_IF; see docs/garm-forward.md.
set -euo pipefail

ENV_FILE=${MYNEBULA_GARM_FORWARD_ENV:-/etc/mynebula/garm-forward.env}
TABLE=mynebula_garm_forward
KEYS=" GARM_VIP GARM_PORT GARM_TARGET GARM_TARGET_PORT CI_BRIDGE CI_SUBNET TAILNET_IF "

die() { echo "garm-forward: $*" >&2; exit 2; }

octet='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
ipv4_re="^($octet\.){3}$octet$"
cidr_re="^($octet\.){3}$octet/(3[0-2]|[12]?[0-9])$"
iface_re='^[A-Za-z0-9_.-]{1,15}$'

is_port() { [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 )); }

load() {
  [[ -r $ENV_FILE ]] || die "missing config $ENV_FILE"
  local line key value n=0
  while IFS= read -r line || [[ -n $line ]]; do
    n=$((n + 1))
    [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
    [[ $line =~ ^([A-Z_]+)=(.*)$ ]] || die "line $n: expected KEY=VALUE"
    key=${BASH_REMATCH[1]}
    value=${BASH_REMATCH[2]}
    [[ $KEYS == *" $key "* ]] || die "line $n: unknown key $key"
    if [[ $value =~ ^\"(.*)\"$ ]]; then value=${BASH_REMATCH[1]}; fi
    printf -v "$key" '%s' "$value"
  done < "$ENV_FILE"
  : "${GARM_TARGET_PORT:=${GARM_PORT:-}}"
  : "${TAILNET_IF:=tailscale0}"
  [[ ${GARM_VIP:-} =~ $ipv4_re ]] || die "GARM_VIP must be an IPv4 address"
  [[ ${GARM_TARGET:-} =~ $ipv4_re ]] || die "GARM_TARGET must be an IPv4 address"
  is_port "${GARM_PORT:-}" || die "GARM_PORT must be 1-65535"
  is_port "$GARM_TARGET_PORT" || die "GARM_TARGET_PORT must be 1-65535"
  [[ ${CI_BRIDGE:-} =~ $iface_re ]] || die "CI_BRIDGE must be an interface name"
  [[ $TAILNET_IF =~ $iface_re ]] || die "TAILNET_IF must be an interface name"
  [[ ${CI_SUBNET:-} =~ $cidr_re ]] || die "CI_SUBNET must be IPv4 CIDR"
}

render() {
  cat <<EOF
table ip $TABLE {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		iifname "$CI_BRIDGE" ip daddr $GARM_VIP tcp dport $GARM_PORT counter dnat to $GARM_TARGET:$GARM_TARGET_PORT
	}
	chain postrouting {
		type nat hook postrouting priority srcnat; policy accept;
		ip saddr $CI_SUBNET oifname "$TAILNET_IF" ip daddr $GARM_TARGET tcp dport $GARM_TARGET_PORT counter masquerade
	}
}
EOF
}

case "${1:-}" in
  print)
    load
    render
    ;;
  apply)
    [[ $EUID -eq 0 ]] || die "apply requires root"
    load
    [[ $(cat /proc/sys/net/ipv4/ip_forward) == 1 ]] || die "net.ipv4.ip_forward is 0"
    { echo "add table ip $TABLE"; echo "delete table ip $TABLE"; render; } | nft -f -
    echo "garm-forward: applied table ip $TABLE"
    ;;
  remove)
    [[ $EUID -eq 0 ]] || die "remove requires root"
    nft delete table ip "$TABLE" 2>/dev/null || true
    echo "garm-forward: removed table ip $TABLE"
    ;;
  *)
    die "usage: garm-forward.sh print|apply|remove"
    ;;
esac
