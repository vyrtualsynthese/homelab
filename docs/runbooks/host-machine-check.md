# A host logged a machine check: decode it, then clear the hardware

> **In one line.** You clear a host that logs an uncorrectable machine check by moving the firmware,
> then the memory and CPU settings, back to what the vendor validated — and by replacing the CPU when
> the same bank answers at stock.
>
> **Use it when** a host resets with no shutdown record, `HostMachineCheck` fires, or a boot opens with
> `mce: [Hardware Error]` · **Verified** pending — the diagnosis is proved 2026-12-08; the hardware
> steps have not been run · **Kind:** how-to
>
> **Sources** [`reference/alerts.md`](../reference/alerts.md) (the `HostMachineCheck` rule and its
> journal query), [`audit/hosts-2026-11-24.md`](../audit/hosts-2026-11-24.md) (the host inventory),
> and `mkdocs.yml`.

A machine check is a fault the CPU reports about itself. **Uncorrectable** (the `UC` bit) means the
processor could not recover, and on a desktop board the platform usually resets before the kernel can
write a panic. That is why a reset has no shutdown record: the machine never got to shut down.

The signature below is `streaming`'s, measured on 2026-12-08. Read it as the worked example, not as
the only possible one: the method is the same for any bank, and the remediation ladder is the same for
any host whose fault survives its firmware and memory.

## The signature on `streaming`

Eight resets from 2026-11-06 to 2026-12-08, every one preceded by the same machine check. The last
line of the old boot is followed by the next boot in 30–110 seconds, which is POST.

| Reset (last journal line of the boot) | CPU | Bank | Status | Error code |
|---|---|---|---|---|
| 2026-11-06 05:18:26 | 12 | 5 | `bea0000001000108` | `0x0108` |
| 2026-11-16 03:49:31 | 12 | 5 | `bea0000001000108` | `0x0108` |
| 2026-11-17 04:20:01 | 12 | 5 | `bea0000001000108` | `0x0108` |
| 2026-11-22 04:53:38 | 12 | 5 | `bea0000000000108` | `0x0108` |
| 2026-12-01 03:46:34 | 12 | 5 | `bea0000000000108` | `0x0108` |
| 2026-12-03 02:53:17 | 4 | 5 | `bea0000000000108` | `0x0108` |
| 2026-12-05 02:51:53 | 12 | 5 | `bea0000000000108` | `0x0108` |
| 2026-12-08 02:36:09 | 12 | 5 | `bea0000001000108` | `0x0108` |

The interval between resets fell from eleven days to two. The last one came 52 minutes after a clean
shutdown and reboot, so the fault no longer waited for the nightly window. Seven of the eight name
CPU 12 (APIC ID 9); one names CPU 4. A fault that moves between cores is still one package.

The register word decodes as follows. `MCA_IPID` carries the SMCA hardware id, `0xB0` (MCA type 5,
execution unit), which is the unit Windows reports as **Cache Hierarchy Error**. The address varies;
it is a physical address, not a module.

| Field | Value | Meaning |
|---|---|---|
| `VAL` (bit 63) | 1 | the status register holds an error |
| `UC` (bit 61) | 1 | uncorrectable |
| `EN` (bit 60) | 1 | the error was enabled for reporting |
| `MISCV`, `ADDRV`, `PCC`, `TCC` | 1 | the model-specific, address and processor-context fields are valid |
| `MCACOD` (bits 15:0) | `0x0108` | the machine-check error code |
| `MSCOD` (bits 31:16) | `0x0100` | the model-specific code; absent in some events |

The host it runs on: AMD Ryzen 7 5800X, Gigabyte B550 AORUS ELITE AX, BIOS F16 (2023-06-08, AGESA
1.2.0.8 — AMD's firmware package for the board, which carries the CPU microcode), microcode
`0xa201025`, Ubuntu 22.04.5 on kernel 6.8.0-149.

## Preconditions

- You can reach the host and it answers with passwordless sudo:
  `ssh -i ~/.ssh/homelab_live ansible@192.168.1.46 'sudo -n true'` prints nothing and exits 0.
- You can reach the machine's rear panel. **The BIOS flash needs no display or keyboard** — Q-Flash
  Plus does it from the soft-off state. The memory profile and PBO settings in Step 3, and the memtest
  choice in Step 4, still need the UEFI or GRUB screen.
- You have a FAT32 USB stick for the BIOS files, and the previous version downloaded beside the new
  one.

Agent-doable steps are marked **agent**; the rest need you at the machine.

## Step 1 — Read the record before the next reboot (agent)

The persistent journal keeps the old boots, so the evidence is one read on a host that is up now.

```bash
journalctl --list-boots
sudo journalctl -k -b -1 | head -20        # the boot before this one
sudo journalctl -k | grep -E 'Machine Check|Machine check events'
last -x -F | head -20                      # a clean shutdown appears here; an MCE reset does not
```

Install the decoder so a future event is stored rather than only printed:

```bash
sudo apt-get install -y rasdaemon edac-utils
sudo systemctl status rasdaemon            # active (running)
sudo ras-mc-ctl --summary                  # 'No MCE errors' until the next one
```

`rasdaemon` records each machine check in `/var/lib/rasdaemon/ras-mc_event.db` (table
`mce_record`), which survives a reboot. `edac-util` will still report no memory controller on this
board: EDAC counts ECC memory, and these DIMMs are non-ECC. That is expected, not a finding.

The `HostMachineCheck` rule ([`reference/alerts.md`](../reference/alerts.md)) reads the same line from
Loki and fires within one evaluation, so a reboot names its own cause instead of surfacing only as
`NodeDown` five minutes later.

## Step 2 — Move the firmware to the current release (you, Q-Flash Plus)

On 2026-12-08 the board runs F16 (2023-06-08). Gigabyte's page for the B550 AORUS ELITE AX (rev. 1.0)
lists **F21d, 2026-11-16, AGESA ComboV2 1.2.0.12, checksum 4714** as the newest. The moves between
F16 and F21d include AGESA 1.2.0.B through 1.2.0.12, which carry CPU microcode and errata fixes — the
part of the platform that decides how the execution unit behaves under boost.

This board has **Q-Flash Plus**: it flashes from the S5 (soft-off) state, without a CPU, memory,
graphics card, display or keyboard. You still need your hands at the rear panel, but no screen.

1. Download F21d and keep the F16 file. Extract both archives; rename the F21d image to
   `GIGABYTE.bin` (Gigabyte's required name for Q-Flash Plus). Copy it to the root of a FAT32 USB
   stick, and keep F16 on the stick under its original name for Q-Flash.
2. Shut the host down to S5 (`sudo poweroff`) and leave the power supply connected. Q-Flash Plus
   needs standby power; if the UEFI's **ErP** setting is enabled it cuts that power (the default is
   Disabled, so this is usually fine).
3. Insert the stick into the **Q-Flash Plus port** — the USB 3.2 Gen 1 port the manual labels callout
   `g`, immediately left of the two red USB 3.2 Gen 2 ports — then press the **Q-Flash Plus** button
   on the rear panel. The **QFLED** blinks while the board matches and flashes the file and stops
   when it finishes. Do not switch off the power during this.
4. Power on. Enter the UEFI and **Load Optimized Defaults**, then continue with Step 3. Confirm the
   version at the next boot: `sudo dmidecode -t bios | grep -E 'Version|Release Date'`.

**Load Optimized Defaults is a menu item, so this one action needs a keyboard and monitor.** The
screen-free equivalent is the board's `CLR_CMOS` jumper: unplug the power, short the two pins for a
few seconds, and the CMOS returns to factory values — the same stock state, with XMP off and PBO and
Curve Optimizer at their defaults. It also erases the boot order, though: if the firmware no longer
finds Ubuntu, you need the screen to pick the disk. Step 4's memtest needs the screen in any case, so
treat the first boot after the flash as a session at the machine.

If Q-Flash Plus does not start, check the three usual causes before falling back: ErP cutting standby
power, the stick in the wrong USB port, or the file not named `GIGABYTE.bin` on a FAT32 partition. The
fallback is Q-Flash from the UEFI screen, which needs a display and keyboard.

If the board will not POST after the flash, put the F16 file back with Q-Flash (or rename F16 to
`GIGABYTE.bin` and use Q-Flash Plus again). This is the way back for this step.

## Step 3 — Run the CPU and memory at stock (you, UEFI)

XMP (the memory profile; some boards label their AMD version DOCP) is on today: the four DIMMs are
Corsair `CMK32GX4M4B3200C16`, whose SPD profile is 2133 MT/s at 1.2 V, but `dmidecode` reads them
configured at 3200 MT/s. That 3200 is the kit's tested overclock at 1.35 V, not a JEDEC default.

Set, in the UEFI:

- **XMP / DOCP: Disabled** — the DIMMs fall back to 2133 MT/s at 1.2 V.
- **Precision Boost Overdrive (PBO): Disabled** (an automatic overclock that raises the CPU's power
  limits).
- **Curve Optimizer: Disabled** (a per-core voltage offset used with PBO).
- Leave the CPU's stock boost and C-states alone; "stock" is the vendor's validated configuration,
  not a downclock.

PBO and Curve Optimizer cannot be read from Linux, so confirm them at the UEFI screen. Confirm the
memory outcome from the OS:

```bash
sudo dmidecode -t memory | grep -E 'Speed:|Configured Memory Speed'
# Speed: 2133 MT/s and Configured Memory Speed: 2133 MT/s after DOCP is off
```

Four single-rank DIMMs at 3200 stress the memory controller. Losing the overclock costs a little
bandwidth; it removes the memory controller as a variable in a fault that is otherwise a CPU one.

## Step 4 — Test the memory (you, reboot into memtest)

`memtest86+` is installed and has a GRUB entry. It runs instead of the operating system and needs a
console.

1. Reboot and choose **Memory test (memtest86+)** in the GRUB menu.
2. Let it run at least four complete passes. Several hours is normal for 32 GiB.
3. A pass with **no errors** means the DIMMs are not the fault at stock; boot back into Ubuntu.
4. Any error means memory: reseat every DIMM, run the test again, then test one DIMM at a time and
   swap the pair. Replace the failing module.

A clean `memtest86+` pass tests the DRAM, not the CPU's cache. It does not exonerate the processor;
it removes the memory from the ladder.

## Step 5 — Replace the CPU if bank 5 returns at stock (you, RMA)

If a new `Machine Check: 0 Bank 5` appears after the firmware move and with everything at stock, the
fault is in the processor. `0x0108` on bank 5 is the failure AMD calls a cache-hierarchy error and the
one the community RMA threads name most often; the fix is a replacement, not a setting.

Check the purchase date against AMD's three-year warranty for a retail Ryzen 7 5800X before opening
the RMA. Keep the machine-check output and this page's table with the claim.

## Verify

A fix is a machine that stays up under the load that provoked the fault. Watch for 30 days:

```bash
uptime
sudo journalctl -k | grep 'Machine Check: 0 Bank 5'   # nothing new since the change
sudo ras-mc-ctl --errors                              # no new mce_record rows
```

`HostMachineCheck` fires on any new event. Success is 30 days of the nightly Plex window with no
bank-5 machine check and no reset. A machine that merely stops resetting because the load moved has
not been proved.

## Rollback

- **BIOS**: reflash the F16 file with Q-Flash. Keep F21d on the stick as well, so either direction is
  one flash.
- **Memory profile**: re-enable DOCP only after 30 clean days, and treat any new machine check after
  it as the answer — go back to 2133 and do not re-enable it.
- **CPU**: an RMA replaces the part; there is no setting to undo.

The CrowdSec agent guard ([PR #1775](https://github.com/vyrtualsynthese/homelab/pull/1775)) is the
reboot mitigation: it makes the node re-register after a reset. Keep it while this work is open; it
does not fix the fault and must not be read as one.
