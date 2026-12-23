// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "cone.hpp"

namespace native {
// A statement about whole registers, such as free + used == 6'd40, in RTL syntax.
struct Relation {
    ExprId test;
    std::string text;
};

// Guess relations from random legal paths and keep those that together hold
// initially and after every legal step. Like the search that uses them, this only
// proposes parts of an invariant. The result has a list for each group, about the
// registers that this group depends on. A list is empty if time runs out.
std::vector<std::vector<Relation>> findRelations(Model &model, const std::vector<GoalGroup> &groups,
                                                 const Budget &budget);
} // namespace native
