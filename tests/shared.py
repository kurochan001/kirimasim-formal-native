# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Run the native checker against the shared reference models without building InFormal."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

VECTOR_TOPS = ("add2", "counter2", "occupancy", "asc2", "sign_extend", "patch4", "wide65")
SCALAR_SUITES = ("extended", "fifo", "bus", "burst", "reset", "bounds", "prefix")
LEGACY_SUITES = SCALAR_SUITES + ("vectors", "hierarchy")
EXTRA_SUITES = ("operators", "properties")
SUITES = LEGACY_SUITES + EXTRA_SUITES


def compare_baseline(folder, baseline, reject):
    paths = [Path("design.sv")]
    if reject:
        if (baseline / "native").exists():
            raise RuntimeError(f"baseline accepted rejected input: {baseline}")
    else:
        paths.append(Path("native/report.json"))
    for path in paths:
        original = baseline / path
        if not original.is_file():
            raise RuntimeError(f"baseline missing: {path.name} in {baseline}")
        if original.read_bytes() != (folder / path).read_bytes():
            raise RuntimeError(f"baseline mismatch: {path.name} in {baseline}")


def verify_waves(run, options, folder, top, flags, row):
    # Re-run with the metadata needed to drive the DUT. Check these witnesses
    # against the shared reference too, even if Z3 picks different input values.
    meta = folder / "detailed"
    sv = folder / "design.sv"
    result = subprocess.run([options.native.resolve(), "--details", top, str(row["depth"]), sv, meta],
                            timeout=45, text=True, capture_output=True)
    if result.returncode != row["exit_code"]:
        raise RuntimeError(result)
    traces = run.inspect(meta, "native", top, flags, row["depth"], row["expected"], row["hits"])
    report = meta / "report.json"
    signals = json.loads(report.read_text())["signals"]
    deposits = []
    for name, signal in signals.items():
        if signal["kind"] == "state":
            deposits += ["--deposit", name]
    tool = Path(__file__).resolve().parents[1] / "tools/replay.py"
    for label in traces:
        target = meta / label
        subprocess.run([sys.executable, "-B", tool, report, label, target, "--sim", options.sim,
                        "--source", sv, *deposits], stdout=subprocess.DEVNULL, check=True, timeout=135)
    return len(traces), sum(map(len, traces.values()))


def check_suite(run, options, root, suite):
    if suite == "hierarchy":
        # The shared CLI probe still expects a legacy rejection. Use its designs
        # and the independent graph and trace checks for the new acceptance path.
        import hierarchy
        plan = [(name, depth, hierarchy.TOP, flags)
                for name, flags in hierarchy.CASES.items()
                for depth in (options.depths or (2, 3, 5))]
    else:
        plan = run.matrix(suite, options.depths)
    if not plan:
        raise RuntimeError(f"empty {suite} suite")
    # Only compute oracle verdicts for designs the checker is expected to accept.
    def rejected(top, flags):
        if suite in EXTRA_SUITES:
            return run.rejects(suite, "native", top, flags)
        return suite == "vectors" and top not in options.accept_vector

    accepted = [case for case in plan if not rejected(*case[2:])]
    expected = run.expectations(accepted)
    witnesses = replayed = verified = samples = 0
    for case, depth, top, flags in plan:
        folder = root / suite / f"{case}-d{depth}"
        folder.mkdir(parents=True)
        (folder / "design.sv").write_text(run.source_for(top, flags))
        reject = rejected(top, flags)
        status, hits = ("UNSUPPORTED", {}) if reject else expected[case, depth]
        row = dict(backend="native", depth=depth, expected=status, hits=hits, replay=0)
        try:
            run.execute(options, folder, top, flags, row)
            if options.baseline:
                compare_baseline(folder, options.baseline / suite / folder.name, reject)
            if options.verify_waves and not reject:
                n, frames = verify_waves(run, options, folder, top, flags, row)
                verified += n
                samples += frames
            if reject and (folder / "native").exists():
                raise RuntimeError("output directory created for rejected input")
        except Exception as exc:
            log = folder / "native.log"
            detail = log.read_text() if log.exists() else ""
            raise RuntimeError(f"{suite}/{case} depth {depth}: {exc}\n{detail}") from exc
        witnesses += row["witnesses"]
        replayed += row["replay"]
    suffix = f", {verified} verified waves ({samples} samples)" if options.verify_waves else ""
    if options.baseline:
        suffix += f", {len(accepted)} byte-identical reports"
    print(f"{suite}: {len(accepted)} bounded, {len(plan)-len(accepted)} rejected, "
          f"{witnesses} witnesses, {replayed} replay pairs{suffix}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("shared", type=Path, help="trusted kirimasim-formal-tests checkout")
    parser.add_argument("--out", type=Path, help="keep reports in a new directory")
    parser.add_argument("--baseline", type=Path,
                        help="compare design.sv and native/report.json bytes with a previous run")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--suite", choices=SUITES, action="append")
    selection.add_argument("--scalar", action="store_true", help="run the seven legacy scalar suites")
    parser.add_argument("--depths", help="override suite depths with N or FIRST..LAST (2..256)")
    parser.add_argument("--accept-vector", action="append", metavar="TOP",
                        help="override the multi-bit acceptance list, rejecting all other vector tops")
    parser.add_argument("--sim", type=Path, help="also replay assertion failures with kirimasim")
    parser.add_argument("--verify-waves", action="store_true",
                        help="also use tools/replay.py on every witness (requires --sim)")
    options = parser.parse_args()
    if options.verify_waves and not options.sim:
        parser.error("--verify-waves requires --sim")
    if options.baseline:
        if not options.baseline.is_dir():
            parser.error(f"no baseline directory at {options.baseline}")
        if options.out and options.out.resolve().is_relative_to(options.baseline.resolve()):
            parser.error("--out must be outside the baseline directory")
    if not (options.shared / "run.py").is_file():
        parser.error(f"no run.py in {options.shared}")
    sys.path.insert(0, str(options.shared.resolve()))
    import run

    if options.depths is not None:
        try:
            options.depths = run.depth_range(options.depths)
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
    # Earlier revisions either lack these suites or expect the checker to reject
    # expressions and temporal properties it now accepts.
    current = hasattr(getattr(run, "expressions", None), "variable_divisor")
    defaults = SUITES if current else LEGACY_SUITES
    suites = SCALAR_SUITES if options.scalar else options.suite or defaults
    if not current and set(suites).intersection(EXTRA_SUITES):
        parser.error("operators and properties need kirimasim-formal-tests 94406ee or later")
    if len(suites) != len(set(suites)):
        parser.error("each suite can be selected only once")
    if options.accept_vector is None:
        options.accept_vector = VECTOR_TOPS if "vectors" in suites else ()
    if options.accept_vector:
        tops = {top for _, _, top, _ in run.matrix("vectors")}
        if "vectors" not in suites or not set(options.accept_vector) <= tops:
            parser.error(f"--accept-vector requires the vectors suite and a top in {sorted(tops)}")
    with tempfile.TemporaryDirectory() as tmp:
        root = options.out or Path(tmp)
        if options.out:
            root.mkdir(parents=True)
        for suite in suites:
            check_suite(run, options, root, suite)


if __name__ == "__main__":
    main()
