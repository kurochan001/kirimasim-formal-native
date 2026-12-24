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
    int offset;
    const slang::ast::Expression *expression;
};
// One way to match a sequence. The offsets count from the start of the attempt and do not
// decrease. The last term is at the end of the match.
using Alternative = std::vector<SequenceTerm>;

// The use of a named sequence or property, or null. slang has put the arguments in its body.
const slang::ast::AssertionInstanceExpression *instance(const slang::ast::AssertionExpr &expr);

// Every way to match, as ##[1:3] or "or" allow several. A named sequence may have its own clock.
using CheckClock = std::function<void(const slang::ast::TimingControl &)>;
std::vector<Alternative> sequence(const slang::ast::AssertionExpr &expr, const CheckClock &clock);
} // namespace native::frontend
