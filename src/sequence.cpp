// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "sequence.hpp"
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/syntax/SyntaxNode.h>
#include <algorithm>

namespace native::frontend {
using namespace slang::ast;

static std::pair<int, int> bounded(SequenceRange range) {
    require(range.max && *range.max <= 256,
            "expected a delay or repetition count with an upper bound up to 256");
    return {static_cast<int>(range.min), static_cast<int>(*range.max)};
}

static std::pair<int, int> consecutive(const std::optional<SequenceRepetition> &repeat) {
    if (!repeat) return {1, 1};
    require(repeat->kind == SequenceRepetition::Consecutive, "expected a consecutive repetition");
    const auto range = bounded(repeat->range);
    require(range.first > 0, "empty sequence is not supported");
    return range;
}

const AssertionInstanceExpression *instance(const AssertionExpr &expr) {
    auto simple = expr.as_if<SimpleAssertionExpr>();
    auto use = simple ? simple->expr.as_if<AssertionInstanceExpression>() : nullptr;
    if (use)
        require(!use->isRecursiveProperty && use->localVars.empty(),
                "a named property or sequence cannot have variables or use itself: " +
                    std::string(use->symbol.name));
    return use;
}

namespace {
using Alternatives = std::vector<Alternative>;

int endOf(const Alternative &one) { return one.empty() ? 0 : one.back().offset; }

// Every sample and every alternative costs formulas, so a range must not multiply freely.
void add(Alternatives &result, Alternative one) {
    require(one.size() <= 256 && endOf(one) < 256, "sequence exceeds 256 samples or terms");
    require(result.size() < 256, "sequence has more than 256 alternatives");
    result.push_back(std::move(one));
}

void append(Alternative &one, const Alternative &next, int start) {
    for (const auto &term : next)
        one.push_back({start + term.offset, term.expression});
}

// The second sequence starts "delay" samples after the first one ends.
Alternatives follow(const Alternatives &first, std::pair<int, int> delay,
                    const Alternatives &second) {
    Alternatives result;
    for (const auto &one : first)
        for (int wait = delay.first; wait <= delay.second; ++wait)
            for (const auto &next : second) {
                auto both = one;
                append(both, next, endOf(one) + wait);
                add(result, std::move(both));
            }
    return result;
}

Alternatives repeat(std::pair<int, int> count, const Alternatives &body) {
    Alternatives result;
    auto some = body;
    for (int i = 1; i <= count.second; ++i) {
        if (i > 1) some = follow(some, {1, 1}, body);
        if (i >= count.first)
            for (const auto &one : some)
                add(result, one);
    }
    return result;
}

// Both sequences match, the second one from "shift" samples later.
Alternative together(Alternative one, const Alternative &other, int shift = 0) {
    append(one, other, shift);
    std::ranges::stable_sort(one, {}, &SequenceTerm::offset);
    return one;
}

Alternatives combine(BinaryAssertionOperator op, const Alternatives &left,
                     const Alternatives &right) {
    Alternatives result;
    if (op == BinaryAssertionOperator::Or) {
        for (const auto *side : {&left, &right})
            for (const auto &one : *side)
                add(result, one);
        return result;
    }
    for (const auto &one : left)
        for (const auto &other : right) {
            const int spare = endOf(other) - endOf(one);
            if (op == BinaryAssertionOperator::And) {
                add(result, together(one, other));
            } else if (op == BinaryAssertionOperator::Intersect) {
                if (spare == 0) add(result, together(one, other));
            } else if (op == BinaryAssertionOperator::Throughout) {
                // The condition holds at each sample of the other sequence.
                require(one.size() == 1 && endOf(one) == 0, "expected a condition for throughout");
                auto all = other;
                for (int i = 0; i <= endOf(other); ++i)
                    all.push_back({i, one.front().expression});
                std::ranges::stable_sort(all, {}, &SequenceTerm::offset);
                add(result, std::move(all));
            } else if (op == BinaryAssertionOperator::Within) {
                for (int shift = 0; shift <= spare; ++shift)
                    add(result, together(other, one, shift));
            } else
                throw std::invalid_argument("unsupported temporal operator");
        }
    require(!result.empty(), "the lengths of the two sequences never fit");
    return result;
}

Alternatives expand(const AssertionExpr &part, const CheckClock &clock) {
    Place place(part.syntax ? part.syntax->sourceRange() : slang::SourceRange::NoLocation);
    if (auto concat = part.as_if<SequenceConcatExpr>()) {
        Alternatives result(1);
        for (auto &element : concat->elements)
            result = follow(result, bounded(element.delay), expand(*element.sequence, clock));
        return result;
    }
    if (auto clocked = part.as_if<ClockingAssertionExpr>()) {
        clock(clocked->clocking);
        return expand(clocked->expr, clock);
    }
    if (auto group = part.as_if<SequenceWithMatchExpr>()) {
        require(group->matchItems.empty(), "a sequence cannot assign variables");
        return repeat(consecutive(group->repetition), expand(group->expr, clock));
    }
    if (auto pair = part.as_if<BinaryAssertionExpr>())
        return combine(pair->op, expand(pair->left, clock), expand(pair->right, clock));
    auto simple = part.as_if<SimpleAssertionExpr>();
    require(simple, "unsupported property expression");
    auto use = instance(part);
    return repeat(consecutive(simple->repetition),
                  use ? expand(use->body, clock) : Alternatives{{{0, &simple->expr}}});
}
} // namespace

std::vector<Alternative> sequence(const AssertionExpr &expr, const CheckClock &clock) {
    return expand(expr, clock);
}

} // namespace native::frontend
