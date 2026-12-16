// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <chrono>
#include <optional>
#include <string_view>

namespace native {
enum class Stop { QueryTimeout, TotalTimeout, Unknown };

constexpr std::string_view nameOf(Stop stop) {
    switch (stop) {
        case Stop::QueryTimeout:
            return "query_timeout";
        case Stop::TotalTimeout:
            return "total_timeout";
        case Stop::Unknown:
            return "unknown";
    }
    return "unknown";
}

struct Limit {
    unsigned milliseconds;
    Stop timeout;
};

struct Budget {
    using Clock = std::chrono::steady_clock;
    Clock::time_point started = Clock::now();
    unsigned queryMs = 3000;
    std::optional<unsigned> totalSeconds;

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

    bool expired(Clock::time_point now) const {
        return totalSeconds && now - started >= std::chrono::seconds(*totalSeconds);
    }
};

struct Options {
    Budget budget;
    bool details = false;
};
} // namespace native
