#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_wheels.py PYLOCK.toml DIR: downloads what `uv pip compile --format pylock.toml` resolved,
in many ranges at once (a link that is slow per connection needs that), and checks every SHA-256.
Install from DIR afterwards with `pip install --no-index --find-links DIR ...`."""
import hashlib
import os
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

PART = 1 << 20


def usable(name):
    """A wheel for this machine (CPython, x86-64 glibc) or for any."""
    minor = sys.version_info.minor
    python, abi, platform = name[:-4].split("-")[-3:]
    cpython = any(p.startswith("cp3") and p[3:].isdigit() and int(p[3:]) <= minor for p in python.split("."))
    fits = python.startswith("py") or f"cp3{minor}" in python.split(".") or (cpython and "abi3" in abi)
    return (fits and abi in ("none", "abi3", f"cp3{minor}")
            and (platform == "any" or ("x86_64" in platform and "linux" in platform and "musl" not in platform)))


def curl(url, *more):
    return subprocess.run(["curl", "-sSfL", "--retry", "8", "--retry-all-errors", "--speed-limit", "1000",
                           "--speed-time", "20", *more, url], check=True, stdout=subprocess.PIPE).stdout


def main(lock, directory):
    os.makedirs(directory, exist_ok=True)
    with open(lock, "rb") as fh:
        packages = tomllib.load(fh)["packages"]
    chosen = []
    for p in packages:
        wheels = [w for w in p.get("wheels", []) if usable(unquote(urlsplit(w["url"]).path.rsplit("/", 1)[-1]))]
        chosen.append(wheels[-1] if wheels else p["sdist"])
    with ThreadPoolExecutor(48) as pool:
        files = []
        for f in chosen:
            path = os.path.join(directory, unquote(urlsplit(f["url"]).path.rsplit("/", 1)[-1]))
            size = f.get("size") or PART
            ranges = [(a, min(a + PART, size) - 1) for a in range(0, size, PART)] if f.get("size") else [None]
            parts = [pool.submit(curl, f["url"], *(("-r", f"{r[0]}-{r[1]}") if r else ())) for r in ranges]
            files.append((path, f["hashes"]["sha256"], parts))
        for path, wanted, parts in files:
            data = b"".join(p.result() for p in parts)
            if hashlib.sha256(data).hexdigest() != wanted:
                raise SystemExit(f"{path}: wrong SHA-256")
            with open(path, "wb") as out:
                out.write(data)
    print(f"{len(files)} files, {sum(os.path.getsize(p) for p, _, _ in files) >> 20} MB, every SHA-256 ok")


if __name__ == "__main__":
    main(*sys.argv[1:])
