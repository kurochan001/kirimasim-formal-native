// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "cone.hpp"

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
    // The clauses hold in every reachable state and rule out a failure, together
    // with the given relations at these positions.
    std::optional<std::vector<Clause>> invariant;
    std::vector<std::size_t> relations;
    // Otherwise some failing check starts this many samples after the first.
    int steps = 0;
    std::optional<Stop> stop;
    unsigned frames = 0, queries = 0;
};

// Targets last at most two samples and assumptions one. All relations together
// have to hold initially and after every legal step. The cone has everything that the
// targets and relations depend on.
Reachability reach(const Model &model, const Cone &cone,
                   const std::vector<const Property *> &targets,
                   const std::vector<ExprId> &relations, const Budget &budget);
} // namespace native
