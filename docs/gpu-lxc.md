# GPU LXC for Inkling inference

The Quadro RTX 3000 Mobile goes to the selected KVM LXC host VM. Its NVIDIA
driver provides character devices to an unprivileged, trusted OpenNebula LXC
named `inkling-gpu`. The first trial runs one process on the card and uses a
private Unix socket for inference. Whole-device passthrough gives the selected
VM exclusive use of the card. LXCs on that VM share the driver and VRAM.

This procedure targets Ubuntu 24.04, OpenNebula 7.4.1 and unified cgroups.
Resolve `lxc_host_vm_id` and the LXC host record `lxc_host_id` from the
retained private window preimage. Check both against the frontend and verify
the current datastore, memory, active LXCs and PCI ownership before preparing
any change. GPU attach, CUDA, inference and idle power are pending hardware
validation.

## 1. Owner and seat window

The owner owns bare-metal VFIO through the T132 window. The seat owns any
pause and restoration of CI sets. If this trial needs them parked, get the
T132 window first. Coordinate downtime for every active LXC on the selected
VM and retain its definition, PCI assignments, boot and recovery path before
making changes.

1. On the 7550, verify IOMMU is enabled and record the driver and PCI IDs
   for each function in the Quadro's group. Confirm the iGPU owns the console
   and check whether any GPU-side USB or audio function is in use. Assign
   the GPU's endpoint functions together. The upstream root port remains a
   host bridge. Stop if the group has another endpoint that must stay on the
   host. See [GPU passthrough](gpu-rdma.md).
2. With the VM stopped and owner approval in hand, the root operator binds
   the reviewed endpoint functions to `vfio-pci` using persistent per-BDF
   overrides (`driverctl set-override "$host_bdf" vfio-pci`, one approved
   function at a time). Record the old override and driver for each function
   first. Verify the group is viable, each endpoint is bound, the root port
   stays under host control, and console and SSH still work after any reboot.
3. On the frontend as `oneadmin`, verify that the target host's inventory
   contains the approved endpoints and that they are unallocated. Keep the
   LXC host VM on that host. The OpenNebula 7.4.1 CLI supports
   `onevm pci-attach "$lxc_host_vm_id" --pci "$short_address"` in POWEROFF or UNDEPLOYED state.
   Run it once per reviewed function with the short address reported by the
   host inventory. Check all PCI rows and their allocated IDs with
   `onevm show "$lxc_host_vm_id" -x` before `onevm resume "$lxc_host_vm_id"`.
   After boot, check `lspci -Dnnk` inside the VM. Guest BDFs can differ from
   host BDFs.
4. If the guest fails to initialize the card or a second boot fails to
   reinitialize it, stop and capture the guest NVIDIA and host VFIO/libvirt
   diagnostics. Mobile Optimus firmware can make ROM exposure and PCI resets
   fail. Keep the existing firmware, IOMMU groups and boot policy during the
   first trial. [OpenNebula NVIDIA passthrough](https://docs.opennebula.io/7.4/product/cluster_configuration/pci_passthrough_sriov/nvidia_gpu_passthrough/).

**Rollback.** Stop the inference process and the test LXC. Power off the
LXC host VM through OpenNebula. Use `onevm pci-detach "$lxc_host_vm_id" "$pci_id"`
for each newly added assignment. Confirm the previous PCI list before resuming the VM and its
original LXCs. The root operator restores the recorded endpoint overrides
(`driverctl unset-override "$host_bdf"` if there was no prior override) and
verifies the old bindings. Roll the host back with the console present if it
needs a reboot. Restore any parked CI sets through the seat and verify
serving capacity. Keep the previous test VM in place until the new path is
accepted and its retirement is authorized.

## 2. Install the driver in the LXC host VM

Use Ubuntu Noble packages inside the LXC host VM. The trial pins
`nvidia-driver-615-open=615.78.08-0ubuntu0.24.04.2` and matching userspace.
Check that a Canonical module for the running kernel matches this driver
before installing. The Turing open module requires GSP firmware. The driver
lives in the LXC host VM and the LXC uses matching
NVIDIA userspace. Direct binds are sufficient for this plain LXC profile.
[NVIDIA open-module documentation](https://download.nvidia.com/XFree86/Linux-x86_64/615.78.08/README/kernel_open.html).

Run this in the LXC host VM during the approved window. Review the simulation, especially
any kernel change. After installation, boot the matching guest kernel and
check the loaded version before rendering a profile.

```bash
driver=615.78.08-0ubuntu0.24.04.2
module="linux-modules-nvidia-615-open-$(uname -r)"
apt-cache policy "$module" nvidia-driver-615-open nvidia-kernel-common-615
sudo apt-get -s install "$module" "nvidia-driver-615-open=$driver" "nvidia-kernel-common-615=$driver" nvidia-modprobe
sudo apt-get install "$module" "nvidia-driver-615-open=$driver" "nvidia-kernel-common-615=$driver" nvidia-modprobe
```

Once booted on the matching ABI:

```bash
cat /sys/module/nvidia/version
sudo modprobe nvidia_uvm
sudo nvidia-modprobe -u
nvidia-smi --query-gpu=name,pci.bus_id,driver_version,compute_cap,memory.total,memory.free --format=csv
```

Require driver `615.78.08`, compute capability `7.5`, and the one Quadro.
Use the observed VRAM rather than a nominal board size. Keep other GPU clients
off during measurement.

## 3. Add a profile and create the test container

In the LXC host VM, use the guest BDF from `lspci -Dnnk` to render the profile to stdout.
It contains only the observed GPU, NVIDIA control and UVM nodes. The mount
targets are relative to the LXC root. No wildcard device rules, NVIDIA
toolkit hooks or broad directory binds are needed. Re-render after a reboot
if any device major or minor changed.
[LXC configuration reference](https://linuxcontainers.org/lxc/manpages/man5/lxc.container.conf.5.html).

```bash
bash scripts/render-gpu-lxc-profile.sh "$guest_bdf" > inkling-quadro
```

Review the six lines before installing the file on the frontend under
`/var/lib/one/remotes/etc/vmm/lxc/profiles/inkling-quadro`. Synchronize only
the OpenNebula LXC host record with `onehost sync --force "$lxc_host_id"`.
Read back the profile under `/var/tmp/one/etc/vmm/lxc/profiles/` in the LXC host VM
and compare its hash. The driver's `parse_profiles` reads the user
template's `LXC_PROFILES` and includes these files in the generated LXC
config. This is the same profile mechanism as the
[working-group runbook](https://github.com/chriscoveries/mynebula/pull/5).

Create a separate Ubuntu 24.04 amd64 test instance in the LXC cluster from
the existing unprivileged tenant template. Keep its existing network and
isolation settings, and append the GPU profile to any profiles the template
already requires. Proposed initial limits are 8 GiB of RAM, up to four vCPUs
and a 24 GiB root volume on the node-local OpenNebula datastore. Check the
VM's remaining RAM and disk and the physical datastore's free space before
admitting it. The model and build live in this container's home directory,
backed by the 7550 datastore. Leave the working-group volume alone.

```text
NAME = "inkling-gpu"
LXC_UNPRIVILEGED = "yes"
LXC_PROFILES = "inkling-quadro"
MEMORY = "8192"
VCPU = "4"
CPU = "2"
```

The profile example shows the GPU entry alone. Retain the tenant template's
other entries and image, disk and network IDs. `CPU` sets a scheduling share.
Read back the actual cgroup memory and CPU settings before the trial. Use
`inkling-gpu` as the guest's hostname and ensure Noble's signed `multiverse`
component is available inside it. Inspect the generated LXC config for the
expected idmap, profile and three binds. An existing LXC needs undeploy and
resume for a regenerated config. Use the fresh test LXC for this proof.

## 4. Build and run on the 7550

Send only this script to the container. Run `packages` as its root, then
run the other actions as the same ordinary container user from a clean home.
All model and template downloads originate in this LXC and stay in
`$HOME/inkling`. The fetch verifies exact lengths and checksums before
publishing either file. The build pins llama.cpp b12774, CUDA toolkit 13.4.3
and Turing `sm_75`. The guest package step installs userspace without a
kernel driver. [NVIDIA Noble CUDA archive](https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/),
[llama.cpp CUDA build](https://github.com/ggml-org/llama.cpp/blob/171527522610996f5f0acf12334e185156ca8f44/docs/build.md).

```bash
sudo bash scripts/inkling-gpu-lxc.sh packages
bash scripts/inkling-gpu-lxc.sh build
bash scripts/inkling-gpu-lxc.sh fetch
bash scripts/inkling-gpu-lxc.sh generate
bash scripts/inkling-gpu-lxc.sh embed
```

Inkling 2 Mini is an Apache-2.0 multimodal generator from Thinking Machines
Lab with 26.4B stored MoE parameters and a 2,304-wide text hidden state.
The trial uses AmSach's text-only MAPLE 64 Work IQ2_XXS GGUF, 4,846,417,344
bytes. llama.cpp loads the pinned model with 16 GPU layers from a minimum
4,096 MiB free, 2,048 context tokens, and one slot. The script requires the
native count of exactly 16 partially offloaded layers and a positive CUDA
model allocation before sending the request. The JSON row records the native
layer count, denominator and CUDA model allocation.
[Original model card](https://huggingface.co/thinkingmachines/Inkling-2-Mini),
[original config](https://huggingface.co/thinkingmachines/Inkling-2-Mini/blob/1fb4134b9a74f9681054f4ef82e4bf1f458a2337/config.json),
[community quant](https://huggingface.co/AmSach/Inkling-2-Mini-MAPLE-Sub5GB-GGUF/tree/4b49f3c765508d28c6fea0afb02c2150ba7d8f65).

The generation run is the GPU inference acceptance test. The separate
`embed` leg is an experimental mean-pooled hidden-state probe on the same
generative checkpoint. A returned vector proves the endpoint and records its
observed width. A refusal is acceptable evidence of the compatibility limit.
Retrieval quality and production embedding suitability require a dedicated
embedding model and its own test. [llama.cpp server embedding contract](https://github.com/ggml-org/llama.cpp/blob/171527522610996f5f0acf12334e185156ca8f44/tools/server/README.md).

Each successful leg prints one JSON row. Record prompt and generation
tokens/s (generation only), measured total and peak VRAM, and peak device
power, fan duty and temperature sampled at one second. A mobile GPU can
return an unavailable fan or power reading. Those fields are null. Retain the
raw samples and allocation log in the LXC and record the laptop fan behavior
separately. Keep the existing quiet-first power and fan settings. After both
legs, confirm no inference listener or GPU process remains. Runtime suspend
and physical D3cold are separate observations. The owner can read the PCI
power state after idle without starting another NVML sampler.
