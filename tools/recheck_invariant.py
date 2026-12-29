# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Recheck a native invariant with an SMT solver and the independent informal IC3 engine.

Use trusted local sources, proof directories and tools. This first subset requires
one module, a single rising clock named clk, no assumptions or helper registers,
and a continuation query. The original report is never edited.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*")
ADDED = "kf_recheck_invariant"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for name, value in pairs:
        require(name not in result, f"duplicate JSON key {name}")
        result[name] = value
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def obligations(proof):
    """Derive every required file from the targets, never from a directory listing."""
    require(isinstance(proof, dict), "expected a report object")
    require(proof["schema"] == "kirimasim-formal/invariant/1" and proof["backend"] == "native"
            and proof["status"] == "INVARIANT_FOUND" and proof["search"]["status"] == "INVARIANT",
            "expected a completed native invariant search")
    require(NAME.fullmatch(proof["top"]), "expected a simple top name")
    require(isinstance(proof["targets"], list), "expected a target list")
    require(proof["assumptions"] == [] and not any(proof.get(key) for key in (
        "checked_assumptions", "helpers", "skipped", "free", "stable", "periods", "imported",
        "incomplete", "unlabelled", "combinational", "clocks", "delays")),
        "unsupported assumptions, helpers or design options")
    require(proof.get("clock", "clk") == "clk", "expected clk")
    depth = proof["depth"]
    require(type(depth) is int and depth > 0, "missing bounded search")
    names = []
    formulas = []

    def obligation(check, name, status="UNSAT"):
        require(check["status"] == status and check.get("formula") == name,
                f"missing or unsuccessful obligation for {name}")
        formulas.append(name)

    for kind in ("initiation", "closure"):
        obligation(proof["checks"][kind], f"{kind}.smt2")
    for i, target in enumerate(proof["targets"]):
        name = target["id"]
        require(NAME.fullmatch(name) and name not in names and name != ADDED,
                f"unsupported or duplicate target {name}")
        names.append(name)
        base = target["checks"]["base"]
        require(base["status"] == "UNSAT" and base["checked_samples"] == depth,
                f"incomplete base for {name}")
        obligation(target["checks"]["exclusion"], f"exclusion-{i}.smt2")
    require(names, "no assertion to recheck")
    obligation(proof["legal_paths"], "continuation.smt2", "ENDLESS")
    return names, formulas


def design(source, proof):
    """Add the reported predicate as a separate assertion to a simple source."""
    require(not re.search(r'[`"\\]', source), "directives, strings and escaped names are unsupported")
    text = re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: " " * len(m[0]), source, flags=re.S)
    end = re.search(r"\bendmodule\s*\Z", text)
    require(end and re.findall(r"\bmodule\s+(\w+)", text) == [proof["top"]]
            and len(re.findall(r"\bendmodule\b", text)) == 1,
            "expected a single module matching the report")
    require(not re.search(r"\b(?:assume|restrict|negedge|clocking|bind|initial)\b", text),
            "unsupported source constraints or clock")
    events = re.findall(r"@\s*\(([^()]*)\)", text)
    require(events and len(events) == text.count("@")
            and all(re.fullmatch(r"\s*posedge\s+clk\s*", event) for event in events),
            "only @(posedge clk) is supported")
    clauses = proof["invariant"]
    require(isinstance(clauses, list), "expected a list of invariant clauses")
    if not clauses:
        return source
    require(ADDED not in source, f"reserved name {ADDED} already in source")
    # Keep the inserted text within one expression. In particular no statements,
    # comments, directives, system calls or temporal operators may be injected.
    for clause in clauses:
        require(isinstance(clause, str) and clause.strip() and
                re.fullmatch(r"[a-zA-Z0-9_ '\[\]:()!~&|^+*<>=-]+", clause)
                and not re.search(r"\|[-=]>|\b(?:property|sequence|iff|disable)\b", clause),
                f"unsupported invariant clause {clause!r}")
        level = 0
        for char in clause:
            level += (char == "(") - (char == ")")
            require(level >= 0, "unbalanced invariant clause")
        require(level == 0, "unbalanced invariant clause")
    expression = " && ".join(f"({clause})" for clause in clauses)
    extra = f"\n  {ADDED}: assert property (@(posedge clk) {expression});\n"
    return source[:end.start()] + extra + source[end.start():]


def check_ic3(data, top, labels):
    require(isinstance(data, dict) and data["schema"] == "informal.shell/1" and data["top"] == top, "wrong IC3 report")
    for label in labels:
        full = top + "." + label
        matches = [p for p in data["properties"] if p["name"] == full]
        require(len(matches) == 1, f"missing or duplicate IC3 result for {full}")
        prop = matches[0]
        require(prop["kind"] == "assert" and prop["engine"] == "informal-ic3"
                and prop["status"] == "proven" and prop.get("vacuity", "nonvacuous") == "nonvacuous",
                f"IC3 did not confirm {full}: {prop}")


def recheck(report, source, smt, prover):
    proof = read(report)
    labels, files = obligations(proof)
    top = proof["top"]
    rtl = design(source.read_text(encoding="utf-8"), proof)
    if proof["invariant"]:
        labels.append(ADDED)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for name in files:
            path = report.parent / name
            require(path.is_file() and not path.is_symlink(), f"missing or linked {name}")
            result = subprocess.run([smt, path.resolve()], cwd=folder, timeout=60,
                                    text=True, capture_output=True)
            require(result.returncode == 0 and result.stdout.strip() == "unsat"
                    and not result.stderr.strip(), f"{name}: {result.stdout} {result.stderr}")
        (folder / "design.sv").write_text(rtl, encoding="utf-8")
        (folder / "check.tcl").write_text(f"""analyze -sv12 design.sv
elaborate -top {top} -disable_auto_bbox
clock clk
reset -none
set_engines informal-ic3
set_prove_cache off
prove -all -time_limit 20s -total_time_limit 45s
""", encoding="utf-8")
        result = subprocess.run([prover, "shell", "check.tcl", "--report-json", "raw.json",
                                 "--workdir", "work"], cwd=folder, timeout=60, text=True, capture_output=True)
        require(result.returncode == 0, f"IC3 failed: {result.stderr or result.stdout}")
        check_ic3(read(folder / "raw.json"), top, labels)
    return f"Rechecked {len(files)} SMT queries and IC3 assertions in {top}: {', '.join(labels)}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="invariant.json from --find-invariant")
    parser.add_argument("source", type=Path, help="the original single-module SystemVerilog file")
    parser.add_argument("--smt", required=True, help="independent SMT-LIB solver, e.g. yices-smt2")
    parser.add_argument("--prover", required=True, help="informal executable with the IC3 shell")
    args = parser.parse_args()
    smt, prover = shutil.which(args.smt), shutil.which(args.prover)
    if not smt or not prover:
        parser.error("both solver executables must be available")
    try:
        print(recheck(args.report, args.source, Path(smt).resolve(), Path(prover).resolve()))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.TimeoutExpired) as error:
        print(f"not confirmed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
