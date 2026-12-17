// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <vector>

namespace slang::ast {
class AssertionExpr;
class Expression;
} // namespace slang::ast

namespace native::frontend {
struct SequenceTerm {
    int start;
    int count;
    const slang::ast::Expression *expression;
};

// Offsets are relative to the start of an attempt, or to the last
// antecedent sample for an implication's consequent.
std::vector<SequenceTerm> sequence(const slang::ast::AssertionExpr &expr, int delay);
} // namespace native::frontend
