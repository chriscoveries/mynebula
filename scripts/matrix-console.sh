#!/bin/bash
# Console helper for the disposable USB VM matrix (docs/usb-vm-matrix.md).
# Run as oneadmin on the OpenNebula front end. KVM_HOST and MATRIX_VMS must be set.
#   matrix-console.sh shot <vm> <out.png>        virsh screenshot (needs python3-pil locally)
#   matrix-console.sh keys <vm> KEY ...          send keys; KEY_LEFTSHIFT+KEY_E is a chord
#   matrix-console.sh type <vm> "TEXT"           type text (letters, digits, space, - / . ( ) $ = , _)
set -euo pipefail
: "${KVM_HOST:?set KVM_HOST}" "${MATRIX_VMS:?set MATRIX_VMS, e.g. \"63 64\"}"
cmd=$1 vm=$2; shift 2
case " $MATRIX_VMS " in *" $vm "*) ;; *) echo "refusing: VM $vm is not in MATRIX_VMS" >&2; exit 2;; esac
virsh_remote() { ssh "$KVM_HOST" "virsh -c qemu:///system $*"; }
to_keys() {
  local s=$1 i c
  for ((i = 0; i < ${#s}; i++)); do
    c=${s:i:1}
    case $c in
      [A-Z]) printf 'KEY_LEFTSHIFT+KEY_%s ' "$c" ;;
      [a-z]) printf 'KEY_%s ' "${c^^}" ;;
      [0-9]) printf 'KEY_%s ' "$c" ;;
      ' ') printf 'KEY_SPACE ' ;;  '-') printf 'KEY_MINUS ' ;;  '/') printf 'KEY_SLASH ' ;;
      '.') printf 'KEY_DOT ' ;;    '=') printf 'KEY_EQUAL ' ;;  ',') printf 'KEY_COMMA ' ;;
      '(') printf 'KEY_LEFTSHIFT+KEY_9 ' ;;  ')') printf 'KEY_LEFTSHIFT+KEY_0 ' ;;
      '$') printf 'KEY_LEFTSHIFT+KEY_4 ' ;;  '_') printf 'KEY_LEFTSHIFT+KEY_MINUS ' ;;
      *) echo "unsupported character: $c" >&2; exit 2 ;;
    esac
  done
}
send() { local k; for k in "$@"; do virsh_remote send-key "one-$vm" "${k//+/ }" >/dev/null; done; }
case $cmd in
  shot)
    out=$1
    ssh "$KVM_HOST" "virsh -c qemu:///system screenshot one-$vm /tmp/one-$vm.ppm >/dev/null && cat /tmp/one-$vm.ppm; rm -f /tmp/one-$vm.ppm" > "$out.ppm"
    python3 -c 'import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2])' "$out.ppm" "$out"
    rm -f "$out.ppm" ;;
  keys) send "$@" ;;
  type) read -r -a ks <<< "$(to_keys "$1")"; send "${ks[@]}" ;;
  *) echo "usage: $0 shot|keys|type <vm> ..." >&2; exit 2 ;;
esac
