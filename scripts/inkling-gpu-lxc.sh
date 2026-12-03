#!/usr/bin/env bash
# Bootstrap and exercise the Ubuntu 24.04 inkling-gpu test container.
set -euo pipefail
umask 077

driver_package=615.78.08-0ubuntu0.24.04.2
driver_version=615.78.08
cuda_archive=https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64
keyring_sha=d2a6b11c096396d868758b86dab1823b25e14d70333f1dfa74da5ddaf6a06dba
llama_commit=171527522610996f5f0acf12334e185156ca8f44
model_name=Inkling-2-Mini-MAPLE-64exp-Work-IQ2_XXS.gguf
model_bytes=4846417344
model_sha=4101ed408f1c6b210ecda5f0a0bc40cf34224031bf7fd5ec3c466a7a91be9dcb
model_url=https://huggingface.co/AmSach/Inkling-2-Mini-MAPLE-Sub5GB-GGUF/resolve/4b49f3c765508d28c6fea0afb02c2150ba7d8f65/$model_name
template_url=https://huggingface.co/thinkingmachines/Inkling-2-Mini/raw/1fb4134b9a74f9681054f4ef82e4bf1f458a2337/chat_template.jinja
template_sha=53a9035f3255945704b5857657cfb00c1165090c0641c4f782a0cbf268cc16dc

fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $# == 1 ]] || fail 'usage: inkling-gpu-lxc.sh {packages|build|fetch|generate|embed}'
case $1 in
    packages|build|fetch|generate|embed) ;;
    *) fail 'use packages, build, fetch, generate or embed' ;;
esac
[[ $(systemd-detect-virt --container) == lxc && $(hostname -s) == inkling-gpu ]] ||
    fail 'run in the dedicated inkling-gpu LXC on the 7550'
# shellcheck disable=SC1091
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(uname -m) == x86_64 ]] ||
    fail 'Ubuntu 24.04 amd64 is required'
[[ -c /dev/nvidiactl && -c /dev/nvidia-uvm ]] || fail 'the NVIDIA profile is missing'

https=(curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https')

if [[ $1 == packages ]]; then
    [[ $EUID == 0 ]] || fail 'run packages as container root'
    apt=(apt-get -o DPkg::Lock::Timeout=120)
    "${apt[@]}" update
    "${apt[@]}" install -y --no-install-recommends \
        ca-certificates curl jq git cmake ninja-build g++-13 build-essential \
        "libnvidia-compute-615=$driver_package" "nvidia-utils-615=$driver_package"
    keydir=$(mktemp -d)
    trap 'rm -f -- "$keydir/cuda-keyring.deb"; rmdir -- "$keydir"' EXIT
    "${https[@]}" --max-time 60 --max-filesize 65536 \
        --output "$keydir/cuda-keyring.deb" "$cuda_archive/cuda-keyring_1.1-1_all.deb"
    printf '%s  %s\n' "$keyring_sha" "$keydir/cuda-keyring.deb" | sha256sum --check --status
    dpkg -i "$keydir/cuda-keyring.deb"
    "${apt[@]}" update
    "${apt[@]}" install -y --no-install-recommends \
        cuda-toolkit-13-4=13.4.3-1 cuda-nvcc-13-4=13.4.92-1 \
        cuda-cudart-13-4=13.4.92-1 libcublas-13-4=13.8.0.4-1
    exit 0
fi

[[ $EUID != 0 ]] || fail 'run build, fetch and inference as the container user'
gpu=$(nvidia-smi --query-gpu=name,driver_version,compute_cap,memory.total,memory.free \
    --format=csv,noheader,nounits)
gpu_pattern='^(NVIDIA )?Quadro RTX 3000[^,]*, ([0-9.]+), 7\.5, ([0-9]+), ([0-9]+)$'
[[ $gpu =~ $gpu_pattern && ${BASH_REMATCH[2]} == "$driver_version" ]] ||
    fail 'expected one Quadro RTX 3000 with CUDA capability 7.5 and the matching driver'
vram_total=${BASH_REMATCH[3]}
vram_free=${BASH_REMATCH[4]}

work=$HOME/inkling
install -d -m 0700 "$work"
exec 9>"$work/lock"
flock -n 9 || fail 'another Inkling operation holds this work directory'

if [[ $1 == build ]]; then
    src=$work/llama.cpp
    if [[ ! -e $src ]]; then
        git clone --depth 1 --branch b12774 https://github.com/ggml-org/llama.cpp.git "$src"
    fi
    [[ $(git -C "$src" rev-parse HEAD) == "$llama_commit" &&
        -z $(git -C "$src" status --porcelain) ]] || fail 'expected a clean pinned llama.cpp checkout'
    cuda=/usr/local/cuda-13.4
    cmake -S "$src" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER=/usr/bin/gcc-13 -DCMAKE_CXX_COMPILER=/usr/bin/g++-13 \
        -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 -DCMAKE_CUDA_COMPILER="$cuda/bin/nvcc" \
        -DCUDAToolkit_ROOT="$cuda" -DCMAKE_CUDA_ARCHITECTURES=75-real -DGGML_CUDA=ON \
        -DLLAMA_BUILD_NUMBER=12774 -DLLAMA_BUILD_COMMIT="$llama_commit" \
        -DLLAMA_BUILD_TOOLS=ON -DLLAMA_BUILD_SERVER=ON -DLLAMA_BUILD_UI=OFF \
        -DLLAMA_BUILD_APP=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TESTS=OFF
    cmake --build "$work/build" --parallel 2 --target llama-server
    exit 0
fi

check_artifact() {
    local path=$1 bytes=$2 digest=$3
    [[ -f $path && ! -L $path && $(stat -c '%s' "$path") == "$bytes" ]] &&
        printf '%s  %s\n' "$digest" "$path" | sha256sum --check --status
}

fetch_artifact() {
    local path=$1 bytes=$2 digest=$3 url=$4 stage
    if [[ ! -e $path && ! -L $path ]]; then
        stage=$(mktemp "$work/.download.XXXXXXXX")
        if ! "${https[@]}" --max-time 1800 --max-filesize "$bytes" --output "$stage" "$url" ||
            ! check_artifact "$stage" "$bytes" "$digest" || ! mv -T -- "$stage" "$path"; then
            rm -f -- "$stage"
            fail 'download failed or differed from its pin'
        fi
    fi
    check_artifact "$path" "$bytes" "$digest" || fail "artifact differs from its pin: ${path##*/}"
}

model=$work/$model_name
template=$work/inkling-chat.jinja
if [[ $1 == fetch ]]; then
    free=$(df -B1 --output=avail "$work" | tail -1)
    [[ $free =~ ^[[:space:]]*[0-9]+$ ]] || fail 'could not measure container storage'
    [[ -f $model ]] || (( free >= model_bytes + 2147483648 )) ||
        fail 'need the model size plus 2 GiB free in the container'
    fetch_artifact "$template" 6868 "$template_sha" "$template_url"
    fetch_artifact "$model" "$model_bytes" "$model_sha" "$model_url"
    exit 0
fi

check_artifact "$model" "$model_bytes" "$model_sha" || fail 'fetch the pinned model first'
check_artifact "$template" 6868 "$template_sha" || fail 'fetch the pinned chat template first'
(( vram_free >= 4096 )) || fail 'the partial-offload trial needs 4096 MiB of free VRAM'
server=$work/build/bin/llama-server
[[ -x $server ]] || fail 'build llama-server first'
timeout -k 5s 20s "$server" --list-devices 2>&1 | grep -E 'CUDA[0-9]+: .*Quadro RTX 3000' >&2 ||
    fail 'the pinned build did not expose a CUDA device'

record=$(mktemp -d "$work/proof.XXXXXXXX")
private_socket=$(mktemp -d /tmp/inkling.XXXXXXXX)
socket=$private_socket/llama.sock
server_pid=
sampler_pid=
cleanup() {
    if [[ -n $server_pid ]]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
    if [[ -n $sampler_pid ]]; then
        kill "$sampler_pid" 2>/dev/null || true
        wait "$sampler_pid" 2>/dev/null || true
    fi
    rm -f -- "$socket"
    rmdir -- "$private_socket"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'Evidence directory: %s\n' "$record" >&2

layers=16
args=(--host "$socket" --offline --no-webui --fit off -ngl "$layers" -c 2048 -t 4 -tb 4
    -b 256 -ub 256 --parallel 1 --cache-ram 0 --jinja --chat-template-file "$template")
if [[ $1 == embed ]]; then
    args+=(--embedding --pooling mean)
fi
timeout -k 5s 240s stdbuf -oL nvidia-smi --query-gpu=memory.used,power.draw,fan.speed,temperature.gpu \
    --format=csv,noheader,nounits --loop=1 > "$record/nvidia.csv" &
sampler_pid=$!
timeout -k 5s 240s env -i HOME="$HOME" PATH=/usr/bin:/bin \
    "$server" -m "$model" "${args[@]}" > "$record/server.log" 2>&1 &
server_pid=$!
local_http=(curl --disable --noproxy '*' --unix-socket "$socket" --silent --show-error)
deadline=$((SECONDS + 90))
while ! "${local_http[@]}" --fail --max-time 2 http://localhost/health 2>/dev/null |
    jq -e '.status == "ok"' >/dev/null; do
    (( SECONDS < deadline )) && kill -0 "$server_pid" 2>/dev/null ||
        fail 'llama-server did not become ready; inspect server.log'
    sleep 1
done
"${local_http[@]}" --fail --max-time 5 http://localhost/props |
    jq -e --arg build "b12774-$llama_commit" '.build_info == $build' >/dev/null ||
    fail 'the running server differs from the pinned b12774 build'
offload=$(sed -nE 's#.*offloaded ([0-9]+)/([0-9]+) layers to GPU.*#\1 \2#p' "$record/server.log")
[[ $offload =~ ^([0-9]+)\ ([0-9]+)$ ]] || fail 'missing or ambiguous native offload count'
offloaded=${BASH_REMATCH[1]}
offloadable=${BASH_REMATCH[2]}
((offloaded == layers && offloaded < offloadable)) ||
    fail 'native log differs from the requested partial offload'
cuda_model_mib=$(awk '/CUDA[0-9]+[[:space:]]+model buffer size =/ { size += $(NF-1) }
    END { if (size <= 0) exit 1; print size }' "$record/server.log") ||
    fail 'native log did not report a positive CUDA model allocation'

prompt='Building a website can be done in 10 simple steps:'
route=/completion
if [[ $1 == generate ]]; then
    payload=$(jq -cn --arg prompt "$prompt" \
        '{prompt:$prompt,n_predict:64,ignore_eos:true,temperature:0,cache_prompt:false}')
else
    route=/v1/embeddings
    payload=$(jq -cn --arg input "$prompt" '{input:$input,encoding_format:"float"}')
fi
if ! printf '%s' "$payload" | "${local_http[@]}" --fail-with-body --max-time 120 \
    -H 'Content-Type: application/json' --data-binary @- "http://localhost$route" \
    > "$record/reply.json"; then
    fail "request failed in $1 mode; inspect reply.json and server.log"
fi
cleanup
trap - EXIT

jq -nce --arg mode "$1" --arg commit "$llama_commit" --arg driver "$driver_version" \
    --argjson vram_total "$vram_total" --argjson vram_free "$vram_free" \
    --argjson offloaded "$offloaded" --argjson offloadable "$offloadable" \
    --argjson cuda_model_mib "$cuda_model_mib" \
    --slurpfile reply "$record/reply.json" --rawfile telemetry "$record/nvidia.csv" '
      def number_or_null: sub("^ +"; "") | sub(" +$"; "") | tonumber? // null;
      ($telemetry | split("\n") | map(select(length > 0) | split(",") | map(number_or_null))) as $samples
      | if ($samples | map(.[0] | numbers) | length) == 0 then error("no VRAM sample") else . end
      | $reply[0] as $answer
      | {mode:$mode, driver:$driver, llama_commit:$commit, vram_total_mib:$vram_total,
         vram_free_before_mib:$vram_free, gpu_layers_offloaded:$offloaded,
         gpu_layers_total:$offloadable, cuda_model_mib:$cuda_model_mib, context:2048,
         vram_peak_mib:($samples | map(.[0] | numbers) | max),
         gpu_power_peak_w:($samples | map(.[1] | numbers) | max),
         gpu_fan_peak_percent:($samples | map(.[2] | numbers) | max),
         gpu_temp_peak_c:($samples | map(.[3] | numbers) | max),
         sample_count:($samples | length)}
      + (if $mode == "embed" then
          ($answer.data[0].embedding // []) as $vector
          | if ($vector | length) > 0 and ($vector | all(.[]; type == "number" and isfinite)) then
              {embedding_dimensions:($vector | length), pooling:"mean"}
            else error("no finite embedding returned") end
        else
          $answer.timings as $t
          | if $t.predicted_n == 64 and $t.cache_n == 0 and $t.prompt_n > 0 and
               $t.prompt_per_second > 0 and $t.predicted_per_second > 0 then
              {prompt_tokens:$t.prompt_n, generated_tokens:$t.predicted_n,
               prompt_tok_s:$t.prompt_per_second, generation_tok_s:$t.predicted_per_second}
            else error("unexpected generation or timing result") end
        end)'
