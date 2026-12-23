// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "budget.hpp"
#include "signals.hpp"
#include <atomic>
#include <z3.h>

namespace native {
std::optional<Stop> Budget::stopped(Clock::time_point now) const {
    // Z3 frees memory after a search. The run ends all the same.
    static std::atomic<bool> full = false;
    if (caughtSignal()) return Stop::Interrupted;
    if (memoryMb && !full && Z3_get_estimated_alloc_size() >> 20 >= *memoryMb) full = true;
    if (full) return Stop::MemoryLimit;
    if (totalSeconds && now - started >= std::chrono::seconds(*totalSeconds))
        return Stop::TotalTimeout;
    return std::nullopt;
}
} // namespace native
