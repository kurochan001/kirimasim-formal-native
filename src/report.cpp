// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <fstream>
#include <iostream>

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
} // namespace

int report(const Model &model, int depth, const Result &result, const std::filesystem::path &dir) {
    bool inconsistent = result.firstIllegal >= 0;
    bool incomplete = result.pending || inconsistent;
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
        const auto &trace = result.witnesses.at(i);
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
        if (!trace.empty()) {
            out << ",\"sample\":" << trace.size() - 1 << ",\"trace\":";
            writeTrace(out, trace);
        }
        out << '}';
        first = false;
    }
    bool undecided = result.pending || uncovered;
    const char *status = inconsistent ? "INCONSISTENT"
                         : failed     ? "FAILED"
                         : undecided  ? "INCONCLUSIVE"
                         : anyAssert  ? "BOUNDED_SAFE"
                                      : "COVERED";
    out << "],\"status\":\"" << status << '"';
    if (inconsistent) out << ",\"first_illegal\":" << result.firstIllegal;
    out << "}\n";
    out.close();
    std::cout << status << '\n';
    return inconsistent ? 2 : failed ? 1 : undecided ? 4 : 0;
}
} // namespace native
