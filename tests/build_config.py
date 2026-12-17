# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check imported libraries and reconfiguration without fetching dependencies."""
import subprocess
import sys
import tempfile
from pathlib import Path

cmake, source, generator = sys.argv[1:]


def configure(build, *options, reason=None):
    proc = subprocess.run([
        cmake, "-S", source, "-B", build, "-G", generator,
        "-DCMAKE_BUILD_TYPE=Release", "-DFETCHCONTENT_FULLY_DISCONNECTED=ON", *options,
    ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
    if reason is None:
        if proc.returncode:
            raise RuntimeError(proc.stdout)
    elif not proc.returncode or reason not in " ".join(proc.stdout.split()):
        raise RuntimeError((reason, proc.stdout))


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    # Use configure-only stand-ins. No actual compiler or linker invocation
    # should need to consume these headers or archives.
    slang = root / "slang"
    slang.mkdir()
    (slang / "CMakeLists.txt").write_text("add_library(slang::slang INTERFACE IMPORTED GLOBAL)\n")
    z3 = root / "z3"
    other = root / "other"
    for prefix in (z3, other):
        (prefix / "include").mkdir(parents=True)
        (prefix / "include" / "z3++.h").touch()
        (prefix / "lib").mkdir()
    (z3 / "lib" / "libz3.a").touch()
    build = root / "reuse"
    configure(build, f"-DFETCHCONTENT_SOURCE_DIR_SLANG={slang}", f"-DZ3_ROOT={z3}")
    # A cached find_path or find_library must not mask a changed Z3_ROOT.
    configure(build, f"-DZ3_ROOT={root / 'missing'}", reason="z3++.h")
    configure(build, f"-DZ3_ROOT={other}", reason="kf_z3_library")
    configure(build, f"-DZ3_ROOT={z3}")

    imported = root / "kirimasim"
    imported.mkdir()
    for i, (cached, extra, reason) in enumerate([
        (None, "", "no CMakeCache.txt"),
        ("", "", "matching, explicit CMAKE_BUILD_TYPE"),
        ("Debug", "", "kirimasim='Debug', native='Release'"),
        ("Release", "SLANG_USE_MIMALLOC:BOOL=ON", "SLANG_USE_MIMALLOC=OFF"),
        ("Release", "SLANG_USE_THREADS:BOOL=OFF", "SLANG_USE_THREADS=ON"),
        ("Release", "BUILD_SHARED_LIBS:BOOL=ON", "BUILD_SHARED_LIBS=OFF"),
    ]):
        if cached is not None:
            (imported / "CMakeCache.txt").write_text(f"CMAKE_BUILD_TYPE:STRING={cached}\n{extra}\n")
        configure(root / str(i), f"-DKIRIMASIM_BUILD={imported}", reason=reason)
