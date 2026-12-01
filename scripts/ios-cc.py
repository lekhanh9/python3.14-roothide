#!/usr/bin/env python3
"""Compiler/linker wrapper for cross-compiling CPython 3.14 for roothide iOS arm64."""

import os
import sys

def is_link_invocation(args):
    non_link_flags = {"-c", "-E", "-S", "-M", "-MM", "-###", "--version", "-v"}
    if not args:
        return False
    for a in args:
        if a in non_link_flags:
            return False
    return True


def main():
    sdk = os.environ["IOS_SDK_PATH"]
    sysroot = os.environ["ROOTHIDE_SYSROOT"]
    real_cc = os.environ.get("REAL_CC_BIN", "clang")
    is_cxx = os.path.basename(sys.argv[0]).endswith("++")
    if is_cxx:
        real_cc = os.environ.get("REAL_CXX_BIN", "clang++")

    args = sys.argv[1:]
    is_conftest = any("conftest" in a for a in args)
    cmd = [
        real_cc,
        "-arch",
        "arm64",
        "-isysroot",
        sdk,
        "-miphoneos-version-min=15.0",
        f"-isystem{sysroot}/usr/include",
        "-D_DARWIN_C_SOURCE",
        "-Wno-unused-command-line-argument",
    ]
    if not is_cxx and not is_conftest:
        cmd.extend([
            "-include",
            f"{sysroot}/usr/include/roothide_iosexec_compat.h",
        ])

    # Strip host macOS paths and adapt dylib install_name / dynamic_lookup for iPhoneOS ld
    is_dylib = "-dynamiclib" in args
    filtered = []
    skip_next = False
    for i, a in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if a == "-Wl,-no_fixup_chains" or "MacOSX.platform" in a or "MacOSX.sdk" in a:
            continue
        if is_dylib:
            if a == "-undefined" and i + 1 < len(args) and args[i + 1] == "dynamic_lookup":
                skip_next = True
                continue
            if a == "-Wl,-undefined,dynamic_lookup":
                continue
            if a.startswith("-Wl,-install_name,/usr/lib/"):
                libname = os.path.basename(a.split(",", 2)[2])
                filtered.append(f"-Wl,-install_name,@rpath/{libname}")
                continue
        filtered.append(a)
    cmd.extend(filtered)

    if is_link_invocation(filtered):
        vroot_dylib = f"{sysroot}/usr/lib/libvrootapi.dylib"
        cmd.extend([
            f"-L{sysroot}/usr/lib",
            "-Wl,-rpath,@loader_path/.jbroot/usr/local/lib",
            "-Wl,-rpath,@loader_path/.jbroot/usr/lib",
            "-liosexec",
        ])
        if os.path.exists(vroot_dylib):
            cmd.append(vroot_dylib)

    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
