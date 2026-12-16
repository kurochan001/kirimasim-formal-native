# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check metadata without requiring an input design or creating an output."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

exe, version, slang_rev = sys.argv[1:]


def invoke(*args, code=0):
    with tempfile.TemporaryDirectory() as work:
        proc = subprocess.run([exe, *args], cwd=work, text=True, capture_output=True, timeout=10)
        if proc.returncode != code or list(Path(work).iterdir()):
            raise RuntimeError(proc)
        if (proc.stdout if code else proc.stderr):
            raise RuntimeError(proc)
        return proc.stderr if code else proc.stdout


help_text = invoke("--help")
if (not help_text.startswith("usage: kirimasim-formal-native TOP DEPTH SOURCE.sv NEW_DIR")
        or "--version" not in help_text or "2..256" not in help_text
        or invoke(code=2) != help_text):
    raise RuntimeError("bad usage text")
lines = invoke("--version").splitlines()
if (len(lines) != 3 or lines[0] != f"kirimasim-formal-native {version}"
        or not re.fullmatch(r"slang \d+\.\d+\.\d+\S* \(" + slang_rev + r"\)", lines[1])
        or not re.fullmatch(r"Z3 5\.3\.3\.\d+", lines[2])):
    raise RuntimeError(lines)
for args in [("--version", "extra"), ("--help", "extra"), ("--unknown",)]:
    if not invoke(*args, code=2).startswith("invalid or unsupported: "):
        raise RuntimeError(args)
