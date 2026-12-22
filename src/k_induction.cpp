// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "encoding.hpp"
#include "queries.hpp"
#include "unknown.hpp"
#include <algorithm>
#include <stdexcept>

namespace native {
namespace {
// The form of an assertion that the step checks once every target is due.
Property stepOf(const Model &model, const Property &p) {
    if (p.duration() == 0) return p;
    if (p.firstCheck() != 1 || p.duration() != 1)
        throw std::invalid_argument("expected all assertion clauses due together at sample 0 or 1");

    // Keep the smaller, memoryless step for 1'b1 |=> P when P only
    // reads the current frame. The base still starts at sample 1.
    if (p.lhs.size() == 1 && p.triggerOffset() == 0 && p.rhs.size() == 1 &&
        !model.usesPast(p.rhs.front().test)) {
        auto trigger = std::get_if<bool>(&model.expressions.at(p.lhs.front().test).value);
        if (trigger && *trigger) return {Property::Assert, p.id, {}, {{0, p.rhs.front().test}}};
    }
    return p;
}

// Look for K observations where every target holds, followed by a failure of one.
Obligation checkStep(const Model &model, const KPlan &plan, const Property &goal, int k,
                     const Budget &budget) {
    Obligation result;
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    // The step starts in an arbitrary state. A history-dependent check
    // needs one legal predecessor before its K successful observations.
    const int first = plan.history;
    const int end = first + k;
    for (int t = 0; t <= end; ++t) {
        if (budget.expired(Budget::Clock::now())) {
            result.stop = Stop::TotalTimeout;
            return result;
        }
        if (t) encoder.transition(solver, t - 1);
        encoder.assume(solver, t);
        if (t < first) continue;
        if (t == end)
            solver.add(encoder.goal(goal, t));
        else
            for (const auto &target : plan.targets)
                solver.add(!encoder.goal(target.step, t));
    }
    encoder.simplePath(solver, first, end, plan.earlierReads);
    auto answer = queries.check();
    if (!answer) {
        result.stop = answer.error();
    } else if (*answer == z3::sat) {
        auto solution = solver.get_model();
        result.frames = encoder.trace(solution, end);
        auto path = [&](const Encoder &replayed) {
            auto same = replayed.goal(goal, end);
            for (int t = first; t < end; ++t)
                for (const auto &target : plan.targets)
                    same = same && !replayed.goal(target.step, t);
            return same;
        };
        result.unknownReads = neededReads(model, result.frames, {},
                                          encoder.unknownReads(solution, end), path, budget);
    }
    return result;
}
} // namespace

// Keep all assumptions and only the selected assertions for the initialized
// base search. Other checks must not affect its witnesses or budget.
KPlan prepareKInduction(Model &model, const std::vector<std::string> &labels) {
    if (model.hasDelayedAssumptions())
        throw std::invalid_argument("k-induction requires same-cycle assumptions");
    std::erase_if(model.properties, [&](const Property &p) {
        return p.kind != Property::Assume &&
               (p.kind != Property::Assert || !std::ranges::contains(labels, p.id));
    });
    KPlan plan;
    for (std::size_t i = 0; i < model.properties.size(); ++i)
        if (const auto &p = model.properties[i]; p.kind == Property::Assert) {
            plan.targets.push_back({i, stepOf(model, p)});
            plan.firstSample = std::max(plan.firstSample, p.firstCheck());
            const auto &step = plan.targets.back().step;
            plan.history = std::max(plan.history, step.firstCheck());
            // An antecedent can lie one sample before the check, where it needs no $past.
            for (const auto &part : step.lhs)
                plan.earlierReads.merge(
                    model.outsideReadsOf(part.test, part.offset == step.duration()));
            for (const auto &part : step.rhs)
                plan.earlierReads.merge(model.outsideReadsOf(part.test, true));
        }
    if (plan.targets.size() != labels.size())
        throw std::invalid_argument("expected an assert label");
    if (model.hasDisable()) throw std::invalid_argument("k-induction does not support disable iff");
    if (!model.resets.empty())
        throw std::invalid_argument("k-induction does not support asynchronous reset");
    return plan;
}

KInduction kInduct(const Model &model, const KPlan &plan, int k, const Budget &budget) {
    KInduction result;
    // Check every prefix. A full-length path alone would lose an earlier
    // violation if a later assumption made that prefix impossible to extend.
    result.base = search(model, k + plan.firstSample, budget);
    for (const auto &target : plan.targets)
        result.steps.push_back(checkStep(model, plan, target.step, k, budget));
    return result;
}
} // namespace native
