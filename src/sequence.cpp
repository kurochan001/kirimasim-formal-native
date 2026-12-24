// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "sequence.hpp"
#include "automaton.hpp"
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/syntax/SyntaxNode.h>
#include <algorithm>

namespace native::frontend {
using namespace slang::ast;

static std::pair<int, int> bounded(SequenceRange range) {
    require(range.max && *range.max <= maxSamples,
            "expected a delay or repetition count with an upper bound up to 256");
    return {static_cast<int>(range.min), static_cast<int>(*range.max)};
}

static std::pair<int, int> consecutive(const std::optional<SequenceRepetition> &repeat) {
    if (!repeat) return {1, 1};
    require(repeat->kind == SequenceRepetition::Consecutive, "expected a consecutive repetition");
    return bounded(repeat->range);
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

static void shift(std::vector<SequenceTerm> &terms, int count) {
    for (auto &term : terms) {
        term.offset += count;
        shift(term.unless, count);
    }
}

Match shifted(const Match &match, int count) {
    auto result = match;
    shift(result.terms, count);
    result.end += count;
    return result;
}

Match together(const Match &one, const Match &other) {
    auto result = one;
    result.terms.insert(result.terms.end(), other.terms.begin(), other.terms.end());
    std::ranges::stable_sort(result.terms, {}, &SequenceTerm::offset);
    result.end = std::max(one.end, other.end);
    return result;
}

namespace {
void add(Matches &result, Match one) {
    require(one.terms.size() <= maxSamples && one.end < maxSamples,
            "sequence exceeds 256 samples or terms");
    require(result.size() < maxAlternatives, "sequence has more than 256 alternatives");
    result.push_back(std::move(one));
}

// The second sequence starts "delay" samples after the first one ends. An empty match takes no
// sample, so the delay on its other side is one shorter, and without a delay there is no match.
Matches follow(const Matches &first, std::pair<int, int> delay, const Matches &second) {
    Matches result;
    for (const auto &one : first)
        for (int wait = delay.first; wait <= delay.second; ++wait)
            for (const auto &next : second) {
                if (wait == 0 && (one.end < 0 || next.end < 0)) continue;
                auto both = together(one, shifted(next, one.end + wait));
                both.end = one.end + wait + next.end;
                add(result, std::move(both));
            }
    return result;
}

Matches repeat(std::pair<int, int> count, const Matches &body) {
    Matches result, some = body;
    if (count.first == 0) add(result, {});
    for (int i = 1; i <= count.second; ++i) {
        if (i > 1) some = follow(some, {1, 1}, body);
        if (i >= count.first)
            for (const auto &one : some)
                add(result, one);
    }
    return result;
}

Matches combine(BinaryAssertionOperator op, const Matches &left, const Matches &right) {
    Matches result;
    if (op == BinaryAssertionOperator::Or) {
        for (const auto *side : {&left, &right})
            for (const auto &one : *side)
                add(result, one);
        return result;
    }
    for (const auto &one : left)
        for (const auto &other : right) {
            if (op == BinaryAssertionOperator::And) {
                add(result, together(one, other));
            } else if (op == BinaryAssertionOperator::Intersect) {
                if (one.end == other.end) add(result, together(one, other));
            } else if (op == BinaryAssertionOperator::Throughout) {
                // The condition holds at each sample of the other sequence.
                require(one.terms.size() == 1 && one.end == 0,
                        "expected a condition for throughout");
                auto all = other;
                for (int i = 0; i <= other.end; ++i)
                    all = together(all, shifted({one.terms, 0}, i));
                add(result, {all.terms, other.end});
            } else if (op == BinaryAssertionOperator::Within) {
                for (int start = 0; start + one.end <= other.end; ++start) {
                    add(result, together(other, shifted(one, start)));
                    if (one.end < 0) break;
                }
            } else
                throw std::invalid_argument("unsupported temporal operator");
        }
    return result;
}

// Among the matches from one start only those with the earliest end count.
Matches firstOf(const Matches &all) {
    Matches result;
    for (const auto &one : all) {
        auto only = one;
        bool possible = true;
        for (const auto &other : all) {
            if (other.end >= one.end) continue;
            // A match without a condition is always there.
            possible = possible && !other.terms.empty();
            only = together(only, {{{other.end, nullptr, nullptr, other.terms}}, other.end});
        }
        if (possible) add(result, std::move(only));
    }
    return result;
}

Matches expand(const AssertionExpr &part, const CheckClock &clock) {
    Place place(part.syntax ? part.syntax->sourceRange() : slang::SourceRange::NoLocation);
    if (auto concat = part.as_if<SequenceConcatExpr>()) {
        Matches result;
        for (auto &element : concat->elements) {
            const auto delay = bounded(element.delay);
            const auto next = expand(*element.sequence, clock);
            if (&element != concat->elements.data()) {
                result = follow(result, delay, next);
                continue;
            }
            for (int wait = delay.first; wait <= delay.second; ++wait)
                for (const auto &one : next)
                    add(result, shifted(one, wait));
        }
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
    if (auto first = part.as_if<FirstMatchAssertionExpr>()) {
        require(first->matchItems.empty(), "a sequence cannot assign variables");
        return firstOf(expand(first->seq, clock));
    }
    if (auto pair = part.as_if<BinaryAssertionExpr>()) {
        auto result = combine(pair->op, expand(pair->left, clock), expand(pair->right, clock));
        require(!result.empty(), "the lengths of the two sequences never fit");
        return result;
    }
    auto simple = part.as_if<SimpleAssertionExpr>();
    require(simple, "unsupported property expression");
    const auto count = consecutive(simple->repetition);
    if (auto use = instance(part)) return repeat(count, expand(use->body, clock));
    return repeat(count, {{{{0, &simple->expr}}, 0}});
}
} // namespace

bool isSequence(const AssertionExpr &expr) {
    if (auto use = instance(expr)) return use->symbol.kind == SymbolKind::Sequence;
    if (auto clocked = expr.as_if<ClockingAssertionExpr>()) return isSequence(clocked->expr);
    if (auto pair = expr.as_if<BinaryAssertionExpr>()) {
        using enum BinaryAssertionOperator;
        if (pair->op == Intersect || pair->op == Throughout || pair->op == Within) return true;
        return (pair->op == And || pair->op == Or) && isSequence(pair->left) &&
               isSequence(pair->right);
    }
    return expr.kind == AssertionExprKind::Simple ||
           expr.kind == AssertionExprKind::SequenceConcat ||
           expr.kind == AssertionExprKind::SequenceWithMatch ||
           expr.kind == AssertionExprKind::FirstMatch;
}

Matches sequence(const AssertionExpr &expr, const CheckClock &clock, int delay) {
    auto result = expand(expr, clock);
    const auto empty = std::erase_if(result, [](const Match &one) { return one.end < 0; });
    require(!empty || !delay, "|=> and #=# after a sequence with an empty match");
    require(!result.empty(), "the sequence never matches");
    return result;
}

static bool isOpen(const std::optional<SequenceRepetition> &repeat) {
    return repeat && (repeat->kind != SequenceRepetition::Consecutive || !repeat->range.max);
}

bool isOpen(const AssertionExpr &expr) {
    if (auto simple = expr.as_if<SimpleAssertionExpr>()) {
        auto use = instance(expr);
        return isOpen(simple->repetition) || (use && isOpen(use->body));
    }
    if (auto concat = expr.as_if<SequenceConcatExpr>())
        return std::ranges::any_of(concat->elements, [](const auto &element) {
            return !element.delay.max || isOpen(*element.sequence);
        });
    if (auto group = expr.as_if<SequenceWithMatchExpr>())
        return isOpen(group->repetition) || isOpen(group->expr);
    if (auto first = expr.as_if<FirstMatchAssertionExpr>()) return isOpen(first->seq);
    if (auto clocked = expr.as_if<ClockingAssertionExpr>()) return isOpen(clocked->expr);
    if (auto strength = expr.as_if<StrongWeakAssertionExpr>()) return isOpen(strength->expr);
    auto pair = expr.as_if<BinaryAssertionExpr>();
    return pair && (isOpen(pair->left) || isOpen(pair->right));
}

static Count countOf(SequenceRange range) {
    require(range.min <= maxSamples && (!range.max || *range.max <= maxSamples),
            "expected a delay or repetition count up to 256");
    std::optional<int> max;
    if (range.max) max = static_cast<int>(*range.max);
    return {static_cast<int>(range.min), max};
}

static Automaton repeated(const std::optional<SequenceRepetition> &repetition, Automaton body) {
    if (!repetition) return body;
    const auto count = countOf(repetition->range);
    if (repetition->kind == SequenceRepetition::Consecutive) return repeat(body, count);
    // b[->n] ends at the n-th b, and b[=n] goes on until the next one.
    require(body.states.size() == 1 && !body.empty, "expected a condition before [->n] or [=n]");
    for (auto &term : body.states.front().terms)
        term.counted = true;
    const auto none = repeat(sample({{0, nullptr, nullptr, body.states.front().terms}}),
                             {0, std::nullopt});
    const auto all = repeat(follow(none, {1, 1}, body), count);
    return repetition->kind == SequenceRepetition::GoTo ? all : follow(all, {1, 1}, none);
}

// The same as "expand" with an automaton instead of a list.
static Automaton build(const AssertionExpr &part, const CheckClock &clock) {
    Place place(part.syntax ? part.syntax->sourceRange() : slang::SourceRange::NoLocation);
    if (auto concat = part.as_if<SequenceConcatExpr>()) {
        // The first delay counts from the start, as if an empty sequence came before it.
        Automaton result{{}, true};
        for (auto &element : concat->elements) {
            auto delay = countOf(element.delay);
            if (&element == concat->elements.data()) {
                ++delay.first;
                if (delay.second) ++*delay.second;
            }
            result = follow(result, delay, build(*element.sequence, clock));
        }
        return result;
    }
    if (auto clocked = part.as_if<ClockingAssertionExpr>()) {
        clock(clocked->clocking);
        return build(clocked->expr, clock);
    }
    if (auto group = part.as_if<SequenceWithMatchExpr>()) {
        require(group->matchItems.empty(), "a sequence cannot assign variables");
        return repeated(group->repetition, build(group->expr, clock));
    }
    if (auto first = part.as_if<FirstMatchAssertionExpr>()) {
        require(first->matchItems.empty(), "a sequence cannot assign variables");
        return firstOf(build(first->seq, clock));
    }
    if (auto pair = part.as_if<BinaryAssertionExpr>()) {
        const auto left = build(pair->left, clock), right = build(pair->right, clock);
        switch (pair->op) {
            case BinaryAssertionOperator::Or:
                return unite(left, right);
            case BinaryAssertionOperator::And:
            case BinaryAssertionOperator::Intersect:
                return both(left, right, pair->op == BinaryAssertionOperator::Intersect);
            case BinaryAssertionOperator::Throughout:
                require(left.states.size() == 1 && !left.empty && left.states.front().next.empty(),
                        "expected a condition for throughout");
                return throughout(left.states.front().terms, right);
            case BinaryAssertionOperator::Within:
                return within(left, right);
            default:
                throw std::invalid_argument("unsupported temporal operator");
        }
    }
    auto simple = part.as_if<SimpleAssertionExpr>();
    require(simple, "unsupported property expression");
    if (auto use = instance(part)) return repeated(simple->repetition, build(use->body, clock));
    return repeated(simple->repetition, sample({{0, &simple->expr}}));
}

Automaton openSequence(const AssertionExpr &expr, const CheckClock &clock, int delay) {
    auto result = build(expr, clock);
    require(!result.empty || !delay, "|=> and #=# after a sequence with an empty match");
    result.empty = false;
    require(result.matches(), "the sequence never matches");
    return result;
}

} // namespace native::frontend
