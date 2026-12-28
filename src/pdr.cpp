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

    const Model &model;
    z3::context ctx;
    Encoder encoder;
    // Most registers of a large design have no influence on an assertion. So the search only knows
    // those that a formula has read so far. A register comes in with its value at the start of a
    // step. Its value at the end follows once a formula or a cube needs it. If this would bring
    // in many other bits, such as a whole memory, the value is open at first. A proof is right
    // without it, and only a path to a failure needs it.
    struct Register {
        std::string name;
        BitType type;
        z3::expr start, end;
        std::optional<unsigned> firstBit;
        bool hasStep = false;
        // The number of unknown bits that its value at the end depends on.
        std::optional<std::size_t> cost;
    };
    static constexpr std::size_t cheap = 2000;
    // The registers whose value at the end was open during the search for the current path, and
    // those for which the failure itself reads this value.
    std::set<std::size_t> open, openInFailure;
    std::vector<Register> registers;
    // The registers by the terms for their values at the start and at the end of the step.
    std::unordered_map<unsigned, std::size_t> starts, ends;
    // Each term as a word of Booleans, by its id. The formulas in the solvers have no other names
    // for registers and inputs, since Z3 needs much longer to give out a model with words.
    struct Word {
        z3::expr term, bits;
    };
    std::unordered_map<unsigned, Word> words;
    // The registers at later samples. These and the inputs are the other terms of a formula.
    z3::expr_vector others;
    std::unordered_set<unsigned> known;
    // The equations for all registers of the cone. The solvers have those of known registers.
    Encoder::States firstStates, settledStates, nextStates;
    // The bits of the known registers, each with a Boolean at two consecutive samples.
    std::vector<std::pair<std::size_t, unsigned>> bits;
    z3::expr_vector now, next;
    // The literals for registers that cannot be X.
    std::set<unsigned> surely;
    // The step also depends on inputs, pulses and values from outside a memory.
    z3::expr_vector inputs;
    // What holds in each step, in each legal state and in each first state.
    z3::expr_vector step, legal, first;
    z3::expr failure, atFailure, atStart;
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
        return ctx.bool_const((kind + std::to_string(i)).c_str());
    }
    // Bit-blasting to a SAT solver suits many small queries over the same formulas.
    z3::solver solver() { return z3::solver(ctx, "QF_FD"); }

    z3::expr wordOf(const std::string &prefix, const z3::expr &term) {
        if (term.is_bool()) return ctx.bool_const((prefix + "0").c_str());
        z3::expr_vector parts(ctx);
        for (unsigned bit = term.get_sort().bv_size(); bit--;)
            parts.push_back(z3::ite(ctx.bool_const((prefix + std::to_string(bit)).c_str()),
                                    ctx.bv_val(1, 1), ctx.bv_val(0, 1)));
        return joined(parts);
    }
    static std::string nameOf(const char *kind, std::size_t reg) {
        return kind + std::to_string(reg) + "!";
    }
    z3::expr lower(const z3::expr &formula) {
        z3::expr_vector from(ctx), to(ctx);
        for (const auto &term : constantsOf(formula)) {
            auto it = words.find(term.id());
            if (it == words.end()) {
                std::string prefix;
                if (auto reg = starts.find(term.id()); reg != starts.end())
                    prefix = nameOf("now!", reg->second);
                else if (reg = ends.find(term.id()); reg != ends.end())
                    prefix = nameOf("next!", reg->second);
                else
                    prefix = nameOf("other!", words.size());
                it = words.emplace(term.id(), Word{term, wordOf(prefix, term)}).first;
            }
            from.push_back(term);
            to.push_back(it->second.bits);
        }
        return z3::expr(formula).substitute(from, to);
    }

    void addStep(const z3::expr &formula) {
        const auto fact = lower(formula);
        step.push_back(fact);
        forward.add(fact);
        backward.add(fact);
    }
    void addLegal(const z3::expr &formula) {
        const auto fact = lower(formula);
        legal.push_back(fact);
        forward.add(fact);
    }
    void addFirst(const z3::expr &formula) {
        const auto fact = lower(formula);
        first.push_back(fact);
        initial.add(fact);
        forward.add(z3::implies(atStart, fact));
    }

    // Each of these adds what the search has to read next.
    void addStart(Register &reg, std::vector<z3::expr> &unread) {
        if (reg.firstBit) return;
        reg.firstBit = static_cast<unsigned>(bits.size());
        const std::size_t number = &reg - registers.data();
        for (unsigned bit = 0; bit < reg.type.width; ++bit) {
            if (model.flagsOfX.contains(reg.name))
                surely.insert(2 * static_cast<unsigned>(bits.size()));
            bits.emplace_back(number, bit);
            now.push_back(name(nameOf("now!", number), bit));
            next.push_back(name(nameOf("next!", number), bit));
        }
        if (auto it = settledStates.find(reg.name); it != settledStates.end()) {
            addLegal(reg.start == it->second);
            unread.push_back(it->second);
        }
        if (auto it = firstStates.find(reg.name); it != firstStates.end()) {
            addFirst(reg.start == it->second);
            unread.push_back(it->second);
        }
    }
    void addEnd(Register &reg, std::vector<z3::expr> &unread) {
        if (std::exchange(reg.hasStep, true)) return;
        addStart(reg, unread);
        const auto &after = nextStates.at(reg.name);
        addStep(reg.end == after);
        unread.push_back(after);
    }
    // With "all" no value stays open.
    void read(std::vector<z3::expr> unread, bool all = false) {
        while (!unread.empty()) {
            if (watchdog)
                if (auto stop = watchdog->fired()) throw Interrupted{*stop};
            const auto formula = unread.back();
            unread.pop_back();
            for (const auto &term : constantsOf(formula))
                if (auto it = starts.find(term.id()); it != starts.end())
                    addStart(registers[it->second], unread);
                else if (it = ends.find(term.id()); it != ends.end())
                    if (auto &reg = registers[it->second]; all || reg.hasStep || isCheap(reg))
                        addEnd(reg, unread);
                    else
                        openInFailure.insert(it->second);
                else if (known.insert(term.id()).second)
                    inputs.push_back(lower(term));
        }
    }
    void readEnd(Register &reg) {
        std::vector<z3::expr> unread;
        addEnd(reg, unread);
        read(std::move(unread));
    }
    std::size_t costOf(Register &reg) {
        if (!reg.cost) {
            reg.cost = 0;
            for (const auto &term : constantsOf(nextStates.at(reg.name)))
                if (auto it = starts.find(term.id());
                    it != starts.end() && !registers[it->second].firstBit)
                    *reg.cost += registers[it->second].type.width;
        }
        return *reg.cost;
    }
    bool isCheap(Register &reg) { return costOf(reg) < cheap; }

    // The literals of a cube whose values at the end of a step the search knows.
    Cube closed(const Cube &cube) {
        Cube result;
        for (auto lit : cube)
            if (auto &reg = registers[bits[lit / 2].first]; reg.hasStep || isCheap(reg)) {
                readEnd(reg);
                result.push_back(lit);
            }
        return result;
    }
    // Give one more register its value at the end. False if none was open.
    bool refine() {
        auto all = open;
        all.insert(openInFailure.begin(), openInFailure.end());
        std::erase_if(all, [&](auto i) { return registers[i].hasStep; });
        if (all.empty()) return false;
        readEnd(registers[std::ranges::min(all, {}, [&](auto i) {
            return costOf(registers[i]);
        })]);
        for (auto &reg : registers)
            reg.cost.reset();
        return true;
    }

    void restart() {
        forward = solver();
        temporary = 0;
        forward.add(step);
        forward.add(legal);
        for (auto relation : relations)
            forward.add(lower(encoder.eval(relation, 0)));
        forward.add(z3::implies(atFailure, later && failure));
        forward.add(z3::implies(atStart, z3::mk_and(first)));
        for (unsigned i = 1; i < frames.size(); ++i)
            for (const auto &cube : frames[i])
                forward.add(z3::implies(name("frame!", i), !meets(cube, now)));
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
            assumptions.push_back(name("frame!", k));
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
        auto outside = name("outside!", temporary);
        if (options & StartOutside) {
            ++temporary;
            forward.add(z3::implies(outside, !meets(cube, now)));
            assumptions.push_back(outside);
        }
        auto ids = assume(assumptions, closed(cube), next);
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
        for (auto i : openInFailure)
            if (const auto &reg = registers[i]; !reg.hasStep) {
                const auto word = lower(reg.end);
                backward.add(word == model.eval(word, true));
            }
        backward.add(!(z3::mk_and(legal) && goal));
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
        forward.add(z3::implies(name("frame!", i), !meets(cube, now)));
    }

    // Block a cube in frame top, and first whatever leads to it. False if an initial state does.
    bool eliminate(const Cube &start, unsigned top) {
        open.clear();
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
                for (auto lit : task.cube)
                    if (const auto i = bits[lit / 2].first; !registers[i].hasStep) open.insert(i);
                auto before = predecessor(*counterexample, meets(closed(task.cube), next));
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
            clause.push_back(
                {registers[bits[lit / 2].first].name, bits[lit / 2].second, lit % 2 == 0});
        return clause;
    }

    // Keep the relations and blocked cubes that rule out a failure, and then
    // those that keep the ones already chosen.
    void select(const std::vector<Cube> &cubes, Reachability &found) {
        // The relations are known to hold after each step only if no value there is open.
        std::vector<z3::expr> after;
        for (auto relation : relations)
            after.push_back(encoder.eval(relation, 1));
        read(after, true);
        auto checker = solver();
        checker.add(step);
        checker.add(legal);
        checker.add(z3::implies(atFailure, later && failure));
        const auto total = relations.size() + cubes.size();
        z3::expr_vector assumptions(ctx);
        std::unordered_map<unsigned, std::size_t> ids;
        for (std::size_t i = 0; i < total; ++i) {
            const auto n = static_cast<unsigned>(i);
            const bool relation = i < relations.size();
            auto before = relation ? lower(encoder.eval(relations[i], 0))
                                   : !meets(cubes[i - relations.size()], now);
            auto kept = relation ? lower(after[i]) : !meets(cubes[i - relations.size()], next);
            assumptions.push_back(name("holds!", n));
            ids.emplace(assumptions.back().id(), i);
            checker.add(z3::implies(assumptions.back(), before));
            checker.add(z3::implies(name("fails!", n), !kept));
        }
        std::vector<bool> chosen(total);
        std::vector<std::size_t> waiting;
        auto require = [&](const z3::expr &goal) {
            assumptions.push_back(goal);
            if (satisfiable(checker, assumptions))
                throw std::logic_error("the search ended without an invariant");
            assumptions.pop_back();
            for (const auto &term : checker.unsat_core())
                if (auto it = ids.find(term.id()); it != ids.end() && !chosen[it->second]) {
                    chosen[it->second] = true;
                    waiting.push_back(it->second);
                }
        };
        require(atFailure);
        while (!waiting.empty()) {
            const auto i = waiting.back();
            waiting.pop_back();
            require(name("fails!", static_cast<unsigned>(i)));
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
                if (!eliminate(predecessor(forward.get_model(), failure), top) && !refine())
                    return {};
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
           const std::vector<ExprId> &facts)
        : model(model), encoder(model, ctx, &cone), others(ctx),
          firstStates(encoder.firstStates()),
          settledStates(encoder.settledStates()), nextStates(encoder.nextStates(0)),
          now(ctx), next(ctx), inputs(ctx), step(ctx), legal(ctx), first(ctx), failure(ctx),
          atFailure(ctx.bool_const("failure!")), atStart(ctx.bool_const("start!")), later(ctx),
          relations(facts), initial(solver()), forward(solver()), backward(solver()), frames(2) {
        z3::expr_vector failures(ctx);
        for (const auto *target : targets) {
            length = std::max(length, target->lastDue());
            failures.push_back(encoder.failsFrom(*target));
        }
        failure = z3::mk_or(failures);
        later = encoder.neededSteps(failure, 1, length);
        for (const auto &[state, type] : encoder.allRegisters()) {
            const auto i = registers.size();
            registers.push_back(
                {state, type, encoder.value(state, 0), encoder.value(state, 1), {}, false, {}});
            starts.emplace(registers[i].start.id(), i);
            ends.emplace(registers[i].end.id(), i);
            for (int t = 2; t <= length; ++t) {
                others.push_back(encoder.value(state, t));
                known.insert(others.back().id());
            }
        }
        std::vector<z3::expr> unread{later, failure};
        const auto assumed = formula(ctx, [&](auto &s) {
            if (encoder.hasResets()) encoder.pulseOnly(s, {}, 0);
            encoder.assume(s, 0);
        });
        addLegal(assumed);
        unread.push_back(assumed);
        for (auto relation : relations)
            unread.push_back(encoder.eval(relation, 0));
        read(std::move(unread));
        failure = lower(failure);
        later = lower(later);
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
    // The search only evaluates models, and to simplify them first can take longer than a query.
    z3::set_param("model.compact", false);
    return Search(model, cone, targets, relations).result(budget);
}
} // namespace native
