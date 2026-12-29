// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include "queries.hpp"
#include "unknown.hpp"
#include "witness.hpp"
#include <algorithm>
#include <memory>

namespace native {
namespace {
// A trigger witness includes a legal path through the final consequent.
// In ordinary checking an earlier clause can fail before that edge.
struct Target {
    const Property &p;
    std::size_t index;
    SearchMode mode;
    Endings endings;
    // Only paths on which no moment between two samples can cancel the attempt.
    bool always = false;
    // Only paths with this value of Model::balanced. A simulator can show those with false.
    std::optional<bool> balanced = std::nullopt;

    z3::expr event(const Encoder &encoder, int t) const {
        const auto result = mode == SearchMode::Antecedents ? encoder.antecedent(p, t, always)
                                                            : encoder.goal(p, t, always);
        return balanced ? result && encoder.isBalanced(*balanced) : result;
    }
};

// Goals that share a solver, with only the part of the design that can influence them.
struct Group {
    const Cone &cone;
    Encoder encoder;
    Queries queries;
    // Goals that were not reached so far and have no gap.
    std::vector<const Target *> open;

    Group(const Model &model, const Cone &cone, const Queries &other)
        : cone(cone), encoder(model, other.solver.ctx(), &cone, true), queries(other) {}

    // Extend the paths to a sample, including its assumptions.
    void reach(int t) {
        auto &solver = queries.solver;
        if (!samples) encoder.initialize(solver);
        for (; samples <= t; ++samples) {
            if (samples) encoder.transition(solver, samples - 1);
            encoder.assume(solver, samples);
        }
    }

  private:
    int samples = 0;
};

// The first eight samples have a legal path and exact BMC results. Try to
// discharge the rest of a long bound without changing the bounded verdicts.
// These optional checks have no initial constraints. Inconclusive checks always
// fall back to the original search, whose solvers and witnesses stay untouched.
// Together they may do as much work as the search did for the first samples, or about
// 0.1 s for a small design, so that a failed attempt stays cheap. A time limit would
// give up on a busy machine.
class BoundShortcut {
    const Model &model;
    unsigned allowance;
    z3::context ctx;
    Queries first;

    std::optional<z3::check_result> check(Queries &queries) {
        // Zero would mean no limit.
        const auto used = first.work();
        queries.limitWork(used < allowance ? allowance - used : 1u);
        auto answer = queries.check();
        return answer ? std::optional(*answer) : std::nullopt;
    }

    // The words of such a memory have no value of their own at a later sample.
    bool hasLargeMemory(const Cone &cone) const {
        return std::ranges::any_of(model.large, [&](const auto &memory) {
            return cone.signals.contains(memory.first);
        });
    }

  public:
    BoundShortcut(const Model &model, unsigned allowance, const Budget &budget)
        : model(model), allowance(allowance), first(ctx, budget) {}

    // Updates are total. Every legal frame must admit an extension, otherwise
    // even an already satisfied set of covers could hide a later first_illegal.
    bool pathsContinue(const Cone &legality) {
        // The extension shortcut is restricted to assumptions on one frame.
        if (model.delayedAssumption() || hasLargeMemory(legality)) return false;
        Encoder encoder(model, ctx, &legality);
        Queries queries(first);
        auto &solver = queries.solver;
        encoder.assume(solver, 0);
        encoder.transition(solver, 0);
        encoder.repeatInputs(solver, 0);
        auto illegal = ctx.bool_val(false);
        for (auto index : legality.assumptions)
            illegal = illegal || !encoder.holds(model.properties[index], 1);
        solver.add(illegal);
        return check(queries) == z3::unsat;
    }

    // No first hit can follow k hit-free samples (k = 1..4). Frame zero
    // supplies the history for a delayed assertion ending at frame one.
    bool staysClear(const Group &group) {
        auto late = [](const Target *target) {
            return std::ranges::any_of(target->p.attempts(),
                                       [](auto attempt) {
                                           return attempt->open || attempt->duration() > 1;
                                       });
        };
        // Nor do the samples of these checks come after the first ones of the design.
        auto early = [](const Target *target) { return target->p.readsBefore; };
        if (std::ranges::any_of(group.open, late) || std::ranges::any_of(group.open, early) ||
            hasLargeMemory(group.cone)) return false;
        Encoder encoder(model, ctx, &group.cone);
        Queries queries(first);
        auto &solver = queries.solver;
        auto hit = [&](int t) {
            auto goal = ctx.bool_val(false);
            for (auto target : group.open)
                goal = goal || target->event(encoder, t);
            return goal;
        };
        encoder.assume(solver, 0);
        encoder.transition(solver, 0);
        encoder.assume(solver, 1);
        for (int k = 1; k <= 4; ++k) {
            solver.add(!hit(k));
            encoder.transition(solver, k);
            encoder.assume(solver, k + 1);
            solver.push();
            solver.add(hit(k + 1));
            auto result = check(queries);
            solver.pop();
            if (!result) return false;
            if (*result == z3::unsat) return true;
        }
        return false;
    }
};

// Prefer a path that is the same for every value read outside a memory, as
// simulation shows X there. Otherwise list the values that the witness needs.
// The path has none of the endings in "avoided", and other values must not lead to one.
void refine(const Model &model, const Encoder &encoder, Known &known, Queries &queries,
            const Target &target, const Endings &avoided, Finding &finding, int t,
            const Budget &budget) {
    if (!finding.unknownReads.empty()) {
        auto &solver = queries.solver;
        solver.push();
        solver.add(known.path(target.p, t, target.mode == SearchMode::Antecedents) &&
                   avoided.isFree(known, encoder.context(), t));
        auto answer = queries.check();
        bool found = answer && *answer == z3::sat;
        if (found) {
            record(encoder, queries.model(), finding, t, &target.endings);
            simplify(encoder, queries, finding, t, &target.endings);
            finding.unknownReads.clear();
        }
        solver.pop();
        if (found) return;
    }
    simplify(encoder, queries, finding, t, &target.endings);
    auto event = [&](const Encoder &replayed) {
        return target.event(replayed, t) && avoided.isFree(replayed, t);
    };
    finding.unknownReads = neededReads(model, Start::Initial, finding.trace, finding.pulses,
                                       std::move(finding.unknownReads), event, budget);
}
} // namespace

bool Result::allUnsat() const {
    return firstIllegal < 0 && !pathStop &&
           std::ranges::all_of(findings, [](const Finding &finding) {
               return finding.trace.empty() && !finding.stop;
           });
}

namespace {
// A measurement covers the work at one sample, including retries and any witness
// completion. The shared solver and the goal solvers all refer to the search's budget.
class Measurement {
    Budget &budget;
    int sample;
    Budget::Clock::time_point start{};

  public:
    Measurement(Budget &budget, Metrics &metrics, int sample = -1)
        : budget(budget), sample(sample) {
        if (!budget.profile) return;
        budget.active = &metrics;
        start = Budget::Clock::now();
    }

    ~Measurement() {
        if (auto *stats = std::exchange(budget.active, nullptr)) {
            const auto duration = Budget::Clock::now() - start;
            stats->elapsed += duration;
            if (sample >= 0 && (duration > stats->longest || stats->slowestSample < 0)) {
                stats->longest = duration;
                stats->slowestSample = sample;
            }
        }
    }
};

class Search {
    const Model &model;
    const int depth;
    Budget budget;
    const SearchMode mode;
    std::vector<Target> targets;
    Partition parts;
    z3::context ctx;
    Queries first; // Only starts the solvers of the groups.
    std::vector<std::unique_ptr<Group>> groups;
    // Tells whether a path is legal. The solvers with goals are faster without this
    // question, for which they would have to find values for everything they have.
    Group legality;
    // How the assumptions that share no signal with a goal hold up to the present sample.
    std::optional<Witness> rest;
    // The whole design, once there is a witness, with its constraints for each sample.
    std::optional<Encoder> encoder;
    std::optional<Known> known;
    std::vector<z3::expr> path;
    std::optional<Queries> whole;
    int wholeSamples = 0;
    // Whether looking for a path on which nothing ends the simulation has been fast enough.
    bool avoidsEndings = true;
    unsigned questions = 0;
    bool finished = false;
    Result result;

    // The solver of a group chose a path for its part of the design. Since the other
    // assumptions share no signal with it, the rest of a legal path always fits. With all
    // inputs fixed the other registers follow, so that nothing is left to search for.
    std::expected<Witness, Stop> complete(const Target &target, const Cone &cone,
                                          const Witness &part, int t) {
        if (!encoder) encoder.emplace(model, ctx);
        while (path.size() <= static_cast<std::size_t>(t))
            path.push_back(formula(ctx, [&](auto &solver) {
                const int sample = static_cast<int>(path.size());
                if (sample)
                    encoder->transition(solver, sample - 1);
                else
                    encoder->initialize(solver);
                encoder->assume(solver, sample);
            }));
        // Remove the known values first. The solver is slow with thousands of them.
        const auto steps = z3::tactic(ctx, "propagate-values") & z3::tactic(ctx, "solve-eqs") &
                           z3::tactic(ctx, "smt");
        Queries queries(first, [&] { return steps.mk_solver(); });
        auto &solver = queries.solver;
        auto signals = cone.signals;
        signals.insert(legality.cone.signals.begin(), legality.cone.signals.end());
        encoder->quiet(solver, t, signals);
        auto pulses = part.pulses;
        std::erase_if(pulses, [&](const Pulse &p) { return !cone.signals.contains(p.input); });
        std::ranges::copy_if(rest->pulses, std::back_inserter(pulses), [&](const Pulse &p) {
            return !cone.signals.contains(p.input);
        });
        encoder->pulseOnly(solver, pulses, t);
        for (int i = 0; i <= t; ++i) {
            // The words of a large memory follow from those at the start.
            auto own = part.trace[i], others = rest->trace[i];
            if (i) std::erase_if(own, [&](auto &one) { return model.largeWord(one.first); });
            std::erase_if(others, [&](const auto &entry) {
                const auto word = model.largeWord(entry.first);
                return word ? i || cone.signals.contains(word->memory)
                            : cone.signals.contains(entry.first);
            });
            solver.add(encoder->matches(own, i, true, true));
            solver.add(encoder->matches(others, i, true, true));
        }
        for (int i = 0; i <= t; ++i)
            solver.add(path[static_cast<std::size_t>(i)]);
        solver.add(target.event(*encoder, t));
        auto answer = queries.check();
        if (!answer) return std::unexpected(answer.error());
        if (*answer != z3::sat) throw std::logic_error("witness does not fit the design");
        Witness witness;
        const auto solution = queries.model();
        record(*encoder, solution, witness, t, &target.endings);
        // Often the path is already the same for all of these values.
        if (!witness.unknownReads.empty()) {
            if (!known) known.emplace(model, *encoder, ctx);
            auto same = known->path(target.p, t, mode == SearchMode::Antecedents);
            // They must not lead to an end of the simulation that this path does not have.
            if (!witness.end && !witness.isBalanced(model))
                same = same && target.endings.isFree(*known, ctx, t);
            if (solution.eval(same, true).is_true()) witness.unknownReads.clear();
        }
        return witness;
    }

    // Record a hit that the solver of a group has found.
    std::optional<Stop> add(const Target &target, Group &group, Witness &part, int t) {
        if (!rest)
            record(legality.encoder, legality.queries.model(), rest.emplace(), t);
        auto witness = complete(target, group.cone, part, t);
        if (!witness) return witness.error();
        auto &finding = result.findings[target.index];
        static_cast<Witness &>(finding) = *witness;
        if (witness->end || !witness->unknownReads.empty()) {
            improve(target, finding, t);
        } else if (!witness->pulses.empty()) {
            // The hit counts from here on, even if the run ends while pulses are removed.
            auto &solver = group.queries.solver;
            solver.push();
            solver.add(target.event(group.encoder, t));
            simplify(group.encoder, group.queries, part, t);
            solver.pop();
            simplify(legality.encoder, legality.queries, *rest, t);
            witness = complete(target, group.cone, part, t);
            if (!witness) return std::nullopt;
            auto simpler = finding;
            static_cast<Witness &>(simpler) = *witness;
            // Another path without these pulses may do without the unknown values as well.
            if (simpler.end || !simpler.unknownReads.empty()) improve(target, simpler, t);
            if (!simpler.end && simpler.unknownReads.empty()) finding = std::move(simpler);
        }
        return std::nullopt;
    }

    // Only the whole design shows whether another value changes some register, or whether
    // something ends the simulation. That is worse than an unknown value, because then nobody
    // sees the goal at all.
    void improve(const Target &target, Finding &finding, int t) {
        if (!whole) whole.emplace(first);
        if (!known) known.emplace(model, *encoder, ctx);
        auto &solver = whole->solver;
        for (; wholeSamples <= t; ++wholeSamples)
            solver.add(path[static_cast<std::size_t>(wholeSamples)]);
        solver.push();
        solver.add(target.event(*encoder, t));
        // The goal need not depend on the order of the clocks, but the path keeps it.
        if (!model.balanced.empty())
            solver.add(encoder->isBalanced(finding.isBalanced(model)));
        auto avoided = target.endings;
        if (finding.isBalanced(model))
            avoided.clear();
        else if (finding.end)
            avoided = avoidEndings(target, finding, t);
        solver.add(avoided.isFree(*encoder, t));
        refine(model, *encoder, *known, *whole, target, avoided, finding, t, budget);
        solver.pop();
    }

    // Look for a path on which nothing ends the simulation, or else only what has to. Returns
    // what the path does without.
    Endings avoidEndings(const Target &target, Finding &finding, int t) {
        auto &solver = whole->solver;
        auto avoided = target.endings;
        std::vector<z3::expr> names;
        for (std::size_t i = 0; i < avoided.size(); ++i) {
            names.push_back(ctx.bool_const(("question!" + std::to_string(questions++)).c_str()));
            solver.add(z3::implies(names.back(), avoided.isFree(*encoder, i, t)));
        }
        while (avoidsEndings && !names.empty()) {
            z3::expr_vector asked(ctx);
            for (const auto &name : names)
                asked.push_back(name);
            const auto answer = whole->check(asked);
            avoidsEndings = answer.has_value();
            if (!answer) break;
            if (*answer == z3::sat) {
                record(*encoder, whole->model(), finding, t, &target.endings);
                return avoided;
            }
            const auto core = whole->core();
            if (core.empty()) break;
            for (const auto &one : core) {
                const auto found = std::ranges::find(names, one.id(), &z3::expr::id);
                avoided.erase(static_cast<std::size_t>(found - names.begin()));
                names.erase(found);
            }
        }
        avoided.clear();
        return avoided;
    }

    // Look for a path of the group that reaches the goal at a sample.
    std::expected<bool, Stop> reaches(Group &group, const Target &target, int t) {
        Measurement measured(budget, result.findings[target.index].metrics, t);
        auto &solver = group.queries.solver;
        const auto event = target.event(group.encoder, t);
        Witness part;
        // An assumption leaves the solver as it is. Removing a formula again would
        // also remove what the solver has learned from it.
        auto ask = [&](const z3::expr &event) {
            auto question = ctx.bool_const(("question!" + std::to_string(questions++)).c_str());
            solver.add(z3::implies(question, event));
            z3::expr_vector asked(ctx);
            asked.push_back(question);
            auto answer = group.queries.check(asked);
            if (answer && *answer == z3::sat) record(group.encoder, group.queries.model(), part, t);
            if (!answer || *answer == z3::sat) solver.add(!question);
            return answer;
        };
        auto answer = ask(event);
        if (!answer) return std::unexpected(answer.error());
        if (*answer == z3::sat) {
            auto chosen = target;
            if (group.cone.signals.contains(model.balanced)) {
                chosen.balanced = false;
                const auto better = ask(chosen.event(group.encoder, t));
                chosen.balanced = !better || *better != z3::sat;
            }
            if (group.encoder.canFlicker(target.p)) {
                chosen.always = true;
                const auto better = ask(chosen.event(group.encoder, t));
                chosen.always = better && *better == z3::sat;
            }
            if (auto stop = add(chosen, group, part, t)) return std::unexpected(*stop);
            result.findings[target.index].mayBeCanceled =
                group.encoder.canFlicker(target.p) && !chosen.always;
            return true;
        }
        // No legal path has the event here. This can help with later questions.
        solver.add(!event);
        return false;
    }

    // Ask for each goal of a group that is due. Return false at the end of the run.
    bool checkGoals(Group &group, int t) {
        bool extended = false;
        for (auto target : std::vector(group.open)) {
            auto &finding = result.findings[target->index];
            auto due = target->p.firstDue();
            if (mode == SearchMode::Antecedents) {
                due = target->p.duration();
                for (auto attempt : target->p.attempts())
                    if (!attempt->lhs.empty()) due = std::min(due, attempt->duration());
            }
            if (!extended && t >= due) {
                Measurement measured(budget, result.shared);
                group.reach(t);
                extended = true;
            }
            auto reached = t < due ? false : reaches(group, *target, t);
            if (reached) {
                finding.checkedSamples = t + 1;
            } else if (endsRun(reached.error())) {
                result.pathStop = reached.error();
                return false;
            } else {
                // This target has a gap. A later hit could no longer be called its first.
                finding.stop = reached.error();
            }
            if (!reached || *reached) std::erase(group.open, target);
        }
        return true;
    }

    std::expected<z3::check_result, Stop> legalPath(int t) {
        Measurement measured(budget, result.shared);
        legality.reach(t);
        rest.reset();
        return legality.queries.check();
    }

    void finishBound() {
        BoundShortcut shortcut(model, std::max(first.work(), 1'000'000u), budget);
        if (!shortcut.pathsContinue(parts.legality)) return;
        std::erase_if(groups, [&](auto &group) {
            if (!shortcut.staysClear(*group)) return false;
            for (auto target : group->open)
                result.findings[target->index].checkedSamples = depth;
            return true;
        });
        // Nothing may be left to look for, and every path can go on.
        finished = groups.empty();
    }

  public:
    Search(const Model &model, const std::vector<std::size_t> &goals, int depth,
           const Budget &budget, SearchMode mode)
        : model(model), depth(depth), budget(budget), mode(mode), parts(partition(model, goals)),
          first(ctx, this->budget), legality(model, parts.legality, first) {
        for (auto goal : goals)
            targets.push_back({model.properties[goal], goal, mode,
                               Endings(model, model.properties[goal])});
        result.findings.resize(model.properties.size());
        for (const auto &[cone, members] : parts.groups) {
            auto &group = *groups.emplace_back(std::make_unique<Group>(model, cone, first));
            for (auto goal : members)
                group.open.push_back(&*std::ranges::find(targets, goal, &Target::index));
        }
    }

    Result run() {
        for (int t = 0; t < depth && !finished; ++t) {
            result.pathStop = budget.stopped();
            if (result.pathStop) break;
            if (t == 8 && depth >= 32) {
                Measurement measured(budget, result.shared);
                finishBound();
                if (finished) break;
            }
            // Earlier witnesses remain valid if no legal path reaches this sample.
            auto paths = legalPath(t);
            if (!paths) {
                result.pathStop = paths.error();
                break;
            }
            if (*paths == z3::unsat) {
                result.firstIllegal = t;
                break;
            }
            for (auto &group : groups)
                if (!checkGoals(*group, t)) return std::move(result);
            // A solver that has no goal left only takes memory.
            std::erase_if(groups, [](auto &group) { return group->open.empty(); });
            // Only the primary pass needs path feasibility for the entire bound.
            if (mode == SearchMode::Antecedents && groups.empty()) break;
        }
        return std::move(result);
    }
};
} // namespace

Result search(const Model &model, int depth, const Budget &budget, SearchMode mode) {
    std::vector<std::size_t> goals;
    for (std::size_t i = 0; i < model.properties.size(); ++i)
        if (const auto &p = model.properties[i];
            mode == SearchMode::Properties ? p.kind != Property::Assume : p.hasAntecedent())
            goals.push_back(i);
    if (goals.empty()) return {};
    return Search(model, goals, depth, budget, mode).run();
}
} // namespace native
