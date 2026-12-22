// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <expected>
#include <utility>
#include <z3++.h>

namespace native {
// Both reachability and goal checks consume the same wall-clock budget.
class Queries {
    const Budget &budget;
    unsigned configuredMs;

  public:
    z3::solver solver;
    Queries(z3::context &ctx, const Budget &budget) : Queries(budget, z3::solver(ctx)) {}
    Queries(const Budget &budget, z3::solver chosen)
        : budget(budget), configuredMs(budget.queryMs), solver(std::move(chosen)) {
        solver.set("timeout", configuredMs);
    }

    std::expected<z3::check_result, Stop> check() {
        const auto start = Budget::Clock::now();
        const auto limit = budget.limit(start);
        if (limit.milliseconds == 0) return std::unexpected(Stop::TotalTimeout);
        if (limit.milliseconds != configuredMs) {
            configuredMs = limit.milliseconds;
            solver.set("timeout", configuredMs);
        }
        auto answer = solver.check();
        const auto end = Budget::Clock::now();
        if (budget.expired(end)) return std::unexpected(Stop::TotalTimeout);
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
};
} // namespace native
