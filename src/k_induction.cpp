// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "encoding.hpp"
#include "queries.hpp"
#include "unknown.hpp"
#include "witness.hpp"
#include <algorithm>
#include <stdexcept>

namespace native {
namespace {
// The form of an assertion that the step checks once every target is due.
Property stepOf(const Model &model, const Property &p) {
    if (std::ranges::any_of(p.attempts(), &Property::open))
        p.reject("a proof requires assertions with an upper bound");
    if (p.others.empty() && p.duration() == 0) return p;
    if (!p.others.empty() || p.firstCheck() != 1 || p.duration() != 1)
        p.reject("expected all assertion clauses due together at sample 0 or 1");

    // Keep the smaller, memoryless step for 1'b1 |=> P when P only
    // reads the current frame. The base still starts at sample 1. A disable
    // condition also looks at the preceding frame.
    if (!p.disable && p.lhs.size() == 1 && p.triggerOffset() == 0 && p.rhs.size() == 1 &&
        !model.history(p.rhs.front().test)) {
        auto trigger = std::get_if<bool>(&model.expressions.at(p.lhs.front().test).value);
        if (trigger && *trigger) return {Property::Assert, p.id, {}, {{0, p.rhs.front().test}}};
    }
    return p;
}

using Facts = std::vector<const Property *>;
// Positions in the list of targets.
using Chosen = std::set<std::size_t>;

// Look for K observations where every target holds, followed by a failure of one.
class Step {
    const Model &model;
    const Property &goal;
    const Facts &targets;
    // What the goal depends on. Only registers in here make two states distinct. A path
    // to a failure that repeats their values can be shortened, whatever the others do.
    const Cone &own;
    const Budget &budget;
    // The step starts in an arbitrary state. A history-dependent check
    // needs one legal predecessor before its K successful observations.
    const int first, end;

    z3::expr path(const Encoder &encoder, const Chosen &assumed) const {
        auto result = encoder.goal(goal, end);
        for (int t = first; t < end; ++t)
            for (auto i : assumed)
                result = result && !encoder.goal(*targets[i], t);
        return result;
    }

    std::optional<Stop> fill(const Encoder &encoder, z3::solver &solver,
                             const Chosen &assumed) const {
        encoder.startAnywhere(solver);
        for (int t = 0; t <= end; ++t) {
            if (auto stop = budget.stopped()) return stop;
            if (t) encoder.transition(solver, t - 1);
            encoder.assume(solver, t);
        }
        solver.add(path(encoder, assumed));
        return {};
    }

    Obligation search(const Cone &cone, const Chosen &assumed) const {
        Obligation result;
        z3::context ctx;
        Encoder encoder(model, ctx, &cone);
        Queries queries(ctx, budget);
        result.stop = fill(encoder, queries.solver, assumed);
        if (result.stop) return result;
        encoder.simplePath(queries.solver, end - first, own);
        auto answer = queries.check();
        if (!answer) {
            result.stop = answer.error();
        } else if (*answer == z3::sat) {
            record(encoder, queries.solver.get_model(), result, end);
            simplify(encoder, queries, result, end);
        }
        return result;
    }

    // Add the values of all other signals. If they have no path of this length, there
    // is none in the whole design either.
    Obligation complete(const Trace &trace, const Chosen &all) const {
        Obligation result;
        z3::context ctx;
        Encoder encoder(model, ctx);
        Queries queries(ctx, budget);
        auto &solver = queries.solver;
        result.stop = fill(encoder, solver, all);
        if (result.stop) return result;
        for (int t = 0; t <= end; ++t)
            solver.add(encoder.matches(trace[static_cast<std::size_t>(t)], t, true, true));
        auto answer = queries.check();
        if (!answer) {
            result.stop = answer.error();
        } else if (*answer == z3::sat) {
            record(encoder, solver.get_model(), result, end);
            simplify(encoder, queries, result, end);
        }
        return result;
    }

  public:
    Step(const Model &model, const KPlan &plan, const Property &goal, const Facts &targets,
         const Cone &own, int k, const Budget &budget)
        : model(model), goal(goal), targets(targets), own(own), budget(budget),
          first(plan.history), end(first + k) {}

    // First assume the targets that depend on nothing outside the cone of the goal.
    Obligation check(Chosen assumed) const {
        // Without the other targets the query is smaller. They matter only if it finds a path.
        auto result = search(own, assumed);
        if (result.unsat()) return result;
        const auto cone = coneOf(model, goal, targets);
        if (!std::ranges::includes(assumed, cone.facts)) {
            assumed.insert(cone.facts.begin(), cone.facts.end());
            result = search(cone, assumed);
        }
        if (result.trace.empty()) return result;
        Chosen all;
        for (std::size_t i = 0; i < targets.size(); ++i)
            all.insert(i);
        if (!cone.isWhole(model) || assumed != all) result = complete(result.trace, all);
        if (!result.trace.empty())
            result.unknownReads = neededReads(
                model, result.trace, result.pulses, std::move(result.unknownReads),
                [&](const Encoder &replayed) { return path(replayed, all); }, budget);
        return result;
    }
};

std::vector<Obligation> checkSteps(const Model &model, const KPlan &plan, int k,
                                   const Budget &budget) {
    Facts targets;
    std::vector<Cone> cones;
    for (const auto &target : plan.targets) {
        targets.push_back(&target.step);
        cones.push_back(coneOf(model, target.step));
    }
    std::vector<Obligation> result;
    for (std::size_t i = 0; i < targets.size(); ++i) {
        Chosen inside;
        for (std::size_t j = 0; j < targets.size(); ++j)
            if (std::ranges::includes(cones[i].signals, cones[j].signals)) inside.insert(j);
        const Step step(model, plan, *targets[i], targets, cones[i], k, budget);
        result.push_back(step.check(std::move(inside)));
    }
    return result;
}
} // namespace

// Keep all assumptions and only the selected assertions for the initialized
// base search. Other checks must not affect its witnesses or budget.
KPlan prepareKInduction(Model &model, const std::vector<std::string> &labels) {
    if (auto p = model.delayedAssumption()) p->reject("induction requires same-cycle assumptions");
    std::erase_if(model.properties, [&](const Property &p) {
        return p.kind != Property::Assume &&
               (p.kind != Property::Assert || !std::ranges::contains(labels, p.id));
    });
    KPlan plan;
    for (std::size_t i = 0; i < model.properties.size(); ++i)
        if (const auto &p = model.properties[i]; p.kind == Property::Assert) {
            plan.targets.push_back({i, stepOf(model, p)});
            plan.firstSample = std::max(plan.firstSample, p.firstCheck());
            plan.history = std::max(plan.history, plan.targets.back().step.firstCheck());
        }
    if (plan.targets.size() != labels.size())
        throw std::invalid_argument("expected an assert label");
    return plan;
}

KInduction kInduct(const Model &model, const KPlan &plan, int k, const Budget &budget) {
    KInduction result;
    // Check every prefix. A full-length path alone would lose an earlier
    // violation if a later assumption made that prefix impossible to extend.
    result.depth = k + plan.firstSample;
    result.base = search(model, result.depth, budget);
    result.steps = checkSteps(model, plan, k, budget);
    if (!result.base.allUnsat() || !std::ranges::all_of(result.steps, &Obligation::unsat))
        return result;

    // The assertions now hold on every legal path. Those that read one sample
    // exclude some states from which no path goes on.
    Facts facts;
    for (const auto &target : plan.targets)
        if (target.step.duration() == 0) facts.push_back(&target.step);
    result.paths = legalPaths(model, facts, budget);
    if (const int end = result.paths->firstIllegal; end >= 0) {
        result.paths.reset();
        result.depth = end + 1;
        result.base = search(model, result.depth, budget);
        if (result.base.allUnsat())
            throw std::logic_error("the bounded search does not confirm the contradiction");
    }
    return result;
}
} // namespace native
