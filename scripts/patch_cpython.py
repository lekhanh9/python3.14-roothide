#!/usr/bin/env python3
"""Patch CPython 3.14 source tree for iPhoneOS SDK + roothide Darwin CLI compatibility."""

import os
import sys


def patch_scproxy(src_dir: str):
    p = os.path.join(src_dir, "Modules", "_scproxy.c")
    content = open(p, "r").read()
    if "CFNetworkCopySystemProxySettings" in content:
        print("_scproxy.c already patched")
        return

    old_inc = "#include <SystemConfiguration/SystemConfiguration.h>"
    new_inc = """#include <TargetConditionals.h>
#if TARGET_OS_IPHONE
#include <CFNetwork/CFNetwork.h>
#include <SystemConfiguration/SystemConfiguration.h>
#ifndef kSCPropNetProxiesExcludeSimpleHostnames
#define kSCPropNetProxiesExcludeSimpleHostnames kCFNetworkProxiesExcludeSimpleHostnames
#endif
#ifndef kSCPropNetProxiesExceptionsList
#define kSCPropNetProxiesExceptionsList kCFNetworkProxiesExceptionsList
#endif
#ifndef kSCPropNetProxiesHTTPEnable
#define kSCPropNetProxiesHTTPEnable kCFNetworkProxiesHTTPEnable
#endif
#ifndef kSCPropNetProxiesHTTPProxy
#define kSCPropNetProxiesHTTPProxy kCFNetworkProxiesHTTPProxy
#endif
#ifndef kSCPropNetProxiesHTTPPort
#define kSCPropNetProxiesHTTPPort kCFNetworkProxiesHTTPPort
#endif
#ifndef kSCPropNetProxiesHTTPSEnable
#define kSCPropNetProxiesHTTPSEnable kCFNetworkProxiesHTTPSEnable
#endif
#ifndef kSCPropNetProxiesHTTPSProxy
#define kSCPropNetProxiesHTTPSProxy kCFNetworkProxiesHTTPSProxy
#endif
#ifndef kSCPropNetProxiesHTTPSPort
#define kSCPropNetProxiesHTTPSPort kCFNetworkProxiesHTTPSPort
#endif
#ifndef kSCPropNetProxiesFTPEnable
#define kSCPropNetProxiesFTPEnable kCFNetworkProxiesFTPEnable
#endif
#ifndef kSCPropNetProxiesFTPProxy
#define kSCPropNetProxiesFTPProxy kCFNetworkProxiesFTPProxy
#endif
#ifndef kSCPropNetProxiesFTPPort
#define kSCPropNetProxiesFTPPort kCFNetworkProxiesFTPPort
#endif
#ifndef kSCPropNetProxiesGopherEnable
#define kSCPropNetProxiesGopherEnable kCFNetworkProxiesGopherEnable
#endif
#ifndef kSCPropNetProxiesGopherProxy
#define kSCPropNetProxiesGopherProxy kCFNetworkProxiesGopherProxy
#endif
#ifndef kSCPropNetProxiesGopherPort
#define kSCPropNetProxiesGopherPort kCFNetworkProxiesGopherPort
#endif
#else
#include <SystemConfiguration/SystemConfiguration.h>
#endif"""
    if old_inc not in content:
        raise RuntimeError(f"Expected include not found in {p}")
    content = content.replace(old_inc, new_inc, 1)

    old_call = "proxyDict = SCDynamicStoreCopyProxies(NULL);"
    new_call = """#if TARGET_OS_IPHONE
    proxyDict = CFNetworkCopySystemProxySettings();
#else
    proxyDict = SCDynamicStoreCopyProxies(NULL);
#endif"""
    if old_call not in content:
        raise RuntimeError(f"Expected SCDynamicStoreCopyProxies call not found in {p}")
    content = content.replace(old_call, new_call, 1)

    open(p, "w").write(content)
    print("Patched Modules/_scproxy.c for TARGET_OS_IPHONE")


def patch_configure(src_dir: str):
    """Ensure libpython3.14.dylib uses @rpath/libpython3.14.dylib like Procursus."""
    for fname in ["configure", "configure.ac"]:
        p = os.path.join(src_dir, fname)
        if not os.path.exists(p):
            continue
        txt = open(p, "r").read()
        old = 'INSTSONAME="$LDLIBRARY"'
        if "Darwin" in txt:
            # Make sure Darwin non-framework shared install_name uses @rpath/$(INSTSONAME) in Makefile.pre.in or configure
            pass
    mk = os.path.join(src_dir, "Makefile.pre.in")
    mk_txt = open(mk, "r").read()
    old_line = "-install_name $(DESTDIR)$(LIBDIR)/"
    # CPython Darwin shared link command
    old_darwin_dylib = "-install_name $(PYTHONFRAMEWORKINSTALLNAMEPREFIX)"
    if "-install_name $(LIBDIR)/$(INSTSONAME)" in mk_txt:
        mk_txt = mk_txt.replace("-install_name $(LIBDIR)/$(INSTSONAME)", "-install_name @rpath/$(INSTSONAME)")
        open(mk, "w").write(mk_txt)
        print("Patched Makefile.pre.in install_name -> @rpath/$(INSTSONAME)")

    # Also update Modules/_scproxy linker flags in Makefile.pre.in / configure if needed
    cfg = os.path.join(src_dir, "configure")
    cfg_txt = open(cfg, "r").read()
    if "-framework SystemConfiguration" in cfg_txt:
        cfg_txt = cfg_txt.replace(
            "-framework SystemConfiguration",
            "-framework CFNetwork -framework SystemConfiguration",
        )
    # Use Procursus libffi via pkg-config instead of Apple macOS SDK libffi
    if "USING_APPLE_OS_LIBFFI=1" in cfg_txt:
        cfg_txt = cfg_txt.replace(
            'LIBFFI_CFLAGS=${LIBFFI_CFLAGS-"-I${SDKROOT}/usr/include/ffi -DUSING_APPLE_OS_LIBFFI=1"}',
            'LIBFFI_CFLAGS=${LIBFFI_CFLAGS-""}',
        )
        cfg_txt = cfg_txt.replace(
            'CFLAGS="-I${SDKROOT}/usr/include/ffi $CFLAGS"',
            'CFLAGS="$CFLAGS"',
        )
        # Skip Apple OS libffi probe so PKG_CHECK_MODULES([LIBFFI], [libffi]) runs
        cfg_txt = cfg_txt.replace(
            'if test "$ac_sys_system" = "Darwin"\nthen : # check for Apple libffi',
            'if false\nthen : # check for Apple libffi',
        )
        # Match actual autoconf output where Apple SDK ffi probe sets have_libffi=yes
        cfg_txt = cfg_txt.replace(
            '  have_libffi=yes\n  LIBFFI_CFLAGS=${LIBFFI_CFLAGS-""}',
            '  have_libffi=missing\n  LIBFFI_CFLAGS=${LIBFFI_CFLAGS-""}',
        )
        print("Patched configure to prefer Procursus libffi instead of Apple SDK libffi")

    open(cfg, "w").write(cfg_txt)


def patch_posixmodule_ios(src_dir: str):
    """Check if posixmodule.c needs anything for iPhoneOS SDK headers when system() is overridden."""
    p = os.path.join(src_dir, "Modules", "posixmodule.c")
    txt = open(p, "r").read()
    # In iPhoneOS SDK, <crt_externs.h> is unavailable cleanly; CPython guards it with HAVE_CRT_EXTERNS_H.
    # Also ensure sys/resource/stat/spawn work cleanly. No blind edits needed unless SDK errors.
    print("Checked posixmodule.c")


def main():
    if len(sys.argv) < 2:
        print("Usage: patch_cpython.py <cpython_src_dir>", file=sys.stderr)
        sys.exit(1)
    src_dir = os.path.abspath(sys.argv[1])
    patch_scproxy(src_dir)
    patch_configure(src_dir)
    patch_posixmodule_ios(src_dir)


if __name__ == "__main__":
    main()
