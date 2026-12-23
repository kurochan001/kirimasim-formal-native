// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "signals.hpp"
#include <atomic>
#include <csignal>
#include <iostream>
#include <signal.h>
#include <z3++.h>

namespace native {
namespace {
std::atomic<int> caught = 0;
static_assert(std::atomic<int>::is_always_lock_free);

extern "C" void remember(int signal) {
    int none = 0;
    caught.compare_exchange_strong(none, signal);
}
} // namespace

void catchSignals() {
    // Z3 would take SIGINT during a query and end only that query.
    z3::set_param("ctrl_c", false);
    for (int signal : {SIGINT, SIGTERM, SIGHUP, SIGXCPU}) {
        struct sigaction action = {};
        if (sigaction(signal, nullptr, &action) || action.sa_handler == SIG_IGN) continue;
        action.sa_handler = remember;
        action.sa_flags = static_cast<int>(SA_RESETHAND | SA_RESTART);
        sigemptyset(&action.sa_mask);
        sigaction(signal, &action, nullptr);
    }
}

int caughtSignal() { return caught; }

void raiseCaughtSignal() {
    const int signal = caught;
    if (!signal) return;
    std::cout.flush();
    std::cerr << "stopped by signal " << signal << '\n';
    std::signal(signal, SIG_DFL);
    std::raise(signal);
}
} // namespace native
