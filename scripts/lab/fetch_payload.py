#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Collects what the unattended Windows setup installs, so that the machine itself needs no Internet:

    fetch_payload.py DIR        ->  DIR/{drivers/,wheels/,python.exe,openssh.msi,x64dbg.zip}

Every download has a pinned SHA-256; a file already in DIR with the right one is not fetched again.
The virtio driver RPM is CentOS Stream's (drivers signed for Secure Boot). Its hash was taken from the
repository's primary.xml, whose repomd.xml is signed by the CentOS Official Signing Key
99DB 70FA E1D7 CE22 7FB6 4882 05B5 55B3 8483 C65D. For a newer version, change the entry and the hash.
Python 3.14 or newer (zstd). The wheels come from PyPI by pip (needs pip for this Python).
"""
import hashlib
import io
import os
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

FILES = {
    "virtio-win.rpm": ("https://mirror.stream.centos.org/10-stream/AppStream/x86_64/os/Packages/"
                       "virtio-win-1.9.45-1.el10.noarch.rpm",
                       "a96af8bd1295a717155398b23f48918fd981d10a7ff67b12f6804d6bb998f1f5"),
    "python.exe": ("https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe",
                   "6151191bc5710e215e92edd214056313415330105e563c8028b78054539dabae"),
    "openssh.msi": ("https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/"
                    "OpenSSH-Win64-v10.4.0.0.msi",
                    "788d8643464a01eb63640a2fd746f9ed23d106b5a901a35f88dc8cd40e446ac9"),
    "x64dbg.zip": ("https://github.com/x64dbg/x64dbg/releases/download/2026.05.27/snapshot_2026-05-27_12-11.zip",
                   "d41966dfc5b435a372798245300ca0ab7bb8e48bdbf48512c6fb20fcca427697"),
}
DRIVERS = ("viostor", "netkvm", "viorng")       # disk, network card, random numbers
WHEELS = ("frida", "frida-tools", "pillow", "pefile")


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def fetch(directory, name):
    url, wanted = FILES[name]
    path = os.path.join(directory, name)
    if not os.path.exists(path) or sha256(path) != wanted:
        urllib.request.urlretrieve(url, path + ".part")
        got = sha256(path + ".part")
        if got != wanted:
            raise SystemExit(f"{name}: SHA-256 {got}, wanted {wanted}; kept as {path}.part")
        os.replace(path + ".part", path)
    print(f"{name}: SHA-256 ok")


def cpio_files(stream):
    """(name, data) of every regular file in a "newc" cpio archive. Of files that are hard links to
    each other, only the last one carries the data (rpm packs the drivers this way)."""
    waiting = {}
    def padded(size):
        data = stream.read(size)
        stream.read(-size % 4)
        return data
    while True:
        head = stream.read(110)
        if head[:6] not in (b"070701", b"070702"):
            raise ValueError("not a newc cpio archive")
        field = [int(head[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
        inode, mode, links, size, name_size = field[0], field[1], field[4], field[6], field[11]
        name = stream.read(name_size)[:-1].decode()
        stream.read(-(110 + name_size) % 4)
        if name == "TRAILER!!!":
            return
        data = padded(size)
        if mode & 0o170000 != 0o100000:
            continue
        if links > 1 and not size:
            waiting.setdefault(inode, []).append(name)
            continue
        for linked in waiting.pop(inode, []) if links > 1 else []:
            yield linked, data
        yield name, data


def extract_drivers(rpm, target):
    """The Windows 11 x64 drivers of the RPM as target/<driver>/<file>."""
    from compression import zstd
    with open(rpm, "rb") as fh:
        raw = fh.read()
    start = raw.index(b"\x28\xb5\x2f\xfd")      # the payload: one zstd stream after the headers
    count = 0
    with zstd.open(io.BytesIO(raw[start:])) as stream:
        for name, data in cpio_files(stream):
            parts = name.lower().split("/")
            if "w11" in parts and "amd64" in parts and "by-driver" in parts:
                driver = parts[parts.index("by-driver") + 1]
                if driver in DRIVERS and not name.lower().endswith(".pdb"):
                    os.makedirs(os.path.join(target, driver), exist_ok=True)
                    with open(os.path.join(target, driver, os.path.basename(name)), "wb") as out:
                        out.write(data)
                    count += 1
    missing = [d for d in DRIVERS if not os.path.isdir(os.path.join(target, d))
               or not all(e.stat().st_size for e in os.scandir(os.path.join(target, d)))]
    if missing:
        raise SystemExit(f"missing or empty in {rpm}: {', '.join(missing)}")
    print(f"drivers: {count} files")


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    directory = os.path.abspath(sys.argv[1])
    os.makedirs(directory, exist_ok=True)
    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda name: fetch(directory, name), FILES))
    extract_drivers(os.path.join(directory, "virtio-win.rpm"), os.path.join(directory, "drivers"))
    subprocess.run([sys.executable, "-m", "pip", "-q", "download", "--only-binary=:all:", "--platform", "win_amd64",
                    "--python-version", "3.14", "--implementation", "cp", "--abi", "cp314", "--abi", "abi3",
                    "--abi", "none", "-d", os.path.join(directory, "wheels"), *WHEELS], check=True)
    print("wheels: ok")


if __name__ == "__main__":
    main()
