// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"

namespace native {
Result search(const Model &model, int depth) {
    z3::context ctx;
    Encoder encoder(model, ctx);
    z3::solver solver(ctx);
    solver.set("timeout", 3000u);
    encoder.initialize(solver);

    Result result;
    result.witnesses.resize(model.properties.size());
    for (int t = 0; t < depth; ++t) {
        if (t) encoder.transition(solver, t - 1);
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume) solver.add(encoder.holds(p, t));

        // Earlier witnesses remain valid if no legal path reaches this sample.
        auto paths = solver.check();
        if (paths == z3::unknown) {
            result.pending = true;
            break;
        }
        if (paths == z3::unsat) {
            result.firstIllegal = t;
            break;
        }
        for (std::size_t i = 0; i < model.properties.size(); ++i) {
            const auto &p = model.properties[i];
            auto &trace = result.witnesses[i];
            if (p.kind == Property::Assume || !trace.empty() || (p.delayed && !t)) continue;
            auto term = encoder.holds(p, t);
            solver.push();
            solver.add(p.kind == Property::Assert ? !term : term);
            auto answer = solver.check();
            if (answer == z3::sat) trace = encoder.trace(solver.get_model(), t);
            solver.pop();
            if (answer == z3::unknown) result.pending = true;
        }
        if (result.pending) break;
    }
    return result;
}
} // namespace native
