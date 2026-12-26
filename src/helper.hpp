// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <string>
#include <string_view>

namespace native {
// A name that nothing in the design has.
std::string newName(const Model &model, std::string_view text, std::string_view ending);

// Proofs look at single steps. Let registers carry what an assumption, or an assertion without
// an upper bound, still has to know about earlier samples. Afterwards every assumption is a
// condition on one sample, and no property is open.
void addHelpers(Model &model);

// Let any set of clocks have an edge at a sample, except for the empty one. Registers change and
// properties look only at the edges of their own clock, so samples count for each clock alone.
// Registers carry what a property has to know about them. Afterwards each property is a
// condition on one sample.
void separateClocks(Model &model);

// The expression in SystemVerilog. It has the same width, sign and value in any context.
// Nothing if it depends on something that has no name in the design.
std::optional<std::string> textOf(const Model &model, ExprId id);
} // namespace native
