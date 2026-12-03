# GPU LXC on the 7550

The Quadro RTX 3000 Mobile goes to the existing KVM LXC host VM, `lxc-7550`
(VM 5). Its NVIDIA driver provides character devices to an unprivileged,
trusted OpenNebula LXC named `inkling-gpu`. The first trial runs one process on
the card and uses a private Unix socket for inference. Whole-device passthrough
gives VM 5 exclusive use of the card. Device sharing inside VM 5 does not
partition VRAM or provide tenant isolation.

On Dec 3, VM 5 was running Ubuntu 24.04 with kernel `6.8.0-151-generic`,
four vCPUs, 16 GiB RAM, unified cgroups, LXC 5.0.3 and
`opennebula-node-lxc` 7.4.1-1. It had one running LXC, a 60 GiB boot disk
with about 48.5 GiB free, and a 400 GiB volume used for working groups. Neither
VM 5 nor the original T132 test VM (VM 28) had a PCI device assigned. GPU
attach, CUDA, inference and idle power are pending hardware validation.

## 1. Owner and seat window

The owner owns bare-metal VFIO through hostops #214 item 4 and T132. The
seat owns any pause and restoration of CI sets 32 and 33. If this trial needs
those sets parked, get the T132 window first. Coordinate downtime for the
running LXC on VM 5 and retain the current VM definition, PCI assignments,
boot and recovery path before making changes.

1. On the 7550, verify IOMMU is enabled and record the driver and PCI IDs
   for each function in the Quadro's group. Confirm the iGPU owns the console
   and check whether any GPU-side USB or audio function is in use. The prior
   read showed four endpoint functions and their upstream root port. The root
   port remains a host bridge. Stop if the group has another endpoint that
   must stay on the host. See [GPU passthrough](gpu-rdma.md).
2. With the VM stopped and owner approval in hand, the root operator binds
   the reviewed endpoint functions to `vfio-pci` using persistent per-BDF
   overrides (`driverctl set-override "$host_bdf" vfio-pci`, one approved
   function at a time). Record the old override and driver for each function
   first. Verify the group is viable, each endpoint is bound, the root port
   stays under host control, and console and SSH still work after any reboot.
3. On the frontend as `oneadmin`, verify the inventory for the 7550 contains
   the four endpoints and that they are unallocated. Keep VM 5 on that host.
   The installed OpenNebula 7.4.1 CLI supports
   `onevm pci-attach 5 --pci "$short_address"` in POWEROFF or UNDEPLOYED state.
   Run it once per reviewed function with the short address reported by the
   host inventory. Check all four PCI rows and their allocated IDs in
   `onevm show 5 -x` before `onevm resume 5`. After boot, check `lspci -Dnnk`
   inside VM 5. Guest BDFs can differ from host BDFs.
4. If the guest fails to initialize the card or a second boot fails to
   reinitialize it, stop and capture the guest NVIDIA and host VFIO/libvirt
   diagnostics. Mobile Optimus firmware can make ROM exposure and PCI resets
   fail. Keep the existing firmware, IOMMU groups and boot policy during the
   first trial. [OpenNebula NVIDIA passthrough](https://docs.opennebula.io/7.4/product/cluster_configuration/pci_passthrough_sriov/nvidia_gpu_passthrough/).

**Rollback.** Stop the inference process and the test LXC. Power off VM 5
through OpenNebula, and use `onevm pci-detach 5 PCI_ID` for the newly added
assignments. Confirm the previous PCI list before resuming the VM and its
original LXCs. The root operator restores the recorded endpoint overrides
(`driverctl unset-override "$host_bdf"` if there was no prior override) and
verifies the old bindings. Roll the host back with the console present if it
needs a reboot. Restore any parked CI sets through the seat and verify
serving capacity. VM 28 remains separate until the new path is accepted and
its retirement is authorized.

## 2. Install the driver in the LXC host VM

Use Ubuntu Noble packages inside VM 5. On Dec 3, its package lists offered
`nvidia-driver-615-open=615.78.08-0ubuntu0.24.04.2`, the matching userspace and
a Canonical module for its running kernel. Recheck that the module package
actually matches this driver before installing. The Turing open module
requires GSP firmware. This driver lives in VM 5 and the LXC uses matching
NVIDIA userspace. Direct binds are sufficient for this plain LXC profile.
[NVIDIA open-module documentation](https://download.nvidia.com/XFree86/Linux-x86_64/615.78.08/README/kernel_open.html).

Run this in VM 5 during the approved window. Review the simulation, especially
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

In VM 5, use the guest BDF from `lspci -Dnnk` to render the profile to stdout.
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
Read back the profile under `/var/tmp/one/etc/vmm/lxc/profiles/` in VM 5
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
4,096 MiB free, 2,048 context tokens, and one slot. The script confirms
the model's CUDA layer offload before sending the request.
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
