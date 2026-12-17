# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Verify strict report comparison using a real shared suite, including changed inputs."""
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

runner = Path(__file__).with_name("shared.py")
native, shared = sys.argv[1:]
command = [sys.executable, "-B", runner, native, shared, "--suite", "prefix", "--depths", "2"]


def run(*args, failure=None):
    proc = subprocess.run([*command, *args], capture_output=True, text=True, timeout=90)
    if failure:
        check(proc.returncode != 0 and failure in proc.stderr, proc)
    else:
        check(proc.returncode == 0, proc)
    return proc.stdout


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp) / "reference"
    run("--baseline", base, failure="baseline directory")
    check(not base.exists(), base)
    run("--out", base)
    args = ["--baseline", base]
    run(*args, "--out", base / "nested", failure="outside the baseline directory")
    check(not (base / "nested").exists(), base)
    reports = sorted(base.glob("prefix/*/native/report.json"))
    check(reports and f"{len(reports)} byte-identical reports" in run(*args), reports)
    for file in (reports[0], reports[0].parent.parent / "design.sv"):
        original = file.read_bytes()
        # The change is insignificant to JSON and SV readers but must
        # be visible in a byte-for-byte check. Never rewrite the baseline.
        file.write_bytes(original + b"\n")
        run(*args, failure=f"baseline mismatch: {file.name}")
        check(file.read_bytes() == original + b"\n", file)
        file.unlink()
        run(*args, failure=f"baseline missing: {file.name}")
        file.write_bytes(original)
    run("--scalar", failure="--scalar")
    print("checked reference creation, equality, missing files and changed source/report bytes")
