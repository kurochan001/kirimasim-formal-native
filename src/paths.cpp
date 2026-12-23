// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "paths.hpp"
#include "unknown.hpp"
#include "witness.hpp"
#include <algorithm>
#include <unordered_set>

namespace native {
namespace {
z3::solver basicSolver(z3::context &ctx) { return z3::solver(ctx, z3::solver::simple()); }

// Does a legal path from an initial state reach sample 1?
bool starts(const Model &model, const Budget &budget) {
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(budget, basicSolver(ctx));
    encoder.initialize(queries.solver);
    encoder.assume(queries.solver, 0);
    encoder.transition(queries.solver, 0);
    encoder.assume(queries.solver, 1);
    const auto answer = queries.check();
    return answer && *answer == z3::sat;
}

// Collect values of the next inputs until one of them continues every legal
// sample. The final query has no quantifier, so any solver can repeat it.
std::string continuation(const Model &model, const std::vector<Property> &facts,
                         const Budget &budget) {
    constexpr int maxChoices = 32;
    z3::context ctx;
    Encoder encoder(model, ctx);
    const auto step = formula(ctx, [&](auto &s) { encoder.transition(s, 0); });
    const auto legal = formula(ctx, [&](auto &s) { encoder.assume(s, 1); });

    // The next sample also chooses pulses and values from outside a memory.
    z3::expr_vector before(ctx), states(ctx), choices(ctx);
    std::unordered_set<std::string> registers;
    for (const auto &[name, type] : model.states) {
        states.push_back(encoder.value(name, 1));
        registers.insert(states.back().decl().name().str());
    }
    for (const auto &term : constantsOf(step && legal)) {
        const auto name = term.decl().name().str();
        if (!name.ends_with("@1"))
            before.push_back(term);
        else if (!registers.contains(name))
            choices.push_back(term);
    }

    Queries stuck(budget, basicSolver(ctx)), successor(budget, basicSolver(ctx));
    for (const auto &fact : facts)
        stuck.solver.add(encoder.holds(fact, 0));
    encoder.startAnywhere(stuck.solver);
    encoder.assume(stuck.solver, 0);
    successor.solver.add(step && legal);
    for (int i = 0; i <= maxChoices; ++i) {
        auto answer = stuck.check();
        if (!answer) return {};
        if (*answer == z3::unsat) return "(set-logic QF_BV)\n" + stuck.solver.to_smt2();
        auto sample = stuck.solver.get_model();
        successor.solver.push();
        for (const auto &term : before)
            successor.solver.add(term == sample.eval(term, true));
        answer = successor.check();
        // This sample may be unreachable, so it does not settle the question.
        if (!answer || *answer == z3::unsat) return {};
        auto next = successor.solver.get_model();
        successor.solver.pop();

        z3::expr_vector from(ctx), to(ctx);
        for (const auto &term : choices) {
            from.push_back(term);
            to.push_back(next.eval(term, true));
        }
        // A reset at the next sample changes the state there, so each choice has its own.
        if (!model.resets.empty())
            for (const auto &term : states) {
                from.push_back(term);
                auto name = term.decl().name().str() + "#" + std::to_string(i);
                to.push_back(ctx.constant(name.c_str(), term.get_sort()));
            }
        auto taken = step, allowed = legal;
        if (i == 0 || !model.resets.empty()) stuck.solver.add(taken.substitute(from, to));
        stuck.solver.add(!allowed.substitute(from, to));
    }
    return {};
}

z3::expr sameSample(const Model &model, const Encoder &encoder, int a, int b) {
    z3::expr_vector parts(encoder.context());
    for (const auto *group : {&model.inputs, &model.states})
        for (const auto &[name, type] : *group)
            parts.push_back(encoder.value(name, a) == encoder.value(name, b));
    return z3::mk_and(parts);
}

// Extend a path until it repeats a sample or no path is left.
void follow(const Model &model, const Budget &budget, LegalPaths &result) {
    constexpr int maxSamples = 256;
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    encoder.initialize(solver);
    for (int t = 0; t < maxSamples; ++t) {
        if (t) encoder.transition(solver, t - 1);
        encoder.assume(solver, t);
        auto answer = queries.check();
        if (answer && *answer == z3::unsat) {
            result.firstIllegal = t;
            return;
        }
        if (answer) {
            result.checkedSamples = t + 1;
            solver.push();
            z3::expr_vector repeats(ctx);
            for (int i = 0; i < t; ++i)
                repeats.push_back(sameSample(model, encoder, i, t));
            solver.add(z3::mk_or(repeats));
            answer = queries.check();
        }
        if (!answer) {
            result.stop = answer.error();
            return;
        }
        if (*answer == z3::sat) {
            auto &loop = result.loop;
            record(encoder, solver.get_model(), loop, t);
            simplify(encoder, queries, loop, t);
            const auto first = std::ranges::find(loop.trace, loop.trace.back());
            result.loopStart = static_cast<int>(first - loop.trace.begin());
            auto event = [&](const Encoder &replayed) {
                return sameSample(model, replayed, result.loopStart, t);
            };
            loop.unknownReads = neededReads(model, loop.trace, loop.pulses,
                                            std::move(loop.unknownReads), event, budget);
            return;
        }
        solver.pop();
    }
}
} // namespace

LegalPaths legalPaths(const Model &model, const std::vector<Property> &facts,
                      const Budget &budget) {
    LegalPaths result;
    // If no sample is legal, every one of them has a successor for no reason.
    if (starts(model, budget)) result.formula = continuation(model, facts, budget);
    if (result.formula.empty()) follow(model, budget, result);
    return result;
}
} // namespace native
