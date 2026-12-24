# Runs inside the new Windows machine at its first logon, as administrator, from the seed ISO
# (lab_setup.py windows). Needs no network: everything it installs is on the seed ISO.
# Result: fixed address on `lab` without gateway and DNS, SSH with labhand's key only, Python with
# Frida, x64dbg, a desktop that logs in by itself and never locks. Log: C:\lab-setup.log; its last
# line is "SETUP OK" or "SETUP FAILED ...".
$ErrorActionPreference = 'Stop'
$seed = $PSScriptRoot
$cfg = Get-Content "$seed\config.json" -Raw | ConvertFrom-Json      # user, password, address, prefix, host
$log = 'C:\lab-setup.log'
$failed = @()
function Step($name, [scriptblock]$do) {
    "== $(Get-Date -Format T) $name" | Add-Content $log
    try { & $do *>&1 | Out-String -Width 200 | Add-Content $log }
    catch { "!! failed: $name : $_" | Add-Content $log; $script:failed += $name }
}
function Run($exe, $arguments) {
    $p = Start-Process $exe $arguments -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { throw "$exe $arguments : exit code $($p.ExitCode)" }
}
$homeDir = "C:\Users\$($cfg.user)"

Step 'drivers' { pnputil /add-driver "$seed\drivers\*.inf" /subdirs /install }
Step 'network' {
    $if = $null
    foreach ($n in 1..30) { $if = Get-NetAdapter -Physical | Select-Object -First 1; if ($if) { break }; Start-Sleep 1 }
    Set-NetIPInterface -InterfaceIndex $if.ifIndex -AddressFamily IPv4 -Dhcp Disabled
    Get-NetIPAddress -InterfaceIndex $if.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Remove-NetIPAddress -Confirm:$false
    New-NetIPAddress -InterfaceIndex $if.ifIndex -IPAddress $cfg.address -PrefixLength $cfg.prefix | Out-Null
    Disable-NetAdapterBinding -Name $if.Name -ComponentID ms_tcpip6
    # an unknown network without gateway is always "public"; SSH and ping are let in there too
    New-NetFirewallRule -Name lab-ssh -DisplayName 'Lab: SSH' -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow -Profile Any | Out-Null
    New-NetFirewallRule -Name lab-ping -DisplayName 'Lab: ping' -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -Action Allow -Profile Any | Out-Null
}
Step 'ssh' {
    foreach ($f in 'openssh.msi', 'python.exe') {
        $s = Get-AuthenticodeSignature "$seed\$f"
        "$f signature: $($s.Status), $($s.SignerCertificate.Subject)"
        if ($s.Status -ne 'Valid') { throw "$f is not validly signed" }
    }
    Run msiexec "/i `"$seed\openssh.msi`" /qn /norestart ADDLOCAL=Server"
    New-Item -ItemType Directory -Force C:\ProgramData\ssh | Out-Null
    $keys = 'C:\ProgramData\ssh\administrators_authorized_keys'
    Copy-Item "$seed\authorized_keys" $keys -Force
    icacls $keys /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F'
    Set-Service sshd -StartupType Automatic
    Start-Service sshd                              # the first start writes sshd_config
    $conf = 'C:\ProgramData\ssh\sshd_config'
    # labhand copies files over SFTP; the server-only install does not put sftp-server.exe on the PATH
    $sftp = 'Subsystem sftp "C:/Program Files/OpenSSH/sftp-server.exe"'
    $old = (Get-Content $conf) -replace '^Subsystem\s+sftp\s.*', $sftp
    # first match wins, so in front of everything else
    Set-Content $conf (@('PasswordAuthentication no', 'KbdInteractiveAuthentication no') + $old)
    Restart-Service sshd
}
Step 'desktop' {
    $w = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Set-ItemProperty $w AutoAdminLogon '1'
    Set-ItemProperty $w DefaultUserName $cfg.user
    Set-ItemProperty $w DefaultPassword $cfg.password
    Remove-ItemProperty $w AutoLogonCount -ErrorAction SilentlyContinue
    Set-LocalUser $cfg.user -PasswordNeverExpires $true
    foreach ($t in 'monitor', 'standby', 'disk') { powercfg /change "$t-timeout-ac" 0 }
    powercfg /hibernate off                         # also no "fast startup": a shutdown is a full one
    New-Item -Force 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization' | Out-Null
    Set-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization' NoLockScreen 1 -Type DWord
    New-Item -ItemType Directory -Force "$homeDir\samples" | Out-Null
}
Step 'python' {
    Run "$seed\python.exe" '/quiet InstallAllUsers=0 PrependPath=1 Include_test=0'
    $py = Get-ChildItem "$homeDir\AppData\Local\Programs\Python\Python3*\python.exe" | Select-Object -First 1
    # through cmd: PowerShell would take a pip warning on stderr for an error
    cmd /c "`"$($py.FullName)`" -m pip install --no-index --find-links $seed\wheels frida frida-tools pillow pefile 2>&1"
    if ($LASTEXITCODE) { throw "pip: $LASTEXITCODE" }
}
Step 'x64dbg' { Expand-Archive "$seed\x64dbg.zip" C:\tools\x64dbg -Force }
Step 'state' {
    "Secure Boot: $(Confirm-SecureBootUEFI)"
    Get-Tpm | Select-Object TpmPresent, TpmReady
    manage-bde -status C:
    Get-PnpDevice -PresentOnly | Where-Object Status -ne OK | Select-Object Status, Class, FriendlyName
    Get-NetIPConfiguration
}
$end = if ($failed) { "SETUP FAILED: $($failed -join ', ')" } else { 'SETUP OK' }
$end | Add-Content $log
