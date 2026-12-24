// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <functional>
#include <vector>

namespace slang::ast {
class AssertionExpr;
class AssertionInstanceExpression;
class Expression;
class TimingControl;
} // namespace slang::ast

namespace native::frontend {
struct SequenceTerm {
    int start;
    int count;
    const slang::ast::Expression *expression;
};

// The use of a named sequence or property, or null. slang has put the arguments in its body.
const slang::ast::AssertionInstanceExpression *instance(const slang::ast::AssertionExpr &expr);

// Offsets are relative to the start of an attempt, or to the last
// antecedent sample for an implication's consequent. A named sequence may have its own clock.
using CheckClock = std::function<void(const slang::ast::TimingControl &)>;
std::vector<SequenceTerm> sequence(const slang::ast::AssertionExpr &expr, int delay,
                                   const CheckClock &clock);
} // namespace native::frontend
