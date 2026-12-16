# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Reject incompatible imported libraries during configuration, before fetching anything."""
import subprocess
import sys
import tempfile
from pathlib import Path

cmake, source, generator = sys.argv[1:]
with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    imported = root / "kirimasim"
    imported.mkdir()
    for i, (cached, reason) in enumerate([
        (None, "no CMakeCache.txt"),
        ("", "matching, explicit CMAKE_BUILD_TYPE"),
        ("Debug", "kirimasim='Debug', native='Release'"),
    ]):
        if cached is not None:
            (imported / "CMakeCache.txt").write_text(f"CMAKE_BUILD_TYPE:STRING={cached}\n")
        proc = subprocess.run([
            cmake, "-S", source, "-B", root / str(i), "-G", generator,
            "-DCMAKE_BUILD_TYPE=Release", f"-DKIRIMASIM_BUILD={imported}",
            "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        if not proc.returncode or reason not in " ".join(proc.stdout.split()):
            raise RuntimeError(proc.stdout)
