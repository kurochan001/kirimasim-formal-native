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
// A condition at one sample. Offsets count from the start of the attempt.
struct SequenceTerm {
    int offset;
    // Holds if the expression is true or, with an item of a case, if both are equal.
    const slang::ast::Expression *expression = nullptr;
    const slang::ast::Expression *item = nullptr;
    // Without an expression it holds unless all of these do. None of them is later.
    std::vector<SequenceTerm> unless = {};
    // The sequence also asks for the opposite, as b[->1] does. In simulation X is neither.
    bool counted = false;
};

// One way to match. The terms are in the order of their offsets, and the match ends at "end",
// also if no term reads that sample. An empty match ends before it starts.
struct Match {
    std::vector<SequenceTerm> terms;
    int end = -1;
};
using Matches = std::vector<Match>;

// Every sample and every alternative costs formulas, so a range must not multiply freely.
inline constexpr int maxSamples = 256;
inline constexpr std::size_t maxAlternatives = 256;

// The use of a named sequence or property, or null. slang has put the arguments in its body.
const slang::ast::AssertionInstanceExpression *instance(const slang::ast::AssertionExpr &expr);

// A named sequence or property may have its own clock.
using CheckClock = std::function<void(const slang::ast::TimingControl &)>;

// Whether the expression is a sequence, which can also be used as a property.
bool isSequence(const slang::ast::AssertionExpr &expr);
// Every way to match, as ##[1:3] or "or" allow several. A property leaves out the empty ones,
// as nothing can overlap with them. One that begins a sample after the match would count them.
Matches sequence(const slang::ast::AssertionExpr &expr, const CheckClock &clock, int delay = 0);
// The same match, "shift" samples later.
Match shifted(const Match &match, int shift);
// Both match from the same start, and the later end counts.
Match together(const Match &one, const Match &other);

// Whether a part of a sequence has no upper bound. It then needs an automaton.
struct Automaton;
bool isOpen(const slang::ast::AssertionExpr &expr);
Automaton openSequence(const slang::ast::AssertionExpr &expr, const CheckClock &clock,
                       int delay = 0);
} // namespace native::frontend
