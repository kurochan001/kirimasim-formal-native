// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "encoding.hpp"
#include "queries.hpp"

namespace native {
void record(const Encoder &encoder, const z3::model &solution, Witness &witness, int end);

// Prefer a path without reset pulses. Otherwise drop each pulse the goal does
// not need. The caller has asserted the goal, and any inconclusive query keeps
// the pulse, so the witness stays valid.
void simplify(const Encoder &encoder, Queries &queries, Witness &witness, int end);
} // namespace native
