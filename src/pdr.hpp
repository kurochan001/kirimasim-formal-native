// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
// A value of one bit of a register or memory word. Bit 0 is the least significant.
struct StateBit {
    std::string state;
    unsigned bit;
    bool value;
};
// At least one of the bits has the given value.
using Clause = std::vector<StateBit>;

// The result of a property directed reachability search. It is only a proposal:
// the caller checks an invariant or a failing path again without this code.
struct Reachability {
    // The clauses hold in every reachable state and rule out a failure.
    std::optional<std::vector<Clause>> invariant;
    // Otherwise some failing check starts this many samples after the first.
    int steps = 0;
    std::optional<Stop> stop;
    unsigned frames = 0, queries = 0;
};

// Targets last at most two samples and assumptions one.
Reachability reach(const Model &model, const std::vector<const Property *> &targets,
                   const Budget &budget);
} // namespace native
