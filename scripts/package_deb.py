#!/usr/bin/env python3
"""Sanitize sysconfig, sign Mach-O files for roothide, and build iphoneos-arm64e .deb packages + portable tar."""

import os
import re
import shutil
import subprocess
import sys
import tarfile

PY_VER = "3.14"
PKG_VER = "3.14.10-1"
ARCH = "iphoneos-arm64e"


def is_macho(path: str) -> bool:
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        magic = f.read(4)
    return magic in {
        b"\xcf\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xca\xfe\xba\xbe",
        b"\xbe\xba\xfe\xca",
    }


def sanitize_sysconfig(destdir: str, sysroot: str, src_dir: str, wrapper_dir: str):
    lib_dir = os.path.join(destdir, "usr", "lib", f"python{PY_VER}")
    for root, _, files in os.walk(lib_dir):
        for fn in files:
            if fn.startswith("_sysconfigdata") and fn.endswith(".py"):
                p = os.path.join(root, fn)
                txt = open(p, "r").read()
                txt = txt.replace(wrapper_dir + "/ios-clang++", "c++")
                txt = txt.replace(wrapper_dir + "/ios-clang", "cc")
                txt = txt.replace(sysroot, "")
                txt = txt.replace(src_dir, ".")
                open(p, "w").write(txt)
                print("Sanitized:", p)


def sign_all_macho(root_dir: str, entitlements: str):
    count = 0
    for cur, _, files in os.walk(root_dir):
        for fn in files:
            p = os.path.join(cur, fn)
            if is_macho(p):
                os.chmod(p, 0o755)
                if fn.endswith(".dylib") or fn.endswith(".so"):
                    subprocess.run(["ldid", "-S", p], check=True)
                else:
                    subprocess.run(["ldid", f"-S{entitlements}", p], check=True)
                count += 1
    print(f"Signed {count} Mach-O binaries/libraries with ldid")


def make_jbroot_symlinks_for_portable(root_dir: str):
    """Create relative .jbroot symlinks in portable layout so @loader_path/.jbroot resolves anywhere inside jbroot."""
    for cur, _, files in os.walk(root_dir):
        has_macho = any(is_macho(os.path.join(cur, fn)) for fn in files)
        if not has_macho:
            continue
        rel_to_root = os.path.relpath(root_dir, cur)
        jb_link = os.path.join(cur, ".jbroot")
        if os.path.lexists(jb_link):
            os.remove(jb_link)
        os.symlink(rel_to_root, jb_link)


def make_deb(staging_dir: str, control_text: str, out_deb: str):
    deb_meta = os.path.join(staging_dir, "DEBIAN")
    os.makedirs(deb_meta, exist_ok=True)
    with open(os.path.join(deb_meta, "control"), "w") as f:
        f.write(control_text.lstrip() + "\n")
    subprocess.run(["dpkg-deb", "-Zxz", "--root-owner-group", "-b", staging_dir, out_deb], check=True)
    print("Built:", out_deb)


def main():
    if len(sys.argv) < 6:
        print("Usage: package_deb.py <destdir> <out_dir> <entitlements> <sysroot> <src_dir> <wrapper_dir>")
        sys.exit(1)

    destdir = os.path.abspath(sys.argv[1])
    out_dir = os.path.abspath(sys.argv[2])
    entitlements = os.path.abspath(sys.argv[3])
    sysroot = os.path.abspath(sys.argv[4])
    src_dir = os.path.abspath(sys.argv[5])
    wrapper_dir = os.path.abspath(sys.argv[6])

    os.makedirs(out_dir, exist_ok=True)
    sanitize_sysconfig(destdir, sysroot, src_dir, wrapper_dir)

    # Create pip3.14 wrapper if ensurepip installed pip/pip3
    bin_dir = os.path.join(destdir, "usr", "bin")
    pip314 = os.path.join(bin_dir, f"pip{PY_VER}")
    if not os.path.exists(pip314):
        with open(pip314, "w") as f:
            f.write(f"#!/usr/bin/python{PY_VER}\nimport sys\nfrom pip._internal.cli.main import main\nif __name__ == '__main__':\n    sys.exit(main())\n")
        os.chmod(pip314, 0o755)

    # Fix any shebangs pointing into macOS build-python or destdir
    if os.path.isdir(bin_dir):
        for fn in os.listdir(bin_dir):
            p = os.path.join(bin_dir, fn)
            if os.path.islink(p) or not os.path.isfile(p) or is_macho(p):
                continue
            try:
                raw = open(p, "rb").read()
            except Exception:
                continue
            if raw.startswith(b"#!"):
                first, rest = (raw.split(b"\n", 1) + [b""])[:2]
                new_first = f"#!/usr/bin/python{PY_VER}".encode() if b"python" in first else b"#!/usr/bin/sh"
                open(p, "wb").write(new_first + b"\n" + rest)

    # Sign all Mach-O files in destdir
    sign_all_macho(destdir, entitlements)

    # Remove generic python3 / pip3 / pydoc3 / 2to3 aliases so we do NOT conflict with system python3.9
    for generic in ["python3", "python3-config", "pydoc3", "idle3", "2to3", "pip3", "pip"]:
        gp = os.path.join(bin_dir, generic)
        if os.path.lexists(gp):
            os.remove(gp)
    man_generic = os.path.join(destdir, "usr", "share", "man", "man1", "python3.1")
    if os.path.lexists(man_generic):
        os.remove(man_generic)

    # Split into libpython3.14, python3.14, and python3.14-dev packages
    stage_lib = out_dir + "/stage-lib"
    stage_bin = out_dir + "/stage-bin"
    stage_dev = out_dir + "/stage-dev"
    for s in (stage_lib, stage_bin, stage_dev):
        shutil.rmtree(s, ignore_errors=True)
        os.makedirs(s, exist_ok=True)

    # Copy everything first to stage_lib, then move bin/share/include parts
    shutil.copytree(destdir + "/usr", stage_lib + "/usr", symlinks=True)

    # Move /usr/bin -> stage_bin
    os.makedirs(stage_bin + "/usr", exist_ok=True)
    if os.path.exists(stage_lib + "/usr/bin"):
        shutil.move(stage_lib + "/usr/bin", stage_bin + "/usr/bin")
    # Remove dev config script from bin into dev if desired, keep python3.14-config in python3.14 like Procursus

    # Move /usr/include, /usr/lib/pkgconfig, /usr/lib/libpython3.14.a -> stage_dev
    os.makedirs(stage_dev + "/usr/lib", exist_ok=True)
    if os.path.exists(stage_lib + "/usr/include"):
        shutil.move(stage_lib + "/usr/include", stage_dev + "/usr/include")
    if os.path.exists(stage_lib + "/usr/lib/pkgconfig"):
        shutil.move(stage_lib + "/usr/lib/pkgconfig", stage_dev + "/usr/lib/pkgconfig")
    for fn in list(os.listdir(stage_lib + "/usr/lib")):
        if fn.endswith(".a") or fn == f"python{PY_VER}" and False:
            shutil.move(os.path.join(stage_lib + "/usr/lib", fn), os.path.join(stage_dev + "/usr/lib", fn))
        # move static libpython*.a inside config-3.14-darwin? keep in dev if needed

    # Move manpages to stage_bin if present
    if os.path.exists(stage_lib + "/usr/share/man"):
        os.makedirs(stage_bin + "/usr/share", exist_ok=True)
        shutil.move(stage_lib + "/usr/share/man", stage_bin + "/usr/share/man")

    # Build .debs
    make_deb(
        stage_lib,
        f"""
Package: libpython{PY_VER}
Version: {PKG_VER}
Architecture: {ARCH}
Section: Libraries
Priority: optional
Maintainer: lekhanh9
Depends: roothide (>= 0.1.0-5), libiosexec1 (>= 1.3.1-4), libncursesw6, libreadline8, libssl3, libffi8, liblzma5, libgdbm6, libsqlite3-1, libintl8, libuuid16, libzstd1
Description: Shared library and standard library for Python {PY_VER} on roothide iOS.
""",
        os.path.join(out_dir, f"libpython{PY_VER}_{PKG_VER}_{ARCH}.deb"),
    )

    make_deb(
        stage_bin,
        f"""
Package: python{PY_VER}
Version: {PKG_VER}
Architecture: {ARCH}
Section: Scripting
Priority: optional
Maintainer: lekhanh9
Depends: roothide (>= 0.1.0-5), libiosexec1 (>= 1.3.1-4), libpython{PY_VER} (= {PKG_VER})
Description: Python {PY_VER}.10 interpreter (side-by-side install) for roothide iOS.
""",
        os.path.join(out_dir, f"python{PY_VER}_{PKG_VER}_{ARCH}.deb"),
    )

    make_deb(
        stage_dev,
        f"""
Package: python{PY_VER}-dev
Version: {PKG_VER}
Architecture: {ARCH}
Section: Development
Priority: optional
Maintainer: lekhanh9
Depends: python{PY_VER} (= {PKG_VER}), libpython{PY_VER} (= {PKG_VER})
Description: Header files and static development files for Python {PY_VER} on roothide iOS.
""",
        os.path.join(out_dir, f"python{PY_VER}-dev_{PKG_VER}_{ARCH}.deb"),
    )

    # Also build portable bundle for rootless/non-sudo testing
    portable_dir = out_dir + "/portable"
    shutil.rmtree(portable_dir, ignore_errors=True)
    shutil.copytree(destdir, portable_dir, symlinks=True)
    tar_path = os.path.join(out_dir, f"python{PY_VER}-{PKG_VER}-roothide-portable.tar.gz")
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(portable_dir, arcname=".")
    print("Built portable archive:", tar_path)


if __name__ == "__main__":
    main()
