// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "watchdog.hpp"
#include <expected>
#include <limits>
#include <memory>
#include <string>
#include <utility>

namespace native {
// Both reachability and goal checks consume the same budget. Several solvers in one
// context share a watchdog, and only one of them can run at a time.
class Queries {
    const Budget &budget;
    unsigned configuredMs;
    std::shared_ptr<Watchdog> watchdog;

  public:
    z3::solver solver;
    Queries(z3::context &ctx, const Budget &budget) : Queries(budget, z3::solver(ctx)) {}
    Queries(const Budget &budget, z3::solver chosen)
        : budget(budget), configuredMs(budget.queryMs),
          watchdog(std::make_shared<Watchdog>(chosen.ctx(), budget, false)),
          solver(std::move(chosen)) {
        solver.set("timeout", configuredMs);
    }
    // An empty solver next to another one.
    explicit Queries(const Queries &other) : Queries(other, z3::solver(other.solver.ctx())) {}
    Queries(const Queries &other, z3::solver chosen)
        : budget(other.budget), configuredMs(budget.queryMs), watchdog(other.watchdog),
          solver(std::move(chosen)) {
        solver.set("timeout", configuredMs);
    }

    // What Z3 has done in this context so far, in its own units. Unlike time, this does
    // not depend on the load of the machine. One millisecond is about 8000 units.
    unsigned work() const {
        const auto statistics = solver.statistics();
        for (unsigned i = 0; i < statistics.size(); ++i)
            if (statistics.key(i) == "rlimit count")
                // Z3 changes to a floating-point value where 32 bits no longer suffice.
                return statistics.is_uint(i) ? statistics.uint_value(i)
                                             : std::numeric_limits<unsigned>::max();
        return 0;
    }

    // The formula for any solver. Z3 has names of its own for a division by a constant that is
    // not 0, such as bvudiv_i.
    std::string text() {
        auto result = "(set-logic QF_BV)\n" + solver.to_smt2();
        for (const std::string name : {"(bvudiv", "(bvurem", "(bvsdiv", "(bvsrem"})
            for (std::size_t at = 0; (at = result.find(name + "_i", at)) != result.npos;)
                result.erase(at += name.size(), 2);
        return result;
    }

    // The assumptions hold for this query only.
    std::expected<z3::check_result, Stop> check(const z3::expr_vector &assumptions) {
        const auto start = Budget::Clock::now();
        if (auto stop = budget.stopped(start)) return std::unexpected(*stop);
        const auto limit = budget.limit(start);
        if (limit.milliseconds == 0) return std::unexpected(Stop::TotalTimeout);
        if (limit.milliseconds != configuredMs) {
            configuredMs = limit.milliseconds;
            solver.set("timeout", configuredMs);
        }
        watchdog->begin();
        auto answer = solver.check(assumptions);
        watchdog->end();
        const auto end = Budget::Clock::now();
        if (auto stop = budget.stopped(end)) {
            // An interrupt can arrive as the query ends, and the next call on the
            // solver would then fail. Any other query clears it.
            z3::solver(solver.ctx(), z3::solver::simple()).check();
            return std::unexpected(*stop);
        }
        if (answer == z3::unknown) {
            // Z3 5.3.3 incremental checks can report "canceled" when their timer fires.
            // Only attribute a cancellation to the timer if the actual limit elapsed.
            const auto why = solver.reason_unknown();
            if (why == "timeout" ||
                (why == "canceled" && end - start >= std::chrono::milliseconds(configuredMs)))
                return std::unexpected(limit.timeout);
            return std::unexpected(Stop::Unknown);
        }
        return answer;
    }
    std::expected<z3::check_result, Stop> check() { return check(z3::expr_vector(solver.ctx())); }
};
} // namespace native
