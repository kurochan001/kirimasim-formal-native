// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "solver.hpp"
#include "watchdog.hpp"
#include <algorithm>
#include <expected>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace native {
// Both reachability and goal checks consume the same budget. Several solvers in one
// context share a watchdog, and only one of them can run at a time.
//
// Z3 has two solvers for bit-vectors, and no one can tell in advance which of them suits a
// question. Its general solver is often faster for paths over many samples, but it needs
// much longer for a large table, such as a case with hundreds of items. So a question that
// takes more than a certain amount of work goes to both of them in turns, with more work each
// time. Time would not do as a measure, because then the load of the machine would decide.
class Queries {
    struct Limits {
        unsigned milliseconds = 0;
        unsigned units = 0;
        bool operator==(const Limits &) const = default;
    };
    // Almost all questions need less. One millisecond is about 8000 units. For a question
    // without assumptions the general solver chooses a strategy, which often contains a SAT
    // solver, too. It then loses more if it has to start again.
    static constexpr unsigned firstUnits = 3'000'000;
    static constexpr unsigned firstUnitsAlone = 10'000'000;

    const Budget &budget;
    std::shared_ptr<Watchdog> watchdog;
    Limits limits;
    std::optional<unsigned> onlyUnits;
    bool interrupted = false;
    // The other solver, once it was needed, and the formulas that it has.
    std::optional<z3::solver> other;
    std::vector<z3::expr> copied;
    Limits otherLimits;
    // The solver that answered the last question goes first, with as much work as it had then.
    bool startsWithOther = false;
    unsigned lastUnits = 0;
    bool otherAnswered = false;

    void limit(z3::solver &chosen, Limits &present, Limits wanted) {
        if (present == wanted) return;
        present = wanted;
        chosen.set("timeout", wanted.milliseconds);
        chosen.set("rlimit", wanted.units);
    }

    // Give the other solver the same formulas. After a pop it may have some that no longer
    // count, and then it starts again.
    void copy() {
        const auto &all = solver.formulas();
        if (!other || copied.size() > all.size() ||
            !std::equal(copied.begin(), copied.end(), all.begin(), z3::eq)) {
            other.emplace(solver.ctx(), "QF_BV");
            // For functions, which stand for the words of a memory.
            other->set("sat.smt", true);
            otherLimits = {};
            copied.clear();
        }
        while (copied.size() < all.size()) {
            copied.push_back(all[copied.size()]);
            other->add(copied.back());
        }
    }

    z3::check_result ask(bool useOther, const z3::expr_vector &assumptions, Limits wanted) {
        // An interrupted solver can fail later, or find paths that do not exist, because it
        // has lost how the variables that it removed follow from the others.
        if (useOther) {
            copy();
        } else if (std::exchange(interrupted, false)) {
            solver.restart();
            limits = {};
        }
        auto &chosen = useOther ? *other : solver.z3;
        limit(chosen, useOther ? otherLimits : limits, wanted);
        auto answer = z3::unknown;
        watchdog->begin();
        try {
            answer = chosen.check(assumptions);
        } catch (const z3::exception &) {
            // The general solver can still answer.
            if (!useOther) {
                watchdog->end();
                throw;
            }
        }
        watchdog->end();
        if (answer != z3::unknown)
            otherAnswered = useOther;
        else if (useOther)
            other.reset();
        else
            interrupted = true;
        return answer;
    }

  public:
    Solver solver;
    Queries(z3::context &ctx, const Budget &budget)
        : Queries(budget, [&ctx] { return z3::solver(ctx); }) {}
    // The function makes a new general solver.
    Queries(const Budget &budget, std::function<z3::solver()> make)
        : budget(budget), solver(std::move(make)) {
        watchdog = std::make_shared<Watchdog>(solver.ctx(), budget, false);
    }
    // An empty solver next to another one.
    explicit Queries(const Queries &other)
        : Queries(other, [&ctx = other.solver.ctx()] { return z3::solver(ctx); }) {}
    Queries(const Queries &other, std::function<z3::solver()> make)
        : budget(other.budget), watchdog(other.watchdog), solver(std::move(make)) {}

    // The next queries may do this much work and no more, without a second solver.
    void limitWork(unsigned units) { onlyUnits = units; }

    // What the last query found.
    z3::model model() const { return otherAnswered ? other->get_model() : solver.z3.get_model(); }
    z3::expr_vector core() const {
        return otherAnswered ? other->unsat_core() : solver.z3.unsat_core();
    }

    // What Z3 has done in this context so far, in its own units. Unlike time, this does
    // not depend on the load of the machine. One millisecond is about 8000 units.
    std::uint64_t workCount() const {
        const auto statistics = solver.z3.statistics();
        for (unsigned i = 0; i < statistics.size(); ++i)
            if (statistics.key(i) == "rlimit count")
                // Z3 changes to a floating-point value where 32 bits no longer suffice.
                return statistics.is_uint(i)
                           ? statistics.uint_value(i)
                           : static_cast<std::uint64_t>(statistics.double_value(i));
        return 0;
    }

    unsigned work() const {
        return static_cast<unsigned>(
            std::min<std::uint64_t>(workCount(), std::numeric_limits<unsigned>::max()));
    }

    // The formula for any solver. Z3 has names of its own for a division by a constant that is
    // not 0, such as bvudiv_i.
    std::string text() {
        auto result = "(set-logic QF_BV)\n" + solver.z3.to_smt2();
        for (const std::string name : {"(bvudiv", "(bvurem", "(bvsdiv", "(bvsrem"})
            for (std::size_t at = 0; (at = result.find(name + "_i", at)) != result.npos;)
                result.erase(at += name.size(), 2);
        return result;
    }

    // The assumptions hold for this query only.
    std::expected<z3::check_result, Stop> check(const z3::expr_vector &assumptions) {
        const auto start = Budget::Clock::now();
        if (auto stop = budget.stopped(start)) return std::unexpected(*stop);
        const auto allowed = budget.limit(start);
        if (allowed.milliseconds == 0) return std::unexpected(Stop::TotalTimeout);
        if (budget.active) ++budget.active->queries;
        auto left = allowed.milliseconds;
        auto units = onlyUnits.value_or(
            std::max(lastUnits, assumptions.empty() ? firstUnitsAlone : firstUnits));
        for (;;) {
            for (const bool useOther : {startsWithOther, !startsWithOther}) {
                const auto before = budget.active ? workCount() : 0;
                const auto begin = budget.active ? Budget::Clock::now() : start;
                const auto answer = ask(useOther, assumptions, {left, units});
                const auto now = Budget::Clock::now();
                if (auto *stats = budget.active) {
                    ++stats->attempts;
                    stats->solver += now - begin;
                    // Both solvers use the same context. Count the delta for this attempt,
                    // including any reconstruction after an interruption.
                    const auto after = workCount();
                    if (after >= before) stats->units += after - before;
                }
                if (auto stop = budget.stopped(now)) {
                    // An interrupt can arrive as the query ends, and the next call on the
                    // solver would then fail. Any other query clears it.
                    z3::solver(solver.ctx(), z3::solver::simple()).check();
                    return std::unexpected(*stop);
                }
                if (answer != z3::unknown) {
                    startsWithOther = useOther;
                    if (!onlyUnits) lastUnits = units;
                    return answer;
                }
                // Z3 can report "canceled" for each kind of limit, so look at the clock.
                const auto spent =
                    std::chrono::duration_cast<std::chrono::milliseconds>(now - start).count();
                if (spent >= allowed.milliseconds) return std::unexpected(allowed.timeout);
                left = allowed.milliseconds - static_cast<unsigned>(spent);
                if (onlyUnits) return std::unexpected(Stop::Unknown);
            }
            // Without any limit on the work both have given up for another reason.
            if (!units) return std::unexpected(Stop::Unknown);
            units = units > std::numeric_limits<unsigned>::max() / 4 ? 0 : units * 4;
        }
    }
    std::expected<z3::check_result, Stop> check() { return check(z3::expr_vector(solver.ctx())); }
};
} // namespace native
