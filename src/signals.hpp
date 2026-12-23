// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

namespace native {
// From now on SIGINT, SIGTERM, SIGHUP and SIGXCPU end the search instead of the
// process. A second signal of the same kind still ends the process at once, and
// signals that the caller ignores stay ignored.
void catchSignals();
// The first signal received, or zero.
int caughtSignal();
// End the process by the signal received, if any, as if it had not been caught.
void raiseCaughtSignal();
} // namespace native
