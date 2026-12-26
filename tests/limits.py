# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check the memory limit and the results that a signal leaves behind."""
import argparse
import itertools
import json
import random
import resource
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def check(ok, context):
    if not ok:
        raise RuntimeError(context)


def pigeonhole(n):
    """Return the inputs and an unsatisfiable condition that takes very long to refute."""
    bits = [[f"x{p}_{h}" for h in range(n - 1)] for p in range(n)]
    terms = ["(" + " || ".join(row) + ")" for row in bits]
    terms += [f"!({a} && {b})" for column in zip(*bits)
              for a, b in itertools.combinations(column, 2)]
    while len(terms) > 1:
        terms = ["(" + " && ".join(terms[i:i + 2]) + ")" for i in range(0, len(terms), 2)]
    return ", ".join(itertools.chain.from_iterable(bits)), terms[0]


SIGNALS = signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGXCPU
INPUTS, PIGEONS = pigeonhole(14)
# Two witnesses come before the check that does not end. It never fails.
HARD = f"""module m(input logic clk, d, {INPUTS});
  logic q = 0, late = 0, full = 0;
  always_ff @(posedge clk) begin q <= d; late <= q; full <= late && {PIGEONS}; end
  hit: cover property (@(posedge clk) q);
  bad: assert property (@(posedge clk) !q);
  slow: assert property (@(posedge clk) !full);
  same: assert property (@(posedge clk) d |=> q);
endmodule
"""
# Every sample adds a copy of the memories, which the slow check reads.
WORDS = """module m(input logic clk, we, input logic [7:0] w, r, input logic [63:0] d);
  logic [63:0] a [0:255], b [0:255]; logic q = 0, p = 0;
  always_ff @(posedge clk) begin
    if (we) a[w] <= d; if (!we) b[r] <= d; q <= we; p <= we;
    // With such an assignment the checker needs all words and more memory.
    if (&w && &r) begin a <= b; b <= a; end
  end
  hit: cover property (@(posedge clk) q);
  slow: assert property (@(posedge clk) q == p || a[r] == b[w]);
endmodule
"""
MODES = {
    "report.json": lambda label: ["m", "12"],
    "k-induction.json": lambda label: ["--k-induct", label, "m", "4"],
    "invariant.json": lambda label: ["--find-invariant", label, "m"],
    "induction.json": lambda label: ["--induct", label, "--invariant", "!full", "m"],
}


def reasons(value):
    """Return every reason in a report."""
    if isinstance(value, list):
        return set().union(*map(reasons, value))
    if not isinstance(value, dict):
        return set()
    return {v for k, v in value.items() if k in ("reason", "stop_reason")}.union(
        *map(reasons, value.values()))


class Run:
    def __init__(self, exe, source, args, ignored=()):
        def prepare():
            # A shell starts background jobs with SIGINT ignored.
            for number in SIGNALS:
                signal.signal(number, signal.SIG_IGN if number in ignored else signal.SIG_DFL)

        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)
        (self.root / "design.sv").write_text(source)
        self.process = subprocess.Popen(
            [exe, *args, "design.sv", "out"], cwd=self.root, text=True, preexec_fn=prepare,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def interrupt(self, number, delay):
        """Send the signal some time after the checker has started to search."""
        end = time.monotonic() + 60
        while not (self.root / "out").exists() and self.process.poll() is None:
            check(time.monotonic() < end, "no output directory")
            time.sleep(0.002)
        time.sleep(delay)
        self.process.send_signal(number)

    def finish(self, name):
        """Return the exit code and the report, if there is one."""
        out, err = self.process.communicate(timeout=90)
        code, dest = self.process.returncode, self.root / "out"
        files = sorted(path.name for path in dest.glob("*")) if dest.exists() else []
        check(not any(file.endswith(".part") for file in files), (files, out, err))
        report = json.loads((dest / name).read_text()) if name in files else None
        self.work.cleanup()
        check(code >= 0 or report is None or f"stopped by signal {-code}" in err, (code, err))
        check(report is None or out.strip() == report["status"], (out, err, report))
        return code, report


def findings(report):
    return {p["id"]: (p["status"], p["reason"], p["checked_samples"])
            for p in report["properties"]}


def stop(exe, source, args, name, number, reached):
    """Send the signal once the search has got far enough and return its report."""
    delay = 0.5
    for _ in range(6):
        run = Run(exe, source, args)
        run.interrupt(number, delay)
        start = time.monotonic()
        code, report = run.finish(name)
        # The query alone could go on for a minute.
        check(code == -number and time.monotonic() - start < 20, (code, start, report))
        if report is not None and reached(report):
            return report
        # The machine was slower than expected.
        delay *= 2
    raise RuntimeError(("the search did not get far enough", name, report))


def signals(exe):
    long = ["--query-timeout-ms", "60000"]
    # Every signal ends the process as before, but the results so far are kept.
    for number in SIGNALS:
        report = stop(exe, HARD, [*long, "m", "12"], "report.json", number,
                      lambda report: report["properties"][2]["checked_samples"] >= 3)
        check(report["status"] == "FAILED" and report["stop_reason"] == "interrupted" and
              findings(report) == {
                  "hit": ("COVERED", "witness", 2), "bad": ("FAILED", "witness", 2),
                  "slow": ("INCONCLUSIVE", "interrupted", 3),
                  # This one shares little with the slow check and has its own solver.
                  "same": ("INCONCLUSIVE", "interrupted", 4)}, report)
        check([frame["q"] for frame in report["properties"][1]["trace"]] == [0, 1], report)

    # The short report has no other sign that the search did not finish.
    report = stop(exe, HARD, ["m", "12"], "report.json", signal.SIGTERM,
                  lambda report: report["status"] == "FAILED")
    check(report["stop_reason"] == "interrupted" and "budget" not in report and
          "reason" not in report["properties"][0], report)

    for name, options in list(MODES.items())[1:]:
        report = stop(exe, HARD, [*long, *options("slow")], name, signal.SIGTERM,
                      lambda report: True)
        check(report["status"] == "INCONCLUSIVE" and reasons(report) == {"interrupted"} and
              "search" not in report, (name, report))

    # A failure needs a pulse. The checker is still looking for a path without one,
    # which would solve the hard condition. The failure stays valid as it is, but it
    # can list a pulse that it does not need.
    source = f"""module m(input logic clk, rst, {INPUTS});
      logic q = 1, late = 0;
      always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= 1;
      always_ff @(posedge clk) late <= 1;
      quiet: assume property (@(posedge clk) !rst);
      bad: assert property (@(posedge clk) !late || q && !{PIGEONS});
    endmodule
    """
    report = stop(exe, source, [*long, "m", "2"], "report.json", signal.SIGTERM,
                  lambda report: report["status"] == "FAILED")
    bad = report["properties"][0]
    check(bad["sample"] == 1 and {"input": "rst", "before_sample": 1} in bad["reset_pulses"],
          report)

    # Antecedents come after the regular search, whose verdicts stay complete.
    source = HARD.replace("slow: assert property (@(posedge clk) !full);",
                          f"slow: assert property (@(posedge clk) {PIGEONS} |-> 1'b1);")
    report = stop(exe, source, [*long, "--antecedents", "m", "6"], "report.json",
                  signal.SIGTERM, lambda report: "stop_reason" not in report)
    slow = report["properties"][2]
    check(slow["status"] == "BOUNDED_SAFE" and slow["antecedent"]["reason"] == "interrupted",
          report)

    # A signal that the caller ignores does not end the search.
    run = Run(exe, HARD, ["--total-timeout-s", "5", "--query-timeout-ms", "60000", "m", "12"],
              ignored=[signal.SIGHUP])
    run.interrupt(signal.SIGHUP, 0.2)
    code, report = run.finish("report.json")
    check(code == 1 and report["stop_reason"] == "total_timeout", (code, report))


def moments(exe, rng, count):
    """Send a signal at any moment of short runs. A report must be whole or absent."""
    source = HARD.replace(f"late && {PIGEONS}", "late && !q && x0_0")
    kept = 0
    for i in range(count):
        name, options = rng.choice(list(MODES.items()))
        args = options("slow" if name == "induction.json" else "same")
        complete = Run(exe, source, args).finish(name)
        run = Run(exe, source, args)
        run.interrupt(signal.SIGTERM, rng.random() * 0.03)
        code, report = run.finish(name)
        check(code in (-signal.SIGTERM, complete[0]), (name, code, report))
        if report is None:
            # The signal came between the creation of the directory and the handler.
            check(code == -signal.SIGTERM, (name, code))
        elif not reasons(report) & {"interrupted"}:
            check(report == complete[1], (name, report, complete))
        else:
            kept += 1
            check(code == -signal.SIGTERM, (name, code, report))
            for p in report.get("properties", ()):
                whole = next(q for q in complete[1]["properties"] if q["id"] == p["id"])
                check(p["status"] == "INCONCLUSIVE" or p == whole, (p, whole))
    return kept


def incomplete(exe):
    # A report that cannot be written completely must not look like one.
    def small():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (1000, 1000))

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "design.sv").write_text(HARD.replace(PIGEONS, "x0_0"))
        r = subprocess.run([exe, "m", "8", "design.sv", "out"], cwd=root, text=True,
                           capture_output=True, timeout=60, preexec_fn=small)
        check(r.returncode == 3 and r.stderr.startswith("error:") and not r.stdout and
              not (root / "out" / "report.json").exists(), r)


def memory(exe):
    for name, options in MODES.items():
        # --induct accepts no vectors. The smallest limit is reached before its first query.
        source, limit = (HARD, 1) if name == "induction.json" else (WORDS, 10)
        code, report = Run(exe, source, ["--memory-limit-mb", str(limit),
                                         *options("slow")]).finish(name)
        check(code == 4 and report["status"] == "INCONCLUSIVE" and
              reasons(report) == {"memory_limit"} and
              report["budget"]["memory_limit_mb"] == limit, (name, code, report))

    # A larger limit keeps the first witness and lets the search get further. The bound is so large
    # that the search cannot end before a busy machine notices the limit.
    reached = []
    for limit in ("60", "200"):
        code, report = Run(exe, WORDS, ["--memory-limit-mb", limit, "--query-timeout-ms", "60000",
                                        "m", "30"]).finish("report.json")
        hit, slow = report["properties"]
        check(code == 4 and report["stop_reason"] == slow["reason"] == "memory_limit" and
              (hit["status"], hit["sample"]) == ("COVERED", 1), (code, report))
        reached.append(slow["checked_samples"])
    check(2 <= reached[0] < reached[1] < 30, reached)
    code, report = Run(exe, WORDS, ["--memory-limit-mb", "110", "--query-timeout-ms", "60000",
                                    "--find-invariant", "slow", "m"]).finish("invariant.json")
    check(code == 4 and reasons(report) == {"memory_limit"} and "search" not in report,
          (code, report))
    # The limit ends the run, although the antecedents alone would fit into it.
    source = WORDS.replace("(posedge clk) q == p", "(posedge clk) q |-> p")
    antecedents = []
    for options in (["30", "--memory-limit-mb", "130"], ["2"]):
        code, report = Run(exe, source, ["--antecedents", "--query-timeout-ms", "60000", "m",
                                         *options]).finish("report.json")
        antecedents.append(report["properties"][1]["antecedent"])
    check((antecedents[0]["status"], antecedents[0]["reason"], antecedents[1]["status"]) ==
          ("INCONCLUSIVE", "memory_limit", "REACHED"), antecedents)
    # Nothing changes for a run that stays below its limit.
    source = HARD.replace(PIGEONS, "x0_0")
    first = Run(exe, source, ["--details", "m", "8"]).finish("report.json")
    second = Run(exe, source, ["--memory-limit-mb", "4000", "m", "8"]).finish("report.json")
    check(second[1]["budget"].pop("memory_limit_mb") == 4000 and first == second, (first, second))

    for args in (["--memory-limit-mb"], ["--memory-limit-mb", "0"], ["--memory-limit-mb", "1.5"],
                 ["--memory-limit-mb", "9", "--memory-limit-mb=9"], ["--memory-limit-mb=-1"]):
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "design.sv").write_text(HARD)
            r = subprocess.run([exe, "m", "4", "design.sv", "out", *args], cwd=work, text=True,
                               capture_output=True, timeout=30)
            check(r.returncode == 2 and "--memory-limit-mb" in r.stderr and
                  not (Path(work) / "out").exists(), (args, r))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1225)
    args = parser.parse_args()
    exe = args.native.resolve()
    signals(exe)
    incomplete(exe)
    memory(exe)
    kept = moments(exe, random.Random(args.seed), args.count)
    print(f"signals in all modes, {args.count} random moments ({kept} partial reports) "
          "and memory limits checked")


if __name__ == "__main__":
    main()
