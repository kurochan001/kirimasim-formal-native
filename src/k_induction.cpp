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
    // Keep the smaller, memoryless step for 1'b1 ##N P when P only reads the current
    // frame. The base still starts at sample N. A disable condition also looks at the
    // frames before.
    auto always = [&](const TimedTest &part) {
        return model.isConstant(part.test) && model.valueAtStart(part.test).value_or(0) != 0;
    };
    if (p.others.empty() && p.duration() && !p.disable && std::ranges::all_of(p.lhs, always) &&
        p.rhs.size() == 1 && !model.history(p.rhs.front().test))
        return {Property::Assert, p.id, {}, {{0, p.rhs.front().test}}};
    return p;
}

// Which values of the variables can make a formula false, seen from the outside. A variable that
// only appears positively needs a 0.
class Signs {
    std::set<std::pair<unsigned, bool>> seen;

    void visit(const z3::expr &term, bool positive) {
        if (!seen.emplace(term.id(), positive).second || !term.is_app()) return;
        const auto kind = term.decl().decl_kind();
        const bool same = kind == Z3_OP_AND || kind == Z3_OP_OR;
        for (unsigned i = 0; i < term.num_args(); ++i) {
            const bool flips = kind == Z3_OP_NOT || (kind == Z3_OP_IMPLIES && i == 0);
            const bool branch = kind == Z3_OP_ITE && i > 0 && term.is_bool();
            if (same || flips || branch || kind == Z3_OP_IMPLIES) {
                visit(term.arg(i), positive != flips);
            } else {
                visit(term.arg(i), true);
                visit(term.arg(i), false);
            }
        }
    }

  public:
    explicit Signs(const z3::expr &formula) { visit(formula, true); }
    bool has(const z3::expr &variable, bool positive) const {
        return seen.contains({variable.id(), positive});
    }
};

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
    // The step starts in an arbitrary state. Checks that read earlier samples need that
    // many legal predecessors before their K successful observations.
    const int first, end;
    // The comparisons that an X can reach. The second list has those that only properties read.
    std::vector<std::size_t> comparisons, harmless;

    // A target that holds on every legal path holds for each result of a comparison with X. The
    // state at a sample does not depend on the results there, so the same path with another
    // result is legal as well unless an assumption reads it. Without this the step could always
    // choose the result that makes its assumptions true.
    z3::expr holdsForAll(const Encoder &encoder, const Property &target, int t) const {
        auto &ctx = encoder.context();
        const auto holds = !encoder.goal(target, t);
        if (comparisons.empty()) return holds;
        std::set<unsigned> open;
        auto vary = [&](std::size_t read, int i) {
            open.insert(encoder.unknown(read, i).id());
            for (const auto &moment : encoder.otherMoments(i))
                open.insert(encoder.unknown(read, i, moment).id());
        };
        for (auto read : comparisons)
            vary(read, t);
        for (auto read : harmless)
            for (int i = 0; i < t; ++i)
                vary(read, i);
        z3::expr_vector results(ctx);
        for (const auto &term : constantsOf(holds))
            if (open.contains(term.id())) results.push_back(term);
        if (results.empty()) return holds;
        auto rule = holds;
        for (int i = 0; i <= t; ++i)
            rule = rule || !formula(ctx, [&](auto &s) { encoder.assume(s, i); });
        const Signs signs(rule);
        // A result with one sign gets the value that can do harm. The others get the same value
        // except for at most one of them, which covers every choice for up to three.
        std::vector<unsigned> mixed;
        for (unsigned i = 0; i < results.size(); ++i)
            if (signs.has(results[static_cast<int>(i)], false) &&
                signs.has(results[static_cast<int>(i)], true))
                mixed.push_back(i);
        auto all = holds;
        auto add = [&](bool most, std::optional<unsigned> except) {
            z3::expr_vector values(ctx);
            for (unsigned i = 0; i < results.size(); ++i) {
                const auto &term = results[static_cast<int>(i)];
                const bool both = std::ranges::contains(mixed, i);
                values.push_back(ctx.bool_val(both ? most != (except == i)
                                                   : signs.has(term, false)));
            }
            auto one = rule;
            all = all && one.substitute(results, values);
        };
        for (bool most : {false, true}) {
            add(most, std::nullopt);
            for (auto i : mixed)
                add(most, i);
        }
        return all;
    }

    z3::expr path(const Encoder &encoder, const Chosen &assumed) const {
        auto result = encoder.goal(goal, end);
        for (int t = first; t < end; ++t)
            for (auto i : assumed)
                result = result && holdsForAll(encoder, *targets[i], t);
        return result;
    }

    std::optional<Stop> fill(const Encoder &encoder, Formulas &solver,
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
            record(encoder, queries.model(), result, end);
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
            record(encoder, queries.model(), result, end);
            simplify(encoder, queries, result, end);
        }
        return result;
    }

  public:
    Step(const Model &model, const KPlan &plan, const Property &goal, const Facts &targets,
         const Cone &own, int k, const Budget &budget)
        : model(model), goal(goal), targets(targets), own(own), budget(budget),
          first(plan.history), end(first + k) {
        const auto needed = model.needed({}, true);
        for (std::size_t i = 0; i < model.outsideReads.size(); ++i) {
            if (model.outsideReads[i].comparison.empty()) continue;
            comparisons.push_back(i);
            if (!needed[model.outsideReads[i].value]) harmless.push_back(i);
        }
    }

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
                model, Start::Any, result.trace, result.pulses, std::move(result.unknownReads),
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
    // A checked assumption must also be proved when the user names another target.
    std::set<std::string> targets(labels.begin(), labels.end());
    targets.insert(model.checkedAssumptions.begin(), model.checkedAssumptions.end());
    std::erase_if(model.properties, [&](const Property &p) {
        return p.kind != Property::Assume &&
               (p.kind != Property::Assert || !targets.contains(p.id));
    });
    separateClocks(model);
    KPlan plan;
    plan.proof = model;
    addHelpers(plan.proof);
    for (std::size_t i = 0; i < model.properties.size(); ++i)
        if (const auto &p = model.properties[i]; p.kind == Property::Assert) {
            plan.targets.push_back({i, stepOf(plan.proof, plan.proof.properties[i])});
            plan.firstSample = std::max(plan.firstSample, p.lastDue());
            plan.history = std::max(plan.history, plan.targets.back().step.lastDue());
        }
    if (plan.targets.size() != targets.size())
        throw std::invalid_argument("expected an assert label");
    return plan;
}

KInduction kInduct(const Model &model, const KPlan &plan, int k, const Budget &budget) {
    KInduction result;
    // Check every prefix. A full-length path alone would lose an earlier
    // violation if a later assumption made that prefix impossible to extend.
    result.depth = k + plan.firstSample;
    result.base = search(model, result.depth, budget);
    result.steps = checkSteps(plan.proof, plan, k, budget);
    if (!result.base.allUnsat() || !std::ranges::all_of(result.steps, &Obligation::unsat))
        return result;

    // The assertions now hold on every legal path. Those that read one sample
    // exclude some states from which no path goes on.
    Facts facts;
    for (const auto &target : plan.targets)
        if (target.step.lastDue() == 0) facts.push_back(&target.step);
    result.paths = legalPaths(plan.proof, facts, plan.firstSample, budget);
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
