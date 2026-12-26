# Set up the lab on a Linux host — Kali, Windows 11 and Ubuntu in libvirt

Two machines that may run hostile files and one to try desktop control on, on a network of their own, built without sudo by a user in the
groups `libvirt` and `kvm`. Only one step needs sudo: the host firewall (step 2). Everything is in
`scripts/lab/`. Power and snapshots: `docs/LIBVIRT.md`; the boundary: `docs/LAB-ISOLATION.md`.

| | address | system | labhand's name |
|---|---|---|---|
| this host | 10.77.0.1 | | |
| `lab-kali` | 10.77.0.10 | Kali, official QEMU image | `kali` |
| `lab-win11` | 10.77.0.11 | Windows 11 Pro, Secure Boot, TPM 2.0 | `windows` |
| `lab-ubuntu` | 10.77.0.12 | Ubuntu 26.04, GNOME Shell 50 on Wayland (section 7) | `ubuntu` |

Needs `virsh`, `qemu-img`, `xorriso`, `swtpm`, OVMF (`apt install libvirt-clients qemu-utils xorriso swtpm
ovmf`), Python 3.14 and about 60 GB of disk.

## 1. The network `lab`

```bash
python3 scripts/lab/lab_setup.py network
```

It defines two things:
- `lab-network.xml`: no `<forward>` (no route out), no DHCP, no DNS. The machines see each other, unlike
  `labhand-lab` in `docs/LAB-ISOLATION.md`, which separates them with `<port isolated='yes'/>`. **A sample
  in one machine can therefore attack the other**: revert both after a run.
- `lab-guest-filter.xml`: a libvirt filter on each machine's network card. It lets through SSH that the host
  opens and traffic between lab machines (no broadcast: this host would receive it), nothing else. libvirtd
  applies it, so it needs no sudo.

Run it again after a change to the filter (running machines get it at once) or when `lab` is stopped. It
refuses a network `lab` that is not the one in `lab-network.xml`.

## 2. The host firewall (sudo, once, by the human)

```bash
scripts/lab/lab-firewall.sh print                # read it first
scripts/lab/test-firewall.sh                     # tests the rules in throw-away namespaces, no sudo
sudo scripts/lab/lab-firewall.sh install
```

**What is not protected until it has run.** The libvirt filter has two layers. The first keeps no connection
state: a program with administrator rights in a lab machine that sends *from port 22* gets through it to TCP
ports 32768-60999 of this host's lab address. The second has state and stops that, but it works only while
the kernel module `br_netfilter` is loaded and `/proc/sys/net/bridge/bridge-nf-call-iptables` is 1 (libvirt sees
to both; Docker or an administrator can change them). Then only the host's own firewall (ufw, "deny
incoming") is left for those ports. Also, a machine whose network card has no `<filterref>` (one you add by
hand, or an edited definition) has no filter at all. So:
- before step 2: run no hostile files, and leave ufw on;
- after it: a lab machine can answer the host and start nothing, whatever the filter, the module or ufw do.

Neither step protects against a bug in QEMU, or in labhand's SSH client reading what a machine sends.

## 3. Kali

`lab_setup.py kali`, `ubuntu` and `windows` change nothing if the machine or one of its volumes exists already; they name
what is in the way. If a run fails before the machine starts, it deletes what it created: just run it again.

Download the QEMU image and check it. The key is *Kali Linux Archive Automatic Signing Key (2025)*,
fingerprint `827C 8569 F251 8CC6 77FE CA1A ED65 462E C8D5 E4C5`; compare it with the one on kali.org:

```bash
V=2026.4; B=https://kali.download/base-images/kali-$V
curl -fLO $B/SHA256SUMS -O $B/SHA256SUMS.gpg -O $B/kali-linux-$V-qemu-amd64.7z -O https://archive.kali.org/archive-key.asc
gpg --import archive-key.asc && gpg --verify SHA256SUMS.gpg SHA256SUMS      # "Good signature", this fingerprint
sha256sum -c --ignore-missing SHA256SUMS && 7z x kali-linux-$V-qemu-amd64.7z
python3 scripts/lab/lab_setup.py kali --image kali-linux-$V-qemu-amd64.qcow2
```

The image has no cloud-init and SSH is off. systemd (256 and newer) reads extra units from the machine's
SMBIOS strings, so the first boot runs `kali-setup.sh` from a small ISO without a keystroke. Meanwhile the
machine is on libvirt's NAT network `default`. Follow it, then close:

```bash
virsh -c qemu:///system net-dhcp-leases default                               # its address for now
ssh -i ~/lab-setup/labhand_ed25519 analyst@ADDRESS sudo tail -f /var/log/lab-setup.log   # ends with SETUP OK
ssh -i ~/lab-setup/labhand_ed25519 analyst@ADDRESS sudo systemctl poweroff
python3 scripts/lab/lab_setup.py finish --name lab-kali                       # onto `lab`, for good
```

## 4. Windows 11

```bash
python3 scripts/lab/fetch_payload.py ~/lab-setup/payload                      # drivers, SSH, Python, Frida, x64dbg
python3 scripts/lab/lab_setup.py windows --iso WINDOWS.iso --payload ~/lab-setup/payload
```

`--language` must be the ISO's language (default `en-GB`), `--edition` a name inside it. The machine is on
`lab` from its first second: all it installs is on the seed ISO, so it never sees the Internet. No product
key is given (`autounattend.xml.in` leaves it empty). When `C:\lab-setup.log` ends with `SETUP OK`:

```bash
ssh -i ~/lab-setup/labhand_ed25519 analyst@10.77.0.11 "type C:\lab-setup.log"
ssh -i ~/lab-setup/labhand_ed25519 analyst@10.77.0.11 "shutdown /s /t 0"
python3 scripts/lab/lab_setup.py finish --name lab-win11                      # also deletes the seed ISO in the pool
```

**The licence** is the owner's step: Settings > System > Activation > Change product key. Activation needs the
Internet for a moment (the install window, `docs/LAB-ISOLATION.md` section 4) or the phone. Take a new
snapshot afterwards.

## 5. labhand's configuration, snapshot, check

Copy the key to `.ssh_keys/labhand_ed25519` and write `.env` (both git-ignored): the addresses above,
`KALI_LIBVIRT_VM=lab-kali`, `KALI_PYTHON=/home/analyst/analysis-venv/bin/python3`, `WINDOWS_LIBVIRT_VM=lab-win11`,
`WINDOWS_PYTHON=C:\Users\analyst\AppData\Local\Programs\Python\Python314\python.exe`. Then, machines off:

```bash
python -c 'from labhand import utm
for h in "kali", "windows": print(utm.vm_snapshot("create", h, "clean").summary)'
python -c 'from labhand import utm
for h in "kali", "windows": print(utm.vm_start(h, disposable=True).summary)'
python scripts/lab/isolation_check.py --router ROUTER --host-lan THIS_HOST kali windows      # must end with PASS
```

`isolation_check.py` probes from inside each machine, with a default route set first and test ports open
on this host: host, home network, Internet, DNS, ping, IPv6, UDP broadcast, and connections from port 22
(step 2). `NO VERDICT` (exit code 2) means a target does not answer this host itself, for example an outdated
`THIS_HOST`; a probe of it would prove nothing.

`~/lab-setup` keeps the SSH key and the console passwords (`NAME.password`, for user `analyst` in
virt-manager). It must stay outside git; the scripts refuse a directory inside a checkout.

`linux_capa` needs the rules by a relative path (labhand quotes a `~`): `extra="-r ../capa-rules"`.

## 6. Connect it to Claude Code

With `pip install -e ".[mcp]"` done in the Python environment (README, "MCP server"):

```bash
claude mcp add --scope user labhand -e LABHAND_ENV=<checkout>/.env -- <python env>/bin/labhand-mcp
claude mcp get labhand      # must say Connected
```

A Claude Code session started before this does not have the tools; start a new one. With `--scope user` every
session on this machine lists them, so do not register labhand on a machine without a lab.

Unattended, a client that cannot ask a person is refused after the first machine output under the default policy
of a gateway such as Mast, while Mast's mode for a repository's own tests lets those tests run. Put the machines
back from outside (`utm.vm_stop(host)`, then `utm.vm_snapshot("restore", host, "clean")`).

## 7. Ubuntu with GNOME, for desktop control

A logged-in GNOME Wayland session where a program that drives a desktop is tried before it touches a real one.
Take Ubuntu's server cloud image and check it; the key is in the package `ubuntu-keyring`, fingerprint
`D2EB 4462 6FDD C30B 513D 5BB7 1A5D 6C4C 7DB8 7C81`:

```bash
B=https://cloud-images.ubuntu.com/releases/resolute/release; I=ubuntu-26.04-server-cloudimg-amd64.img
curl -fLO $B/SHA256SUMS -O $B/SHA256SUMS.gpg -O $B/$I
gpgv --keyring /usr/share/keyrings/ubuntu-cloudimage-keyring.gpg SHA256SUMS.gpg SHA256SUMS && sha256sum -c --ignore-missing SHA256SUMS
python3 scripts/lab/lab_setup.py ubuntu --image $I
```

Then as for Kali: `ubuntu-setup.sh` runs at the first boot, on the NAT network, and its log
`/var/log/lab-setup.log` ends with `SETUP OK`; power off; `lab_setup.py finish --name lab-ubuntu` puts it on `lab`.
In `.env`, add `ubuntu` at the end of `LABHAND_HOSTS` (the first name is the default host) and:

```bash
UBUNTU_HOST=10.77.0.12
UBUNTU_USER=analyst
UBUNTU_OS=linux
UBUNTU_PYTHON=/usr/bin/python3
UBUNTU_LIBVIRT_VM=lab-ubuntu
```

Start it once normally and look at it, stop it, then `utm.vm_snapshot("create", "ubuntu", "clean")`. It stays off
when nobody uses it. Check it alone with `isolation_check.py --router ROUTER --host-lan THIS_HOST ubuntu`.

What is in it:
- **The session:** user `analyst` logs in by itself; no lock, no sleep, no update messages; accessibility on;
  PipeWire (there is no sound card: it offers a dummy output). Graphics are drawn by the processor.
- **`lab-app gtk4|qt6|chromium|electron`** starts a test window in that session, also from SSH; `lab-app run COMMAND`
  starts anything else there. What the window got: `journalctl --user -u lab-app-gtk4`. The windows have the same
  parts (a button that counts, an entry, a check box, Vietnamese and CJK text). Source: `scripts/lab/ubuntu-apps/`.
- **Compilers:** gcc, Python with headers, `venv` and `pipx`, Rust 1.95.0 through Ubuntu's `rustup`.
- **`~/third-party`**, source only, never started; `SOURCES.txt` there says the same:

| project | commit | licence |
|---|---|---|
| [deskwright](https://github.com/tristanmuzzu/deskwright) v0.2.0b1 | `c34e3c216006d8cdac75e46da026fdecb43d4a11` | Apache-2.0 |
| [computer-use-linux](https://github.com/agent-sh/computer-use-linux) v0.7.77 | `ddfc02a4028f3c5fdf79bec2e3272bb9a3b44abc` | MIT |

  They build without the Internet; do it in a disposable session:

```bash
cd ~/third-party/computer-use-linux && cargo build --offline --locked
python3 -m venv --system-site-packages /tmp/v && /tmp/v/bin/pip install --no-index --find-links ~/third-party/wheels ~/third-party/deskwright
```

### Hardware input from the host

These reach the machine as its keyboard and its USB tablet, below the desktop: no program in the machine sends them, and
GNOME cannot tell them from a person. Run them on the host while the machine is on:

```bash
virsh -c qemu:///system send-key lab-ubuntu KEY_A                             # press and release A
virsh -c qemu:///system qemu-monitor-command lab-ubuntu '{"execute": "input-send-event", "arguments": {"events": [
  {"type": "abs", "data": {"axis": "x", "value": 16384}}, {"type": "abs", "data": {"axis": "y", "value": 16384}}]}}'
```

`send-key` takes several keys at once (`KEY_LEFTCTRL KEY_C`). The pointer's place is absolute: 0 to 32767 over the
whole screen, so 16384 is the middle. A click is `{"type": "btn", "data": {"button": "left", "down": true}}`, then
the same with `false`. libvirt marks a machine that got a monitor command as "tainted" until it stops: only a note in its log.
This machine is defined without QEMU's VMware mouse (`vmport`): with it, the pointer arrives through that mouse
and not through the tablet (measured).
See what arrives: `sudo libinput debug-events` in the machine.

## Measured (2026-12-25; Ubuntu 26.04; Kali 2026.4, Windows 11 build 26300)

| | Kali | Windows 11 |
|---|---|---|
| RAM / CPUs given | 8 GiB / 4 | 12 GiB / 6 |
| RAM the host really uses, idle | 2.4 GiB | 12 GiB |
| disk: size / used on the host after setup | 79 / 19 GiB | 120 / 11 GiB |
| from nothing to `SETUP OK`, unattended | 10 min (7 of them one large download) | 12 min |
| start until SSH answers | 13-16 s | 18-33 s |
| `vm_revert` (stop, fresh disposable session) | 14-18 s | 19-40 s |
| clean stop | 2 s | 16-22 s |
| snapshot create / restore | 0.2 s / 0.5 s | 0.2 s / 0.4 s |

Passed on both, through labhand: exec, 3 MB up and down with the same SHA-256, a screenshot, a file written
in a session gone after `vm_revert`, and one written in a normal session gone after restoring `clean`.
`isolation_check.py`: PASS from inside both, before the host firewall of step 2 was installed. The filter's
second layer alone, without its first, stopped a ping that ufw lets in. Of 200 UDP broadcasts to 10.77.0.255
from each machine, none reached this host's side of the bridge (all did before the filter named that
address). **Not measured:** the firewall of step 2 on the real host (only `test-firewall.sh`), and Windows
after activation.

**Ubuntu** (2026-12-26; cloud image of 2026-12-12, GNOME Shell 50.1, on a busy host): from nothing to `SETUP OK` 9 min,
unattended; start until SSH answers 11-12 s; stop 5 s or less; `vm_revert` 17 s; 7.5 GiB used of the 40 GiB disk; 1 GiB of its
8 GiB used by the idle session. Passed through labhand: a Wayland session, the four test windows on screen and in the
accessibility tree, a file gone after restoring `clean` and after `vm_revert`. `isolation_check.py`: PASS for this machine
alone (Kali and Windows were not probed from it). A key and a pointer move from the host arrived through the
kernel's keyboard and USB tablet and in the GTK window. Both projects in `~/third-party` were built without the
Internet, in the first of two builds of the machine (Rust: 84 s). `kali-setup.sh` now takes shared functions from
`lab-common.sh`; the moved text is unchanged, but **Kali was not built again** since.
