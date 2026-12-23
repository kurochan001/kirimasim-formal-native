// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <z3++.h>

namespace native {
// Interrupts a query of Z3 when the whole run has to end. It can also enforce the
// limit of each query. A Z3 timeout starts and joins a timer for each query, which
// can take longer than the query.
class Watchdog {
    using Clock = Budget::Clock;
    z3::context &ctx;
    const Budget &budget;
    const bool limitsQueries;
    std::optional<Clock::time_point> started; // Empty between queries.
    std::atomic<int> reason = -1;
    std::mutex mutex;
    std::condition_variable done;
    bool finished = false;
    std::thread thread;

    void run() {
        std::unique_lock lock(mutex);
        while (!done.wait_for(lock, std::chrono::milliseconds(10), [&] { return finished; })) {
            const auto now = Clock::now();
            if (auto stop = budget.stopped(now))
                reason = static_cast<int>(*stop);
            else if (reason < 0 && limitsQueries && started &&
                     now - *started > std::chrono::milliseconds(budget.queryMs))
                reason = static_cast<int>(Stop::QueryTimeout);
            // A query that has just begun can miss an interrupt, so repeat it. Between
            // two queries it would make a later call fail.
            if (reason >= 0 && started) ctx.interrupt();
        }
    }

  public:
    Watchdog(z3::context &ctx, const Budget &budget, bool limitsQueries = true)
        : ctx(ctx), budget(budget), limitsQueries(limitsQueries), thread([this] { run(); }) {}
    Watchdog(const Watchdog &) = delete;
    Watchdog &operator=(const Watchdog &) = delete;
    ~Watchdog() {
        {
            std::lock_guard lock(mutex);
            finished = true;
        }
        done.notify_one();
        thread.join();
    }

    void begin() {
        std::lock_guard lock(mutex);
        started = Clock::now();
    }
    void end() {
        std::lock_guard lock(mutex);
        started.reset();
    }
    std::optional<Stop> fired() const {
        const int value = reason;
        return value < 0 ? std::nullopt : std::optional(static_cast<Stop>(value));
    }
};
} // namespace native
