// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <chrono>
#include <cstdint>
#include <optional>
#include <string_view>

namespace native {
enum class Stop { QueryTimeout, TotalTimeout, MemoryLimit, Interrupted, Unknown };

constexpr std::string_view nameOf(Stop stop) {
    switch (stop) {
        case Stop::QueryTimeout:
            return "query_timeout";
        case Stop::TotalTimeout:
            return "total_timeout";
        case Stop::MemoryLimit:
            return "memory_limit";
        case Stop::Interrupted:
            return "interrupted";
        case Stop::Unknown:
            return "unknown";
    }
    return "unknown";
}

// The other reasons concern one query. The run goes on after it.
constexpr bool endsRun(Stop stop) {
    return stop == Stop::TotalTimeout || stop == Stop::MemoryLimit || stop == Stop::Interrupted;
}

struct Limit {
    unsigned milliseconds;
    Stop timeout;
};

// One running total for a goal, or for work several goals share. Keep the clock's
// resolution until the report, even when individual solver calls are very short.
struct Metrics {
    using Duration = std::chrono::steady_clock::duration;
    Duration elapsed{}, solver{}, longest{};
    std::uint64_t queries = 0, attempts = 0, units = 0;
    int slowestSample = -1;
};

struct Budget {
    using Clock = std::chrono::steady_clock;
    Clock::time_point started = Clock::now();
    unsigned queryMs = 3000;
    bool profile = false;
    Metrics *active = nullptr; // Only set during a measured part of a bounded search.
    std::optional<unsigned> totalSeconds;
    // Counts what Z3 has allocated, in units of 2^20 bytes.
    std::optional<unsigned> memoryMb;

    // Z3 interprets zero as unlimited. A fraction of a millisecond left cannot fund a query.
    Limit limit(Clock::time_point now) const {
        using namespace std::chrono;
        if (totalSeconds) {
            auto left =
                duration_cast<milliseconds>(seconds(*totalSeconds) - (now - started)).count();
            if (left <= 0) return {0, Stop::TotalTimeout};
            if (left <= queryMs) return {static_cast<unsigned>(left), Stop::TotalTimeout};
        }
        return {queryMs, Stop::QueryTimeout};
    }

    // The reason to end the whole run: a signal, the memory limit or the total time.
    std::optional<Stop> stopped(Clock::time_point now = Clock::now()) const;
};

struct Options {
    Budget budget;
    bool details = false;
};
} // namespace native
