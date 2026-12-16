// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include "queries.hpp"
#include <algorithm>

namespace native {
namespace {
// The first eight samples have a legal path and exact BMC results. Try to
// discharge the rest of a long bound without changing the bounded verdicts.
// These optional checks have no initial constraints. Inconclusive checks always
// fall back to the original search, whose solver and witnesses stay untouched.
bool canFinishBound(const Model &model, const Result &prefix, Budget budget) {
    std::vector<const Property *> remaining;
    for (std::size_t i = 0; i < model.properties.size(); ++i) {
        const auto &p = model.properties[i];
        const auto &finding = prefix.findings[i];
        if (finding.stop) return false;
        if (p.kind != Property::Assume && finding.trace.empty()) remaining.push_back(&p);
    }

    budget.queryMs = std::min(budget.queryMs, 100u);
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    encoder.assume(solver, 0);
    encoder.transition(solver, 0);

    // Updates are total. Every legal frame must admit an extension, otherwise
    // even an already satisfied set of covers could hide a later first_illegal.
    solver.push();
    encoder.repeatInputs(solver, 0);
    auto illegal = ctx.bool_val(false);
    for (const auto &p : model.properties)
        if (p.kind == Property::Assume) illegal = illegal || !encoder.holds(p, 1);
    solver.add(illegal);
    auto extension = queries.check();
    solver.pop();
    if (!extension || *extension != z3::unsat) return false;
    if (remaining.empty()) return true;

    auto hit = [&](int t) {
        auto goal = ctx.bool_val(false);
        for (auto p : remaining)
            goal = goal || encoder.goal(*p, t);
        return goal;
    };

    // No first hit can follow k hit-free samples (k = 1..4). Frame zero
    // supplies the history for a delayed assertion ending at frame one.
    // The extension check's repeated-input restriction was popped above.
    encoder.assume(solver, 1);
    for (int k = 1; k <= 4; ++k) {
        solver.add(!hit(k));
        encoder.transition(solver, k);
        encoder.assume(solver, k + 1);
        solver.push();
        solver.add(hit(k + 1));
        auto result = queries.check();
        solver.pop();
        if (!result) return false;
        if (*result == z3::unsat) return true;
    }
    return false;
}
} // namespace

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
        if (t == 8 && depth >= 32 && canFinishBound(model, result, budget)) {
            for (std::size_t i = 0; i < result.findings.size(); ++i) {
                auto &finding = result.findings[i];
                if (model.properties[i].kind != Property::Assume && finding.trace.empty())
                    finding.checkedSamples = depth;
            }
            break;
        }
        if (t) encoder.transition(solver, t - 1);
        encoder.assume(solver, t);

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
            auto term = encoder.goal(p, t);
            solver.push();
            solver.add(term);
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
