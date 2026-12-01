#!/usr/bin/env python3
"""Fetch Procursus/roothide iphoneos-arm64e .deb dependencies into a cross-build sysroot."""

import lzma
import os
import re
import shutil
import subprocess
import sys
import urllib.request

REPO_BASE = "https://stripe.owngoal.dev"
PACKAGES_URL = f"{REPO_BASE}/dists/1900/main/binary-iphoneos-arm64e/Packages.xz"

WANTED_PACKAGES = [
    "roothide",
    "libiosexec1",
    "libiosexec-dev",
    "libintl8",
    "libintl-dev",
    "libcrypt2",
    "libcrypt-dev",
    "libssl3",
    "libssl-dev",
    "libffi8",
    "libffi-dev",
    "libsqlite3-1",
    "libsqlite3-dev",
    "liblzma5",
    "liblzma-dev",
    "libreadline8",
    "libreadline-dev",
    "libncursesw6",
    "libncurses-dev",
    "libgdbm6",
    "libgdbm-dev",
    "libuuid16",
    "libuuid-dev",
    "libz-ng2",
    "libz-ng-dev",
    "libzstd1",
    "libzstd-dev",
]


def parse_version_key(ver: str):
    parts = re.split(r"([0-9]+)", ver)
    out = []
    for p in parts:
        if not p:
            continue
        out.append((0, int(p)) if p.isdigit() else (1, p))
    return out


def fetch_packages_map():
    print(f"Downloading {PACKAGES_URL} ...")
    req = urllib.request.Request(PACKAGES_URL, headers={"User-Agent": "apt/2.6"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = lzma.decompress(resp.read()).decode("utf-8", errors="replace")

    best = {}
    for block in raw.split("\n\n"):
        pkg_m = re.search(r"^Package:\s*(\S+)", block, re.M)
        ver_m = re.search(r"^Version:\s*(\S+)", block, re.M)
        fn_m = re.search(r"^Filename:\s*(\S+)", block, re.M)
        if not (pkg_m and ver_m and fn_m):
            continue
        pkg = pkg_m.group(1)
        if pkg not in WANTED_PACKAGES:
            continue
        ver = ver_m.group(1)
        fn = fn_m.group(1)
        prev = best.get(pkg)
        if prev is None or parse_version_key(ver) > parse_version_key(prev[0]):
            best[pkg] = (ver, fn)
    return best


def main():
    if len(sys.argv) < 2:
        print("Usage: fetch_sysroot.py <sysroot_dir>", file=sys.stderr)
        sys.exit(1)
    sysroot = os.path.abspath(sys.argv[1])
    dl_dir = sysroot + "-debs"
    shutil.rmtree(sysroot, ignore_errors=True)
    os.makedirs(sysroot, exist_ok=True)
    os.makedirs(dl_dir, exist_ok=True)

    pkgs = fetch_packages_map()
    missing = [p for p in WANTED_PACKAGES if p not in pkgs]
    if missing:
        print("Warning: packages not found in index:", missing)

    for pkg in WANTED_PACKAGES:
        if pkg not in pkgs:
            continue
        ver, rel_path = pkgs[pkg]
        deb_name = os.path.basename(rel_path)
        deb_path = os.path.join(dl_dir, deb_name)
        url = f"{REPO_BASE}/{rel_path}"
        if not os.path.exists(deb_path):
            print(f"Fetching {pkg} ({ver})...")
            req = urllib.request.Request(url, headers={"User-Agent": "apt/2.6"})
            with urllib.request.urlopen(req, timeout=60) as r, open(deb_path, "wb") as f:
                shutil.copyfileobj(r, f)
        subprocess.run(["dpkg-deb", "-x", deb_path, sysroot], check=True)

    # Create convenience compat symlinks / pkgconfig fixes in sysroot if needed
    inc_dir = os.path.join(sysroot, "usr", "include")
    lib_dir = os.path.join(sysroot, "usr", "lib")

    # Expose ncursesw headers directly if code includes <ncurses.h> / <curses.h>
    ncursesw = os.path.join(inc_dir, "ncursesw")
    if os.path.isdir(ncursesw):
        for h in os.listdir(ncursesw):
            dst = os.path.join(inc_dir, h)
            if not os.path.exists(dst):
                os.symlink(os.path.join("ncursesw", h), dst)

    # Rewrite pkg-config prefix paths to point into sysroot for cross-compilation
    pc_dirs = [
        os.path.join(lib_dir, "pkgconfig"),
        os.path.join(sysroot, "usr", "share", "pkgconfig"),
    ]
    for pc_dir in pc_dirs:
        if not os.path.isdir(pc_dir):
            continue
        for fname in os.listdir(pc_dir):
            if not fname.endswith(".pc"):
                continue
            p = os.path.join(pc_dir, fname)
            txt = open(p, "r", errors="replace").read()
            txt = re.sub(r"^prefix=/usr\b", f"prefix={sysroot}/usr", txt, flags=re.M)
            txt = txt.replace("-I/usr/include", f"-I{sysroot}/usr/include")
            txt = txt.replace("-L/usr/lib", f"-L{sysroot}/usr/lib")
            open(p, "w").write(txt)

    # Write roothide/libiosexec helper header (included for C sources)
    wrapper_h = os.path.join(inc_dir, "roothide_iosexec_compat.h")
    with open(wrapper_h, "w") as f:
        f.write(
            """#ifndef ROOTHIDE_IOSEXEC_COMPAT_H
#define ROOTHIDE_IOSEXEC_COMPAT_H
#if defined(__APPLE__) && !defined(__cplusplus)
#include <TargetConditionals.h>
#if TARGET_OS_IPHONE
#include <unistd.h>
#include <stdlib.h>
#include <spawn.h>
#include <pwd.h>
#include <grp.h>
#include <libiosexec.h>
#endif
#endif
#endif
"""
        )

    print("Sysroot ready at", sysroot)


if __name__ == "__main__":
    main()
