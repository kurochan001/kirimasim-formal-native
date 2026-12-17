// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "encoding.hpp"
#include "queries.hpp"
#include <algorithm>
#include <stdexcept>

namespace native {
// Keep all assumptions and only the selected assertion for the initialized
// base search. Other checks must not affect its witnesses or budget.
KTarget prepareKInduction(Model &model, std::string_view label) {
    if (model.hasDelayedAssumptions())
        throw std::invalid_argument("k-induction requires same-cycle assumptions");
    std::erase_if(model.properties, [&](const Property &p) {
        return p.kind != Property::Assume && (p.kind != Property::Assert || p.id != label);
    });
    auto it = std::ranges::find(model.properties, Property::Assert, &Property::kind);
    if (it == model.properties.end()) throw std::invalid_argument("expected an assert label");
    auto index = static_cast<std::size_t>(it - model.properties.begin());
    if (it->duration() == 0) return {index, *it};

    // For 1'b1 |=> P the base starts observing P at sample 1. Its step
    // needs only P in the current frame. A history-dependent P would
    // require extra state both here and in the simple-path constraint.
    if (it->duration() == 1 && it->lhs.size() == 1 && it->triggerOffset() == 0 &&
        it->rhs.size() == 1 && !model.usesPast(it->rhs.front().test)) {
        auto trigger = std::get_if<bool>(&model.expressions.at(it->lhs.front().test).value);
        if (trigger && *trigger)
            return {index, {Property::Assert, it->id, {}, {{0, it->rhs.front().test}}}};
    }
    throw std::invalid_argument("expected a same-cycle assertion or 1'b1 |=> P without history");
}

KInduction kInduct(const Model &model, const KTarget &target, int k, const Budget &budget) {
    KInduction result;
    // Check every prefix. A full-length path alone would lose an earlier
    // violation if a later assumption made that prefix impossible to extend.
    auto depth = k + model.properties.at(target.index).firstCheck();
    result.base = search(model, depth, budget);
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    // The step starts in an arbitrary state. A shortest violating path
    // cannot repeat a state, since the intervening loop could be removed.
    for (int t = 0; t <= k; ++t) {
        if (budget.expired(Budget::Clock::now())) {
            result.step.stop = Stop::TotalTimeout;
            return result;
        }
        if (t) encoder.transition(solver, t - 1);
        encoder.assume(solver, t);
        auto fail = encoder.goal(target.step, t);
        solver.add(t == k ? fail : !fail);
    }
    encoder.simplePath(solver, k);
    auto answer = queries.check();
    if (!answer)
        result.step.stop = answer.error();
    else if (*answer == z3::sat)
        result.step.frames = encoder.trace(solver.get_model(), k);
    return result;
}
} // namespace native
