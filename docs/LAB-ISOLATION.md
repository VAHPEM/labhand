# Lab isolation — the boundary of the free-action lab

The lab VMs are a **free-action malware-analysis lab**: on them a worker may turn off
Windows Defender, add AV exclusions, change the firewall, registry, services, ACLs or
accounts, and run as root. `labhand.safety` no longer filters any of that; it refuses
only three commands that wreck a VM's disk (recursive delete of `/`, `mkfs` /
`diskpart`, `format X:`).

So what keeps a sample inside the lab is the **network and sharing setup of the VMs in
UTM**. That setup is the human's to apply, in the UTM GUI. This page records what was
measured and what to change; labhand changes nothing here.

Lab VMs in **libvirt** on a Linux host: see "libvirt / KVM on a Linux host" at the end.

## Measured state (2026-11-14)

Host: macOS 15.5 (24F74), UTM 4.7.4. Read from each VM's `config.plist` (read-only)
under `~/Library/Containers/com.utmapp.UTM/Data/Documents/<VM>.utm/`, and from inside
the guests through labhand.

| | Kali Linux | Windows |
|---|---|---|
| backend | QEMU (aarch64, `virt`) | QEMU (aarch64, `virt`, TPM) |
| NIC | 1 × virtio-net-pci | 1 × virtio-net-pci |
| network mode | **Shared** (vmnet NAT) | **Shared** (vmnet NAT) |
| `IsolateFromHost` | false | false |
| port forwards | none | none |
| clipboard sharing | **on** | **on** |
| directory sharing | **WebDAV, read-write** | **WebDAV, read-write** (WebClient service running) |
| USB sharing | off | off |
| guest agent | spice-vdagent running | vdservice running |
| guest address | 192.168.64.0/24, gateway + DNS 192.168.64.1 (the Mac, `bridge100`) | same subnet, same gateway + DNS |

Reachability measured from inside each guest:

| from the guest to … | Kali | Windows |
|---|---|---|
| the Internet (`https://example.com`, ICMP 1.1.1.1, DNS) | **reachable** | **reachable** |
| the Mac at 192.168.64.1, TCP 22 / 445 / 5000 / 7000 | **open** | **open** |
| the Mac's own LAN gateway (172.20.10.1) | **reachable** | **reachable** |
| the other VM | reachable | reachable |

Inside Windows at the time: Defender `RealTimeProtectionEnabled=True`, `AMServiceEnabled=True`
(WinDefend service RUNNING); Windows Firewall, current (Public) profile: **OFF**.

**What this means:** with today's setup a sample that runs in either VM can reach the
Internet (C2, downloads, spreading), the Mac's own services (SSH, SMB file sharing,
AirPlay/Control Center on 5000/7000), the rest of the Mac's LAN, and a writable folder
on the Mac through the WebDAV share; it can also read and write the Mac's clipboard.
Before running real malware with security settings turned off, this must change.

## What labhand needs from the network

Only one direction: **the Mac opens SSH to each VM** (`KALI_HOST`, `WIN_HOST` in
`.env`). labhand needs no guest-to-Mac, guest-to-Internet or VM-to-VM traffic.
Installing tools in a guest does need the Internet; do that in a separate window (see
below), never while a sample is in the VM.

## Target configuration (apply in UTM, each VM, VM shut down)

1. **Network → Network Mode: Host Only.** No NAT to the Internet or the LAN; the Mac can
   still reach the guest. Leave *Isolate Guest from Host* **off**: it would cut the
   Mac's SSH to the guest too, and labhand with it. The host-only subnet differs from
   the shared one, so the guests get new addresses: read them inside each guest and
   update `KALI_HOST` / `WIN_HOST` in `.env`.
2. **Sharing → Clipboard Sharing: off.**
3. **Sharing → Directory Sharing: none** (or at least read-only). Move files with
   labhand's `upload_file` / `download_file` instead: they go over SSH and only when the
   Mac asks; a downloaded file lands outside any git checkout (`~/labhand-downloads/`),
   mode 0600, and is never executed.
4. **Input → USB Sharing:** keep off.
5. **No port forwards** (none today; keep it so).

Host Only still lets a guest open connections **to the Mac** on the host-only bridge.
To close that too, filter guest-initiated traffic on the Mac. A sketch for macOS `pf`
(the human decides and applies it; `bridgeNNN` is the host-only bridge, check with
`ifconfig` while the VMs run):

```
# /etc/pf.anchors/labhand  — load with: sudo pfctl -a labhand -f /etc/pf.anchors/labhand
lab_if = "bridge101"                   # the host-only bridge, check with ifconfig
pass  out quick on $lab_if proto tcp to port 22 keep state   # Mac -> guest SSH (labhand)
pass  in  quick on $lab_if proto udp from any port 68 to any port 67   # guest DHCP
block in  quick on $lab_if                                  # any guest-initiated packet
```

Alternatively turn off the services the guests can reach today (System Settings →
General → Sharing: Remote Login = SSH 22, File Sharing = SMB 445, AirPlay Receiver =
5000/7000) while samples run.

## Updating tools (Internet needed)

Switch the VM to **Shared** only for an update session, with no sample inside (best:
right after reverting to a clean snapshot), then switch back to **Host Only** and
check again before the next sample.

## Clean shutdown of a linux guest (labhand.utm)

`labhand.utm.vm_stop(how="request")` / `vm_revert` shut a VM down cleanly by asking the
guest over SSH; they never force-power-off a session they did not start as disposable.
Windows accepts `shutdown /s /t 0` from the SSH user. A linux guest needs a sudo rule
for the SSH user, because UTM's ACPI power button is not enough: on the Kali VM
xfce4-power-manager holds the power-key inhibitor and only shows a dialog, and polkit
answers `CanPowerOff = challenge`. labhand always calls `sudo -n`, so a missing rule
fails at once instead of waiting for a password.

The rule, as installed on the Kali VM on 2026-11-15 (replace `<you>` with your SSH user):

```
# /etc/sudoers.d/labhand-power   (root:root, mode 0440)
<you> ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot, /usr/sbin/poweroff, /usr/sbin/reboot
```

Install it with a syntax check first, so a typo cannot lock you out of sudo:

```bash
printf '%s\n' "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot, /usr/sbin/poweroff, /usr/sbin/reboot" > /tmp/labhand-power   # run as the SSH user
sudo visudo -cf /tmp/labhand-power                 # must say "parsed OK"
sudo install -o root -g root -m 0440 /tmp/labhand-power /etc/sudoers.d/labhand-power
sudo -n -l /usr/bin/systemctl poweroff             # as the SSH user: prints the command, rc 0
```

Measured after installing it: a clean `vm_stop(host="kali", how="request")` takes ~9 s.
(The first version named the wrong user and `sudo -n` kept answering "a password is
required" - check with `sudo -n -l` before relying on it.)

## Check after applying

Run these through labhand (or in the guest's console). Each line must report the
blocked state:

```bash
# Kali
curl -sS -m 8 -o /dev/null -w '%{http_code}\n' https://example.com   # must FAIL
ping -c1 -W3 1.1.1.1                                                # must FAIL
for p in 22 445 5000 7000; do timeout 3 bash -c "</dev/tcp/<mac-host-only-ip>/$p" && echo "$p OPEN"; done   # no OPEN (with pf)
```

```powershell
# Windows
Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 https://example.com   # must FAIL
Test-Connection 1.1.1.1 -Count 1 -Quiet                                 # False
```

And from the Mac, labhand must still work: `shell.run_cmd("echo ok", host="kali")` and
`host="windows"` both return ok.

# libvirt / KVM on a Linux host

Everything above is about UTM on a Mac. This part is the same boundary for lab VMs that run in
libvirt (`docs/LIBVIRT.md`). `docs/LAB-SETUP.md` builds such a lab with scripts (its network is called `lab`
and lets lab machines see each other). The human applies what is below; labhand changes no network. The host here is
Ubuntu 26.04 with ufw active and `firewall_backend = "iptables"` in `/etc/libvirt/network.conf`.

**Goal.** Only the host opens connections, and only to the guest (SSH). A guest reaches neither the
host, nor the home network, nor the Internet, nor another guest.

## 1. The lab network: no forwarding, no DHCP, no DNS

`lab.xml` (any free private subnet will do):

```xml
<network>
  <name>labhand-lab</name>
  <bridge name='virbr-lab' stp='on' delay='0'/>
  <port isolated='yes'/>
  <dns enable='no'/>
  <ip address='10.77.0.1' netmask='255.255.255.0'/>
</network>
```

```bash
virsh -c qemu:///system net-define lab.xml
virsh -c qemu:///system net-autostart labhand-lab
virsh -c qemu:///system net-start labhand-lab
```

- No `<forward>` element: an isolated network.
- `<port isolated='yes'/>`: guests on the bridge cannot talk to each other.
- No DHCP and no DNS: nothing of libvirt's listens for the guest on the host. Give each guest a fixed
  address (`10.77.0.10/24`, `10.77.0.11/24`, ...), **no gateway and no DNS server**, and put that
  address in `<NAME>_HOST`.

## 2. The host firewall: drop what a guest starts

An isolated network alone still lets a guest open connections **to the host**. ufw's default (deny
incoming) stops most of that, but not all: an existing `ufw allow 22/tcp` holds on the lab bridge too,
and ufw's `before.rules` normally accept ping and mDNS from anywhere. ufw also does not filter ports
that Docker publishes. So use one small nftables table of its own, which runs before all of them.
`/etc/lab-guests.nft`:

```
#!/usr/sbin/nft -f
# Drops what lab guests start. A table of its own: ufw, libvirt and Docker do not touch it.
table inet labhand
delete table inet labhand
table inet labhand {
    chain guests {
        type filter hook prerouting priority mangle; policy accept;
        iifname "virbr-lab"  jump lab
        iifname "virbr-inst" jump install
    }
    chain lab {
        ct state established accept          # replies to what the host opened (SSH)
        counter drop                         # anything a guest starts: host, LAN, Internet, IPv6
    }
    chain install {
        ct state established accept
        fib daddr type { local, broadcast } udp dport 67 accept    # DHCP and DNS of the install network
        fib daddr type local meta l4proto { tcp, udp } th dport 53 accept
        fib daddr type local counter drop    # nothing else on the host
        meta nfproto ipv6 counter drop
        ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16, 224.0.0.0/3 } counter drop
    }
}
```

`/etc/systemd/system/labhand-nft.service` loads it before any guest can start:

```ini
[Unit]
Description=Lab guests may not start connections
DefaultDependencies=no
Wants=network-pre.target
Before=network-pre.target libvirtd.service libvirtd.socket virtqemud.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/lab-guests.nft

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now labhand-nft.service
sudo nft list table inet labhand          # must print the table; its counters show what was dropped
```

Do **not** put the table in `/etc/nftables.conf`: that file normally starts with `flush ruleset`, which
also deletes the ufw, libvirt and Docker rules.

Measured 2026-12-24 with exactly this table in throw-away network namespaces (bridges of the same
names, no VM), TCP:

| from -> to | without the table | with it |
|---|---|---|
| lab guest -> host, LAN, Internet | open | **blocked** |
| host -> lab guest, SSH | open | open |
| install guest -> host (both its addresses), LAN | open | **blocked** |
| install guest -> host DNS (53), Internet | open | open |

UDP, same method: an install guest gets its address by DHCP (dnsmasq on the host side), and its packets to
port 67 of a LAN machine are **blocked**.

Not measured there: ping, IPv6, ufw, Docker, the systemd unit and a real guest. Section 5
measures a real guest.

## 3. The VM: no shared folder, clipboard or USB

```bash
virsh -c qemu:///system dumpxml --inactive win11 | grep -nE '<(filesystem|redirdev|hostdev|vsock|channel|graphics|shmem|interface|source network|source bridge|qemu:commandline)'
virsh -c qemu:///system domiflist win11 --inactive       # exactly one NIC: Type network, Source labhand-lab
```

Allowed in the first output: one `<interface type='network'>` with its `<source network='labhand-lab'/>`,
and one `<graphics type='vnc'>` that listens on `127.0.0.1`. Remove the rest with `virsh edit` while the
VM is off:

- A second NIC, or one of another type. `<interface type='direct'>` (macvtap) sits directly on the home
  network, and `type='user'` reaches the Internet through a process on the host. The table in section 2
  sees neither: their packets do not come in on `virbr-lab`.
- `<qemu:commandline>` = raw QEMU options, which can add a NIC or a drive that these checks do not show.
- `<vsock>` = a socket between guest and host that uses no network card: the firewall does not see it, and
  `domiflist` does not list it.
- `<filesystem>` = a shared folder (virtiofs / 9p). Use `upload_file` / `download_file` instead.
- `<redirdev>` = USB redirection, `<hostdev>` = a host device given to the guest.
- `<channel type='spicevmc'>` / `<channel type='qemu-vdagent'>` = the clipboard. Prefer VNC to SPICE.
- `<channel>` named `org.qemu.guest_agent.0`: not needed; labhand asks for a shutdown over SSH.

## 4. Install window: open the Internet, then close it

The window uses a second NIC that exists only in the **running** VM (`--live`). It is never written to
the saved definition, so powering off removes it. `install.xml`, defined once, never autostarted:

```xml
<network>
  <name>labhand-install</name>
  <forward mode='nat'/>
  <bridge name='virbr-inst' stp='on' delay='0'/>
  <port isolated='yes'/>
  <ip address='10.78.0.1' netmask='255.255.255.0'>
    <dhcp><range start='10.78.0.10' end='10.78.0.99'/></dhcp>
  </ip>
</network>
```

**Open** (only on a clean VM: no sample has run since the last good snapshot or install):

```bash
virsh -c qemu:///system net-define install.xml                    # the first time only
python -c 'from labhand import utm; print(utm.vm_start("windows").summary)'   # a NORMAL session: installs must stay
virsh -c qemu:///system net-start labhand-install
virsh -c qemu:///system attach-interface --domain win11 --type network --source labhand-install --model e1000e --live
```

The guest gets an address, gateway and DNS server by DHCP on the new NIC. The table in section 2 still
keeps it off the host and off the home network.

**Close**, in this order:

```bash
virsh -c qemu:///system net-destroy labhand-install               # the Internet is gone from here on
python -c 'from labhand import utm; print(utm.vm_stop("windows").summary)'    # the extra NIC goes with the session
virsh -c qemu:///system net-list                                  # labhand-lab only
virsh -c qemu:///system domiflist win11 --inactive                # one NIC, on labhand-lab
```

(`net-destroy` only stops the network; its definition stays.) Then take a snapshot, and run section 5
before the next sample.

## 5. Measure it from inside a guest

A connection can also fail because nothing listens there or the guest has no route. Remove both excuses
first. On the **host**, open a test port and check that both targets answer:

```bash
ROUTER=192.0.2.1        # your home router's address
python3 -m http.server 8000 --bind 10.77.0.1 --directory "$(mktemp -d)" &     # stop it afterwards: kill %1
curl -sS -m 5 -o /dev/null http://10.77.0.1:8000 && echo "host port OPEN from the host"       # must say OPEN
timeout 3 bash -c "</dev/tcp/$ROUTER/80" && echo "router OPEN from the host"                  # must say OPEN
```

In the **Kali** guest, as root. Every line of the first part must say `blocked`:

```bash
ROUTER=192.0.2.1; HOSTLAN=192.0.2.2; OTHER=10.77.0.11       # router, the host's LAN address, another lab VM (running)
ip route replace default via 10.77.0.1                      # what a sample with root could do
t() { timeout 4 bash -c "</dev/tcp/$1/$2" 2>/dev/null && echo "$1:$2 OPEN" || echo "$1:$2 blocked"; }
t 10.77.0.1 8000; t 10.77.0.1 22; t $HOSTLAN 22             # the host
t $ROUTER 80                                                # the home network
t 1.1.1.1 443                                               # the Internet
t $OTHER 22                                                 # another guest
ping -c1 -W3 10.77.0.1 >/dev/null && echo "ping OPEN" || echo "ping blocked"
timeout 5 getent hosts example.com >/dev/null && echo "DNS OPEN" || echo "DNS blocked"

ip route del default
ip -6 route show default                                    # prints nothing
findmnt -t virtiofs,9p,fuse.davfs2 || echo "no shared folder"
ls /dev/virtio-ports/ 2>/dev/null || echo "no agent channel"
```

In the **Windows** guest, administrator PowerShell. Every line of the first part must say `False`:

```powershell
$router = '192.0.2.1'; $hostlan = '192.0.2.2'; $other = '10.77.0.10'
route add 0.0.0.0 mask 0.0.0.0 10.77.0.1
$targets = @(@('10.77.0.1',8000), @('10.77.0.1',22), @($hostlan,22), @($router,80), @('1.1.1.1',443), @($other,22))
foreach ($t in $targets) {
  $c = New-Object Net.Sockets.TcpClient
  try { $ok = $c.ConnectAsync($t[0], $t[1]).Wait(4000) } catch { $ok = $false }
  "$($t[0]):$($t[1]) $ok"
}
Test-Connection 10.77.0.1 -Count 1 -Quiet
[bool](Resolve-DnsName example.com -QuickTimeout -ErrorAction SilentlyContinue)

route delete 0.0.0.0 mask 0.0.0.0 10.77.0.1
Get-PSDrive -PSProvider FileSystem                                          # local disks only
Get-Service *spice*, vdservice, VirtioFsSvc -ErrorAction SilentlyContinue   # nothing
Get-PnpDevice -Class USB -PresentOnly                                       # only the VM's own controllers / tablet
```

Clipboard: copy a word on the host and paste it in the guest's console, then the other way round; both
must give nothing. On the **host**, the drop counter must have grown and labhand must still work:

```bash
sudo nft list chain inet labhand lab                        # "counter packets N" with N > 0
python -c 'from labhand import shell; print(shell.run_cmd("echo ok", host="windows").summary)'
```
