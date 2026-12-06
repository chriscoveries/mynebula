#!/bin/bash
# Console helper for the disposable USB VM matrix (docs/usb-vm-matrix.md).
# Run as oneadmin on the OpenNebula front end. KVM_HOST and MATRIX_VMS must be set.
#   matrix-console.sh shot <vm> <out.png>        virsh screenshot (needs python3-pil locally)
#   matrix-console.sh keys <vm> KEY ...          send keys; KEY_LEFTSHIFT+KEY_E is a chord
#   matrix-console.sh type <vm> "TEXT"           type text (letters, digits, space, - / . ( ) $ = , _)
# Every request is validated in full before anything is sent; nothing partial is typed.
set -euo pipefail
: "${KVM_HOST:?set KVM_HOST}" "${MATRIX_VMS:?set MATRIX_VMS, e.g. \"63 64\"}"
[ "$#" -ge 2 ] || { echo "usage: $0 shot|keys|type <vm> ..." >&2; exit 2; }
cmd=$1 vm=$2; shift 2

[[ $vm =~ ^[0-9]+$ ]] || { echo "VM id must be numeric" >&2; exit 2; }
authorized=no
read -r -a allow <<< "$MATRIX_VMS"   # literal words, no glob expansion
for v in "${allow[@]}"; do
  [[ $v =~ ^[0-9]+$ ]] || { echo "MATRIX_VMS must hold numeric ids" >&2; exit 2; }
  [ "$v" = "$vm" ] && authorized=yes
done
[ "$authorized" = yes ] || { echo "refusing: VM $vm is not in MATRIX_VMS" >&2; exit 2; }
[[ $KVM_HOST =~ ^[A-Za-z0-9._@-]+$ ]] || { echo "KVM_HOST has unexpected characters" >&2; exit 2; }

KEY_RE='^KEY_[A-Z0-9]+(\+KEY_[A-Z0-9]+)*$'

to_keys() {  # prints one token per line; fails on any unsupported character
  local s=$1 i c
  for ((i = 0; i < ${#s}; i++)); do
    c=${s:i:1}
    case $c in
      [A-Z]) echo "KEY_LEFTSHIFT+KEY_$c" ;;
      [a-z]) echo "KEY_${c^^}" ;;
      [0-9]) echo "KEY_$c" ;;
      ' ') echo KEY_SPACE ;;  '-') echo KEY_MINUS ;;  '/') echo KEY_SLASH ;;
      '.') echo KEY_DOT ;;    '=') echo KEY_EQUAL ;;  ',') echo KEY_COMMA ;;
      '(') echo KEY_LEFTSHIFT+KEY_9 ;;  ')') echo KEY_LEFTSHIFT+KEY_0 ;;
      '$') echo KEY_LEFTSHIFT+KEY_4 ;;  '_') echo KEY_LEFTSHIFT+KEY_MINUS ;;
      *) echo "unsupported character in text" >&2; return 1 ;;
    esac
  done
}

send() {  # validates every token first, then sends; tokens contain only [A-Z0-9_+]
  local k
  [ "$#" -gt 0 ] || { echo "no keys given" >&2; exit 2; }
  for k in "$@"; do [[ $k =~ $KEY_RE ]] || { echo "invalid key token: $k" >&2; exit 2; }; done
  local -a chord
  for k in "$@"; do
    IFS=+ read -r -a chord <<< "$k"
    ssh -- "$KVM_HOST" virsh -c qemu:///system send-key "one-$vm" "${chord[@]}" >/dev/null
  done
}

case $cmd in
  shot)
    [ "$#" -eq 1 ] || { echo "usage: $0 shot <vm> <out.png>" >&2; exit 2; }
    out=$1
    ppm=$(mktemp)
    trap 'rm -f "$ppm"' EXIT
    ssh -- "$KVM_HOST" 'set -e; t=$(mktemp -d); trap "rm -rf \"$t\"" EXIT; virsh -c qemu:///system screenshot "one-'"$vm"'" "$t/s.ppm" >/dev/null; cat "$t/s.ppm"' > "$ppm"
    python3 -I -c 'import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2])' "$ppm" "$out"
    ;;
  keys)
    send "$@" ;;
  type)
    [ "$#" -eq 1 ] || { echo "usage: $0 type <vm> \"TEXT\"" >&2; exit 2; }
    tokens=$(to_keys "$1")          # set -e aborts here on any unsupported character
    mapfile -t ks <<< "$tokens"
    send "${ks[@]}" ;;
  *)
    echo "usage: $0 shot|keys|type <vm> ..." >&2; exit 2 ;;
esac
