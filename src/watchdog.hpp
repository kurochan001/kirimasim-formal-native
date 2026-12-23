// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <z3++.h>

namespace native {
// Interrupts Z3 when a query or the whole run is over its limit. A Z3 timeout
// starts and joins a timer for each query, which can take longer than the query.
class Watchdog {
    using Clock = Budget::Clock;
    z3::context &ctx;
    const Budget &budget;
    std::atomic<Clock::rep> started = 0; // Zero between queries.
    std::atomic<int> reason = -1;
    std::mutex mutex;
    std::condition_variable done;
    bool finished = false;
    std::thread thread;

    void run() {
        std::unique_lock lock(mutex);
        while (!done.wait_for(lock, std::chrono::milliseconds(10), [&] { return finished; })) {
            const auto now = Clock::now();
            const Clock::rep start = started;
            if (budget.expired(now))
                reason = static_cast<int>(Stop::TotalTimeout);
            else if (reason < 0 && start &&
                     now.time_since_epoch() - Clock::duration(start) >
                         std::chrono::milliseconds(budget.queryMs))
                reason = static_cast<int>(Stop::QueryTimeout);
            // An interrupt between two queries has no effect, so repeat it.
            if (reason >= 0) ctx.interrupt();
        }
    }

  public:
    Watchdog(z3::context &ctx, const Budget &budget)
        : ctx(ctx), budget(budget), thread([this] { run(); }) {}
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

    void begin() { started = Clock::now().time_since_epoch().count(); }
    void end() { started = 0; }
    std::optional<Stop> fired() const {
        const int value = reason;
        return value < 0 ? std::nullopt : std::optional(static_cast<Stop>(value));
    }
};
} // namespace native
