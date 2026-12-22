// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include "queries.hpp"
#include "unknown.hpp"
#include <algorithm>

namespace native {
namespace {
// A trigger witness includes a legal path through the final consequent.
// In ordinary checking an earlier clause can fail before that edge.
struct Target {
    const Property &p;
    std::size_t index;
    SearchMode mode;

    z3::expr event(const Encoder &encoder, int t) const {
        return mode == SearchMode::Antecedents ? encoder.antecedent(p, t) : encoder.goal(p, t);
    }
};

// The first eight samples have a legal path and exact BMC results. Try to
// discharge the rest of a long bound without changing the bounded verdicts.
// These optional checks have no initial constraints. Inconclusive checks always
// fall back to the original search, whose solver and witnesses stay untouched.
bool canFinishBound(const Model &model, const std::vector<Target> &targets, const Result &prefix,
                    Budget budget) {
    // The extension shortcut is restricted to assumptions on one frame.
    if (model.hasDelayedAssumptions()) return false;
    std::vector<Target> remaining;
    for (const auto &target : targets) {
        const auto &finding = prefix.findings[target.index];
        if (finding.stop || target.p.duration() > 1) return false;
        if (finding.trace.empty()) remaining.push_back(target);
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
        for (const auto &target : remaining)
            goal = goal || target.event(encoder, t);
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
void record(const Encoder &encoder, const z3::model &solution, Finding &finding, int t) {
    finding.trace = encoder.trace(solution, t);
    finding.pulses = encoder.pulses(solution, t);
    finding.unknownReads = encoder.unknownReads(solution, t);
}

// Prefer a path without reset pulses. Otherwise drop each pulse the goal does
// not need. The caller has asserted the goal, and any inconclusive query keeps
// the pulse, so the witness stays valid.
void simplify(const Encoder &encoder, Queries &queries, Finding &finding, int t) {
    auto &solver = queries.solver;
    auto attempt = [&](const std::vector<Pulse> &allowed) {
        solver.push();
        for (const auto &name : encoder.resetInputs())
            for (int i = 0; i <= t; ++i)
                if (std::ranges::none_of(allowed, [&](const Pulse &pulse) {
                        return pulse.input == name && pulse.sample == i;
                    }))
                    solver.add(!encoder.pulse(name, i));
        auto answer = queries.check();
        bool found = answer && *answer == z3::sat;
        if (found) record(encoder, solver.get_model(), finding, t);
        solver.pop();
        return found;
    };
    if (finding.pulses.empty() || attempt({})) return;
    for (const auto &pulse : std::vector(finding.pulses)) {
        auto rest = finding.pulses;
        std::erase_if(rest, [&](const Pulse &other) {
            return other.input == pulse.input && other.sample == pulse.sample;
        });
        if (rest.size() < finding.pulses.size()) attempt(rest);
    }
}

// Keep only the unknown values that the witness needs. Replay its inputs, first
// state and pulses, and ask whether another value changes a later state, breaks
// an assumption or loses the goal. An inconclusive query keeps the value.
void dropIrrelevantReads(const Model &model, const Target &target, Finding &finding, int end,
                         const Budget &budget) {
    if (finding.unknownReads.empty()) return;
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    auto same = target.event(encoder, end);
    for (int t = 0; t <= end; ++t) {
        const auto &frame = finding.trace.at(static_cast<std::size_t>(t));
        solver.add(encoder.matches(frame, t, true, t == 0));
        if (t) {
            encoder.transition(solver, t - 1);
            same = same && encoder.matches(frame, t, false, true);
        }
        for (const auto &name : encoder.resetInputs()) {
            bool pulsed = std::ranges::any_of(finding.pulses, [&](const Pulse &pulse) {
                return pulse.input == name && pulse.sample == t;
            });
            solver.add(pulsed ? encoder.pulse(name, t) : !encoder.pulse(name, t));
        }
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume && t >= p.firstCheck())
                same = same && encoder.holds(p, t);
    }
    solver.add(!same);
    auto holdsWith = [&](const std::vector<UnknownRead> &fixed) {
        solver.push();
        for (const auto &read : fixed)
            solver.add(encoder.matches(read));
        auto answer = queries.check();
        solver.pop();
        return answer && *answer == z3::unsat;
    };
    if (holdsWith({})) {
        finding.unknownReads.clear();
        return;
    }
    for (std::size_t i = 0; i < finding.unknownReads.size();) {
        auto rest = finding.unknownReads;
        rest.erase(rest.begin() + static_cast<std::ptrdiff_t>(i));
        if (holdsWith(rest))
            finding.unknownReads = std::move(rest);
        else
            ++i;
    }
}

// Prefer a path that is the same for every value read outside a memory, as
// simulation shows X there. Otherwise list the values that the witness needs.
void refine(const Model &model, const Encoder &encoder, Queries &queries, const Target &target,
            Finding &finding, int t, const Budget &budget) {
    if (!finding.unknownReads.empty()) {
        auto &solver = queries.solver;
        Known known(model, encoder, solver.ctx());
        solver.push();
        solver.add(known.goal(target.p, t, target.mode == SearchMode::Antecedents));
        for (int i = 0; i <= t; ++i) {
            solver.add(known.assumptions(i));
            if (i < t) solver.add(known.transition(i));
        }
        auto answer = queries.check();
        bool found = answer && *answer == z3::sat;
        if (found) {
            record(encoder, solver.get_model(), finding, t);
            simplify(encoder, queries, finding, t);
            finding.unknownReads.clear();
        }
        solver.pop();
        if (found) return;
    }
    simplify(encoder, queries, finding, t);
    dropIrrelevantReads(model, target, finding, t, budget);
}
} // namespace

Result search(const Model &model, int depth, const Budget &budget, SearchMode mode) {
    std::vector<Target> targets;
    for (std::size_t i = 0; i < model.properties.size(); ++i) {
        const auto &p = model.properties[i];
        if (mode == SearchMode::Properties ? p.kind != Property::Assume : p.hasAntecedent())
            targets.push_back({p, i, mode});
    }
    if (targets.empty()) return {};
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
        if (t == 8 && depth >= 32 && canFinishBound(model, targets, result, budget)) {
            for (const auto &target : targets) {
                auto &finding = result.findings[target.index];
                if (finding.trace.empty()) finding.checkedSamples = depth;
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
        for (const auto &target : targets) {
            auto &finding = result.findings[target.index];
            if (!finding.trace.empty() || finding.stop) continue;
            auto first =
                mode == SearchMode::Antecedents ? target.p.duration() : target.p.firstCheck();
            if (t < first) {
                finding.checkedSamples = t + 1;
                continue;
            }
            auto term = target.event(encoder, t);
            solver.push();
            solver.add(term);
            auto answer = queries.check();
            if (answer && *answer == z3::sat) {
                record(encoder, solver.get_model(), finding, t);
                refine(model, encoder, queries, target, finding, t, budget);
            }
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
        // Only the primary pass needs path feasibility for the entire bound.
        if (mode == SearchMode::Antecedents &&
            std::ranges::all_of(targets, [&](const Target &target) {
                const auto &f = result.findings[target.index];
                return !f.trace.empty() || f.stop.has_value();
            }))
            break;
    }
    return result;
}
} // namespace native
