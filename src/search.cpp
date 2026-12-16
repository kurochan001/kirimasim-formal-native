// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include "queries.hpp"

namespace native {
Result search(const Model &model, int depth, const Budget &budget) {
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    encoder.initialize(solver);

    Result result;
    result.findings.resize(model.properties.size());
    for (int t = 0; t < depth; ++t) {
        if (budget.expired(Budget::Clock::now())) {
            result.pathStop = Stop::TotalTimeout;
            break;
        }
        if (t) encoder.transition(solver, t - 1);
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume) solver.add(encoder.holds(p, t));

        // Earlier witnesses remain valid if no legal path reaches this sample.
        auto paths = queries.check();
        if (!paths) {
            result.pathStop = paths.error();
            break;
        }
        if (*paths == z3::unsat) {
            result.firstIllegal = t;
            break;
        }
        for (std::size_t i = 0; i < model.properties.size(); ++i) {
            const auto &p = model.properties[i];
            auto &finding = result.findings[i];
            if (p.kind == Property::Assume || !finding.trace.empty() || finding.stop) continue;
            if (p.delayed && !t) {
                finding.checkedSamples = 1; // No obligation can finish at sample zero.
                continue;
            }
            auto term = encoder.holds(p, t);
            solver.push();
            solver.add(p.kind == Property::Assert ? !term : term);
            auto answer = queries.check();
            if (answer && *answer == z3::sat) finding.trace = encoder.trace(solver.get_model(), t);
            solver.pop();
            if (answer) {
                finding.checkedSamples = t + 1;
            } else if (answer.error() == Stop::TotalTimeout) {
                result.pathStop = Stop::TotalTimeout;
                break;
            } else {
                // This target has a gap. A later hit could no longer be called its first.
                finding.stop = answer.error();
            }
        }
        if (result.pathStop) break;
    }
    return result;
}
} // namespace native
