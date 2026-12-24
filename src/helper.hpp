// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
// A register that the checker adds for a proof. It starts at 0 and takes the value of "next"
// at each clock edge. Each level in "resets" is an asynchronous reset to 0. These are the
// inputs of the disable condition that can change between two samples.
struct Helper {
    std::string name, label;
    ExprId next;
    std::vector<BitLevel> resets;
};

// Proofs look at single steps. Let registers carry what an assumption, or an assertion without
// an upper bound, still has to know about earlier samples. Afterwards every assumption is a
// condition on one sample, and no property is open.
std::vector<Helper> addHelpers(Model &model);

// The expression in SystemVerilog. It has the same width, sign and value in any context.
// Nothing if it depends on something that has no name in the design.
std::optional<std::string> textOf(const Model &model, ExprId id);
} // namespace native
