# Hold NVIDIA packages out of unattended-upgrades on streaming

**Card:** #2323 — Stop unattended NVIDIA upgrades from breaking the GPU driver on streaming

## Design

Keep `unattended-upgrades` away from the hand-owned NVIDIA driver packages on every GPU host,
instead of allowing scheduled reboots.

- The driver is hand-owned on `streaming` (`driver.enabled: false` in the GPU Operator chart).
  On 2027-01-01 `unattended-upgrades` bumped the NVIDIA userspace packages while the loaded
  kernel module stayed on the old version (DKMS never built the new module because
  `linux-headers-*` was missing), so `nvidia.com/gpu` allocatable dropped to 0.
- Allowing `Automatic-Reboot` would reboot a K3s control-plane node running Plex and the media
  stack without warning, and would not fix a module DKMS failed to build.
- Holding the packages lets kernel and security updates continue unattended; the driver moves
  deliberately with a documented upgrade procedure and reboot.

## Tasks

1. Add an `unattended_upgrades` role that writes
   `/etc/apt/apt.conf.d/51unattended-upgrades-local` from a host-declared list of package-name
   regular expressions and installs host-declared packages; remove the drop-in when a host
   declares no blacklist.
2. List the role in `ansible/playbooks/site.yml` and declare `^nvidia-`, `^libnvidia-` and
   `linux-headers-generic` in `ansible/inventory/host_vars/streaming.yml`.
3. Document the choice and the deliberate driver-upgrade procedure in
   `docs/runbooks/gpu-operator.md`, and add the role row to `docs/how-it-works/ansible.md`.
4. Add tests in `hack/tests/test_ansible_layer.py` for the patterns, drop-in path, package and
   rendered template.
5. Apply the role to `streaming` and verify `unattended-upgrades` sees the blacklist while
   `nvidia-smi` and `nvidia.com/gpu` remain healthy.

## Verification

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_ansible_layer.py`
- `hack/check-all.sh`
- On `streaming`: `apt-config dump` shows both patterns; `unattended-upgrades --dry-run --debug`
  reports the blacklist and no NVIDIA package is upgraded; `nvidia-smi` reports `580.196.11`
  and `nvidia.com/gpu` allocatable is `1`.
