// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "automaton.hpp"
#include <slang/text/SourceLocation.h>

namespace native::frontend {
// If "before" matches, some way must match as well. Without a way it must never match.
struct Clause {
    enum Rule {
        Never, // The sequence must not match.
        Weak,  // It must not become impossible that it matches.
        Strong // It must match, so an endless path can break the clause as well.
    };
    Match before = {};
    Matches ways = {};
    // Without an upper bound, only this sequence with a rule. The negation has the other rule,
    // if there is one.
    std::optional<Automaton> open = std::nullopt;
    Rule rule = Never;
    std::optional<Rule> negated = std::nullopt;
    // The sequence that it comes from, for a message.
    slang::SourceRange place = slang::SourceRange::NoLocation;
};

// Matches at the first sample at which the clause has failed.
Automaton failure(const Clause &one);
// A property holds if all of its clauses do.
std::vector<Clause> property(const slang::ast::AssertionExpr &expr, const CheckClock &clock);
// The ways to match what a cover looks for, a sequence or s1 #-# s2.
Matches cover(const slang::ast::AssertionExpr &expr, const CheckClock &clock);
Automaton openCover(const slang::ast::AssertionExpr &expr, const CheckClock &clock);
} // namespace native::frontend
