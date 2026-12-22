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
    if (model.hasDisable()) throw std::invalid_argument("k-induction does not support disable iff");
    if (!model.resets.empty())
        throw std::invalid_argument("k-induction does not support asynchronous reset");
    if (!model.outsideReads.empty())
        throw std::invalid_argument("k-induction requires addresses inside each memory");
    auto index = static_cast<std::size_t>(it - model.properties.begin());
    if (it->duration() == 0) return {index, *it};

    if (it->firstCheck() != 1 || it->duration() != 1)
        throw std::invalid_argument("expected all assertion clauses due together at sample 0 or 1");

    // Keep the smaller, memoryless step for 1'b1 |=> P when P only
    // reads the current frame. The base still starts at sample 1.
    if (it->lhs.size() == 1 && it->triggerOffset() == 0 && it->rhs.size() == 1 &&
        !model.usesPast(it->rhs.front().test)) {
        auto trigger = std::get_if<bool>(&model.expressions.at(it->lhs.front().test).value);
        if (trigger && *trigger)
            return {index, {Property::Assert, it->id, {}, {{0, it->rhs.front().test}}}};
    }
    return {index, *it};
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
    // The step starts in an arbitrary state. A history-dependent check
    // needs one legal predecessor before its K successful observations.
    const int first = target.step.firstCheck();
    const int end = first + k;
    for (int t = 0; t <= end; ++t) {
        if (budget.expired(Budget::Clock::now())) {
            result.step.stop = Stop::TotalTimeout;
            return result;
        }
        if (t) encoder.transition(solver, t - 1);
        encoder.assume(solver, t);
        if (t < first) continue;
        auto fail = encoder.goal(target.step, t);
        solver.add(t == end ? fail : !fail);
    }
    encoder.simplePath(solver, first, end);
    auto answer = queries.check();
    if (!answer)
        result.step.stop = answer.error();
    else if (*answer == z3::sat)
        result.step.frames = encoder.trace(solver.get_model(), end);
    return result;
}
} // namespace native
