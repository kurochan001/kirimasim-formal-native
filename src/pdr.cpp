// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "pdr.hpp"
#include "encoding.hpp"
#include "watchdog.hpp"
#include <algorithm>
#include <queue>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>

namespace native {
namespace {
// The states that share some register bits, as sorted literals 2 * bit + value.
// Fewer literals describe more states.
using Cube = std::vector<unsigned>;

bool covers(const Cube &general, const Cube &cube) {
    return std::ranges::includes(cube, general);
}

z3::expr isSet(const z3::expr &word, unsigned bit) {
    return word.is_bool() ? word : word.extract(bit, bit) == word.ctx().bv_val(1, 1);
}

// Frame i holds blocked cubes that no state within i steps of an initial state
// meets. A cube stored in a frame is also blocked in every earlier one.
class Search {
    struct Interrupted {
        Stop stop;
    };
    struct Task {
        unsigned frame;
        int steps; // From this cube to the failing check.
        Cube cube;
        bool operator<(const Task &other) const { return frame > other.frame; }
    };
    // Finished queries leave clauses behind. A new solver costs less than keeping them.
    static constexpr unsigned queriesPerSolver = 300;

    z3::context ctx;
    Encoder encoder;
    std::vector<std::pair<std::string, unsigned>> bits;
    // The literals for registers that cannot be X.
    std::set<unsigned> surely;
    // One Boolean for each register bit at two consecutive samples.
    z3::expr_vector now, next;
    // The step also depends on inputs, pulses and values from outside a memory.
    z3::expr_vector inputs;
    z3::expr legal, failure, atFailure, atStart;
    // The steps after the first one that the longest assertion needs.
    z3::expr later;
    // Known facts exclude states from the search. A cube may still contain such states.
    std::vector<ExprId> relations;
    z3::solver initial, forward, backward;
    std::vector<std::vector<Cube>> frames;
    std::optional<z3::model> counterexample;
    unsigned temporary = 0, queries = 0;
    int steps = 0;
    // The samples after the first one that a failing attempt can read.
    int length = 0;
    // Runs only during the search. It is the last member, so it stops first.
    std::optional<Watchdog> watchdog;

    z3::expr name(const std::string &kind, unsigned i) {
        return ctx.bool_const((kind + "!" + std::to_string(i)).c_str());
    }
    // Bit-blasting to a SAT solver suits many small queries over the same formulas.
    z3::solver solver() { return z3::solver(ctx, "QF_FD"); }

    void define(z3::solver &solver, const z3::expr_vector &names, int t) {
        for (unsigned i = 0; i < bits.size(); ++i)
            solver.add(names[i] == isSet(encoder.value(bits[i].first, t), bits[i].second));
    }
    void addStep(z3::solver &solver) {
        encoder.transition(solver, 0);
        define(solver, now, 0);
        define(solver, next, 1);
    }

    void collectInputs() {
        std::unordered_set<std::string> registers;
        for (const auto &[state, bit] : bits)
            for (int t = 0; t <= std::max(length, 1); ++t)
                registers.insert(encoder.value(state, t).decl().name().str());
        auto step = formula(ctx, [&](auto &s) { encoder.transition(s, 0); });
        for (const auto &term : constantsOf(step && later && legal && failure))
            if (!registers.contains(term.decl().name().str())) inputs.push_back(term);
    }

    void restart() {
        forward = solver();
        temporary = 0;
        addStep(forward);
        forward.add(legal);
        for (auto relation : relations)
            forward.add(encoder.eval(relation, 0));
        forward.add(z3::implies(atFailure, later && failure));
        forward.add(z3::implies(atStart, formula(ctx, [&](auto &s) { encoder.initialize(s); })));
        for (unsigned i = 1; i < frames.size(); ++i)
            for (const auto &cube : frames[i])
                forward.add(z3::implies(name("frame", i), !meets(cube, now)));
    }

    z3::expr literal(unsigned lit, const z3::expr_vector &names) {
        auto bit = names[lit / 2];
        return lit % 2 ? bit : !bit;
    }
    z3::expr meets(const Cube &cube, const z3::expr_vector &names) {
        z3::expr_vector parts(ctx);
        for (auto lit : cube)
            parts.push_back(literal(lit, names));
        return z3::mk_and(parts);
    }

    bool satisfiable(z3::solver &solver, z3::expr_vector &assumptions) {
        if (auto stop = watchdog->fired()) throw Interrupted{*stop};
        ++queries;
        watchdog->begin();
        auto answer = solver.check(assumptions);
        watchdog->end();
        if (answer == z3::unknown) throw Interrupted{watchdog->fired().value_or(Stop::Unknown)};
        return answer == z3::sat;
    }

    // Assume the literals of a cube one by one, so that a core can name them.
    std::unordered_map<unsigned, unsigned> assume(z3::expr_vector &assumptions, const Cube &cube,
                                                  const z3::expr_vector &names) {
        std::unordered_map<unsigned, unsigned> ids;
        for (auto lit : cube) {
            assumptions.push_back(literal(lit, names));
            ids.emplace(assumptions.back().id(), lit);
        }
        return ids;
    }
    static Cube core(z3::solver &solver, const std::unordered_map<unsigned, unsigned> &ids) {
        Cube result;
        for (const auto &term : solver.unsat_core())
            if (auto it = ids.find(term.id()); it != ids.end()) result.push_back(it->second);
        std::ranges::sort(result);
        return result;
    }

    void assumeFrame(z3::expr_vector &assumptions, unsigned i) {
        if (i == 0) assumptions.push_back(atStart);
        for (unsigned k = std::max(i, 1u); k < frames.size(); ++k)
            assumptions.push_back(name("frame", k));
    }

    bool isInitial(const Cube &cube) {
        z3::expr_vector assumptions(ctx);
        assume(assumptions, cube, now);
        return satisfiable(initial, assumptions);
    }

    // Shrink a cube to a part that still contains no initial state.
    Cube excludeInitial(Cube part, const Cube &whole) {
        while (isInitial(part)) {
            auto state = initial.get_model();
            auto differs = std::ranges::find_if(whole, [&](unsigned lit) {
                return !state.eval(literal(lit, now), true).is_true();
            });
            if (differs == whole.end()) throw std::logic_error("blocked an initial state");
            part.insert(std::ranges::upper_bound(part, *differs), *differs);
        }
        return part;
    }

    enum Options { None = 0, StartOutside = 1, KeepModel = 2 };

    // True if no step from frame i - 1 enters the cube. Then keep only the
    // literals that the proof needs. StartOutside considers steps from other
    // states, which is enough because the cube has no initial state.
    bool block(Cube &cube, unsigned i, int options) {
        if (temporary == queriesPerSolver) restart();
        z3::expr_vector assumptions(ctx);
        assumeFrame(assumptions, i - 1);
        auto outside = name("outside", temporary);
        if (options & StartOutside) {
            ++temporary;
            forward.add(z3::implies(outside, !meets(cube, now)));
            assumptions.push_back(outside);
        }
        auto ids = assume(assumptions, cube, next);
        const bool blocked = !satisfiable(forward, assumptions);
        if (blocked)
            cube = excludeInitial(core(forward, ids), cube);
        else if (options & KeepModel)
            counterexample = forward.get_model();
        if (options & StartOutside) forward.add(!outside);
        return blocked;
    }

    // Generalize one state of a model to those that reach the goal with the same inputs.
    Cube predecessor(const z3::model &model, const z3::expr &goal) {
        Cube state;
        for (unsigned i = 0; i < bits.size(); ++i)
            state.push_back(2 * i + model.eval(now[i], true).is_true());
        backward.push();
        for (const auto &input : inputs)
            backward.add(input == model.eval(input, true));
        backward.add(!(legal && goal));
        z3::expr_vector assumptions(ctx);
        auto ids = assume(assumptions, state, now);
        if (satisfiable(backward, assumptions))
            throw std::logic_error("the inputs do not determine the next state");
        auto result = core(backward, ids);
        backward.pop();
        // Whatever leads to the goal without an X in some register does so with one, too. No
        // clause may need an X, because an assertion cannot say that.
        std::erase_if(result, [&](unsigned lit) { return surely.contains(lit); });
        return result;
    }

    void generalize(Cube &cube, unsigned i) {
        for (std::size_t n = 0; n < cube.size() && cube.size() > 1;) {
            auto smaller = cube;
            const auto dropped = smaller[n];
            smaller.erase(smaller.begin() + static_cast<std::ptrdiff_t>(n));
            if (!isInitial(smaller) && block(smaller, i, StartOutside)) {
                cube = smaller;
                // The core can also drop literals that were tried before.
                n = static_cast<std::size_t>(std::ranges::lower_bound(cube, dropped) -
                                             cube.begin());
            } else {
                ++n;
            }
        }
    }

    void store(const Cube &cube, unsigned i) {
        for (unsigned k = 1; k <= i; ++k)
            std::erase_if(frames[k], [&](const Cube &old) { return covers(cube, old); });
        frames[i].push_back(cube);
        forward.add(z3::implies(name("frame", i), !meets(cube, now)));
    }

    // Block a cube in frame top, and first whatever leads to it. False if an initial state does.
    bool eliminate(const Cube &start, unsigned top) {
        std::priority_queue<Task> tasks;
        tasks.push({top, 0, start});
        while (!tasks.empty()) {
            auto task = tasks.top();
            tasks.pop();
            if (task.frame == 0 || isInitial(task.cube)) {
                steps = task.steps;
                return false;
            }
            bool known = false;
            for (unsigned k = task.frame; k < frames.size() && !known; ++k)
                known = std::ranges::any_of(
                    frames[k], [&](const Cube &old) { return covers(old, task.cube); });
            if (known) continue;
            auto cube = task.cube;
            if (!block(cube, task.frame, StartOutside | KeepModel)) {
                auto before = predecessor(*counterexample, meets(task.cube, next));
                tasks.push({task.frame - 1, task.steps + 1, before});
                tasks.push(task);
                continue;
            }
            generalize(cube, task.frame);
            auto k = task.frame;
            while (k < top && block(cube, k + 1, StartOutside))
                ++k;
            store(cube, k);
            // The same states can also fail later. Finding out now saves time.
            if (k < top) tasks.push({k + 1, task.steps, task.cube});
        }
        return true;
    }

    Clause clauseOf(const Cube &cube) const {
        Clause clause;
        for (auto lit : cube)
            clause.push_back({bits[lit / 2].first, bits[lit / 2].second, lit % 2 == 0});
        return clause;
    }

    // Keep the relations and blocked cubes that rule out a failure, and then
    // those that keep the ones already chosen.
    void select(const std::vector<Cube> &cubes, Reachability &found) {
        auto checker = solver();
        addStep(checker);
        checker.add(legal);
        checker.add(z3::implies(atFailure, later && failure));
        const auto total = relations.size() + cubes.size();
        z3::expr_vector assumptions(ctx);
        std::unordered_map<unsigned, std::size_t> ids;
        for (std::size_t i = 0; i < total; ++i) {
            const auto n = static_cast<unsigned>(i);
            const bool relation = i < relations.size();
            auto before = relation ? encoder.eval(relations[i], 0)
                                   : !meets(cubes[i - relations.size()], now);
            auto after = relation ? encoder.eval(relations[i], 1)
                                  : !meets(cubes[i - relations.size()], next);
            assumptions.push_back(name("holds", n));
            ids.emplace(assumptions.back().id(), i);
            checker.add(z3::implies(assumptions.back(), before));
            checker.add(z3::implies(name("fails", n), !after));
        }
        std::vector<bool> chosen(total);
        std::vector<std::size_t> open;
        auto require = [&](const z3::expr &goal) {
            assumptions.push_back(goal);
            if (satisfiable(checker, assumptions))
                throw std::logic_error("the search ended without an invariant");
            assumptions.pop_back();
            for (const auto &term : checker.unsat_core())
                if (auto it = ids.find(term.id()); it != ids.end() && !chosen[it->second]) {
                    chosen[it->second] = true;
                    open.push_back(it->second);
                }
        };
        require(atFailure);
        while (!open.empty()) {
            const auto i = open.back();
            open.pop_back();
            require(name("fails", static_cast<unsigned>(i)));
        }
        found.invariant.emplace();
        for (std::size_t i = 0; i < total; ++i)
            if (chosen[i] && i < relations.size())
                found.relations.push_back(i);
            else if (chosen[i])
                found.invariant->push_back(clauseOf(cubes[i - relations.size()]));
    }

    std::optional<std::vector<Cube>> run() {
        for (unsigned top = 1;; ++top) {
            frames.resize(top + 2);
            while (true) {
                z3::expr_vector assumptions(ctx);
                assumeFrame(assumptions, top);
                assumptions.push_back(atFailure);
                if (!satisfiable(forward, assumptions)) break;
                if (!eliminate(predecessor(forward.get_model(), failure), top)) return {};
            }
            // Move cubes to later frames. If a frame has none left, it equals the
            // next one, so no step leaves it.
            for (unsigned i = 1; i <= top; ++i) {
                for (auto cube : std::vector(frames[i]))
                    if (std::ranges::contains(frames[i], cube) && block(cube, i + 1, None))
                        store(cube, i + 1);
                if (frames[i].empty()) {
                    std::vector<Cube> result;
                    for (unsigned k = i + 1; k < frames.size(); ++k)
                        result.insert(result.end(), frames[k].begin(), frames[k].end());
                    return result;
                }
            }
        }
    }

  public:
    Search(const Model &model, const Cone &cone, const std::vector<const Property *> &targets,
           const std::vector<ExprId> &known)
        : encoder(model, ctx, &cone), now(ctx), next(ctx), inputs(ctx), legal(ctx), failure(ctx),
          atFailure(ctx.bool_const("failure!")), atStart(ctx.bool_const("start!")), later(ctx),
          relations(known), initial(solver()), forward(solver()), backward(solver()), frames(2) {
        for (const auto &[state, type] : encoder.allRegisters())
            for (unsigned bit = 0; bit < type.width; ++bit) {
                const auto i = static_cast<unsigned>(bits.size());
                bits.emplace_back(state, bit);
                if (model.flagsOfX.contains(state)) surely.insert(2 * i);
                now.push_back(name("now", i));
                next.push_back(name("next", i));
            }
        legal = formula(ctx, [&](auto &s) {
            encoder.startAnywhere(s);
            encoder.assume(s, 0);
        });
        z3::expr_vector failures(ctx);
        for (const auto *target : targets) {
            length = std::max(length, target->lastDue());
            failures.push_back(encoder.failsFrom(*target));
        }
        failure = z3::mk_or(failures);
        later = formula(ctx, [&](auto &s) {
            for (int t = 1; t < length; ++t)
                encoder.transition(s, t);
        });
        collectInputs();
        encoder.initialize(initial);
        define(initial, now, 0);
        addStep(backward);
        // They have a solution from every state, so they do not restrict the first step.
        backward.add(later);
        restart();
    }

    Reachability result(const Budget &budget) {
        Reachability found;
        watchdog.emplace(ctx, budget);
        try {
            auto cubes = run();
            found.steps = steps;
            if (cubes) select(*cubes, found);
        } catch (const Interrupted &e) {
            found.stop = e.stop;
        } catch (const z3::exception &) {
            // An interrupt can also reach a call other than a query.
            found.stop = watchdog->fired();
            if (!found.stop) throw;
        }
        found.frames = static_cast<unsigned>(frames.size()) - 1;
        found.queries = queries;
        return found;
    }
};
} // namespace

Reachability reach(const Model &model, const Cone &cone,
                   const std::vector<const Property *> &targets,
                   const std::vector<ExprId> &relations, const Budget &budget) {
    return Search(model, cone, targets, relations).result(budget);
}
} // namespace native
