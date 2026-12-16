// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include "versions.hpp"
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace native {
namespace {
void writeTrace(std::ostream &out, const Trace &trace) {
    out << '[';
    bool firstFrame = true;
    for (const auto &frame : trace) {
        out << (firstFrame ? "{" : ",{");
        firstFrame = false;
        bool first = true;
        for (const auto &[name, bit] : frame) {
            out << (first ? "" : ",") << '"' << name << "\":" << bit;
            first = false;
        }
        out << '}';
    }
    out << ']';
}

void writeDetails(std::ostream &out, const Model &model, const Budget &budget) {
    out << R"(,"budget":{"query_timeout_ms":)" << budget.queryMs << R"(,"total_timeout_s":)";
    if (budget.totalSeconds)
        out << *budget.totalSeconds;
    else
        out << "null";
    Versions versions;
    out << R"(},"versions":{"native":")" << KF_VERSION << R"(","slang":")"
        << versions.slangVersion() << R"(","slang_revision":")" << KF_SLANG_REV << R"(","z3":")"
        << versions.z3() << R"("},"signals":{)";
    bool first = true;
    for (const auto *group : {&model.inputs, &model.states}) {
        for (const auto &[name, type] : *group) {
            if (!first) out << ',';
            first = false;
            out << '"' << name << R"(":{"kind":")" << (group == &model.inputs ? "input" : "state")
                << R"(","width":)" << type.width << R"(,"signed":)"
                << (type.isSigned ? "true" : "false") << R"(,"left":0,"right":0})";
        }
    }
    out << '}';
}

std::string_view reason(const Finding &finding, const Result &result, int depth) {
    if (!finding.trace.empty()) return "witness";
    if (finding.checkedSamples == depth) return "bound_exhausted";
    if (finding.stop) return nameOf(*finding.stop);
    if (result.firstIllegal >= 0) return "inconsistent";
    if (result.pathStop) return nameOf(*result.pathStop);
    throw std::logic_error("incomplete goal without a reason");
}
} // namespace

int report(const Model &model, int depth, const Result &result, const Options &options,
           const std::filesystem::path &dir) {
    bool inconsistent = result.firstIllegal >= 0;
    bool pending = result.pathStop.has_value();
    bool failed = false, uncovered = false, anyAssert = false;
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(dir / "report.json");
    out << "{\"schema\":\"kirimasim-formal/1\",\"backend\":\"native\",\"top\":\"" << model.top
        << "\",\"depth\":" << depth << ",\"assumptions\":[";
    bool first = true;
    for (const auto &p : model.properties)
        if (p.kind == Property::Assume) {
            out << (first ? "" : ",") << '"' << p.id << '"';
            first = false;
        }
    out << "],\"properties\":[";
    first = true;
    for (std::size_t i = 0; i < model.properties.size(); ++i) {
        const auto &p = model.properties[i];
        if (p.kind == Property::Assume) continue;
        const auto &finding = result.findings.at(i);
        const auto &trace = finding.trace;
        bool incomplete = finding.checkedSamples < depth;
        pending |= finding.stop.has_value();
        bool check = p.kind == Property::Assert;
        anyAssert |= check;
        failed |= check && !trace.empty();
        uncovered |= !check && trace.empty();
        const char *state = !trace.empty() ? (check ? "FAILED" : "COVERED")
                            : incomplete   ? "INCONCLUSIVE"
                            : check        ? "BOUNDED_SAFE"
                                           : "NOT_REACHED";
        out << (first ? "" : ",") << "{\"id\":\"" << p.id << "\",\"kind\":\""
            << (check ? "assert" : "cover") << "\",\"status\":\"" << state << '"';
        if (options.details)
            out << R"(,"reason":")" << reason(finding, result, depth) << R"(","checked_samples":)"
                << finding.checkedSamples;
        if (!trace.empty()) {
            out << ",\"sample\":" << trace.size() - 1 << ",\"trace\":";
            writeTrace(out, trace);
        }
        out << '}';
        first = false;
    }
    bool undecided = pending || uncovered;
    const char *status = inconsistent ? "INCONSISTENT"
                         : failed     ? "FAILED"
                         : undecided  ? "INCONCLUSIVE"
                         : anyAssert  ? "BOUNDED_SAFE"
                                      : "COVERED";
    out << "],\"status\":\"" << status << '"';
    if (inconsistent) out << ",\"first_illegal\":" << result.firstIllegal;
    if (options.details) {
        writeDetails(out, model, options.budget);
        if (result.pathStop) out << R"(,"stop_reason":")" << nameOf(*result.pathStop) << '"';
    }
    out << "}\n";
    out.close();
    std::cout << status << '\n';
    return inconsistent ? 2 : failed ? 1 : undecided ? 4 : 0;
}
} // namespace native
