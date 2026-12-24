// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "property.hpp"
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/syntax/SyntaxNode.h>

namespace native::frontend {
using namespace slang::ast;

static slang::SourceRange rangeOf(const AssertionExpr &expr) {
    return expr.syntax ? expr.syntax->sourceRange() : slang::SourceRange::NoLocation;
}

namespace {
using Clauses = std::vector<Clause>;
constexpr auto endless = "only a path without an end can break this property, so it needs an "
                         "upper bound";

void add(Clauses &result, Clause one) {
    int last = one.before.end;
    for (const auto &way : one.ways)
        last = std::max(last, way.end);
    require(last < maxSamples, "property spans more than 256 samples");
    require(result.size() < maxAlternatives && one.ways.size() <= maxAlternatives,
            "property has more than 256 cases");
    result.push_back(std::move(one));
}

Clause never(const Clause &source, Automaton sequence) {
    return {.open = std::move(sequence), .place = source.place};
}

Clauses later(const Clauses &all, int shift) {
    Clauses result;
    for (auto one : all) {
        if (one.open && shift) one.open = follow(sample(), {shift, shift}, *one.open);
        // Without a condition there is nothing to move, and none may appear.
        if (one.before.end >= 0) one.before = shifted(one.before, shift);
        for (auto &way : one.ways)
            way = shifted(way, shift);
        add(result, std::move(one));
    }
    return result;
}

Clauses both(Clauses one, const Clauses &other) {
    for (const auto &clause : other)
        add(one, clause);
    return one;
}

// It has failed once some clause on each side has.
Clauses either(const Clauses &left, const Clauses &right) {
    Clauses result;
    for (const auto &one : left)
        for (const auto &other : right) {
            if (one.open || other.open) {
                // Neither side fails alone, so this belongs to the whole of both.
                add(result, {.open = both(failure(one), failure(other), false)});
                continue;
            }
            auto ways = one.ways;
            ways.insert(ways.end(), other.ways.begin(), other.ways.end());
            add(result, {together(one.before, other.before), std::move(ways)});
        }
    return result;
}

// Some clause must fail: its condition matches, and none of its ways does.
Clauses opposite(const Clauses &all) {
    std::optional<Clauses> result;
    for (const auto &one : all) {
        Clauses fails;
        if (one.open) {
            require(one.negated.has_value(), endless);
            fails.push_back(one);
            fails.back().rule = *one.negated;
            fails.back().negated = one.rule;
        }
        if (one.before.end >= 0) add(fails, {{}, {one.before}});
        for (const auto &way : one.ways)
            add(fails, {way, {}});
        result = result ? either(*result, fails) : fails;
    }
    return result.value();
}

// The property holds from the end of each match on.
Clauses after(const Matches &matches, int delay, const Clauses &rest) {
    Clauses result, closed;
    for (const auto &one : rest)
        if (one.open)
            add(result, never(one, follow(automaton(matches), {delay, delay}, failure(one))));
        else
            closed.push_back(one);
    for (const auto &match : matches)
        for (const auto &one : later(closed, match.end + delay))
            add(result, {together(match, one.before), one.ways});
    return result;
}

Clauses after(const Automaton &matches, int delay, const Clauses &rest) {
    Clauses result;
    for (const auto &one : rest)
        add(result, never(one, follow(matches, {delay, delay}, failure(one))));
    return result;
}

Clauses after(const AssertionExpr &left, const CheckClock &clock, int delay, const Clauses &rest) {
    return isOpen(left) ? after(openSequence(left, clock, delay), delay, rest)
                        : after(sequence(left, clock, delay), delay, rest);
}

Match condition(const Expression &expr, const Expression *item = nullptr) {
    return {{{0, &expr, item}}, 0};
}

Match unless(const Match &match) {
    return {{{match.end, nullptr, nullptr, match.terms}}, match.end};
}

// One sample at which a property fails that reads only this sample.
Automaton refuted(const AssertionExpr &expr, const CheckClock &clock) {
    Place place(rangeOf(expr));
    Automaton result;
    for (const auto &one : property(expr, clock))
        result = unite(result, failure(one));
    require(std::ranges::all_of(result.states, [](const auto &state) {
                return state.first && state.last && state.next.empty();
            }),
            "expected a condition after until");
    return result;
}

// p until q: p holds at every sample up to the first q. With until_with also at that one.
Clauses until(const Clauses &body, const Automaton &notYet, bool with) {
    const auto waiting = repeat(notYet, {1, std::nullopt});
    Clauses result;
    for (const auto &one : body) {
        const auto fails = failure(one);
        const auto later = follow(waiting, {with, with}, fails);
        add(result, never(one, with ? unite(fails, later) : later));
    }
    return result;
}

Clauses clausesOf(const AssertionExpr &expr, const CheckClock &clock) {
    if (isSequence(expr)) {
        if (!isOpen(expr)) return {{.ways = sequence(expr, clock)}};
        return {{.open = openSequence(expr, clock),
                 .rule = Clause::Weak,
                 .negated = Clause::Never}};
    }
    if (auto use = instance(expr)) return property(use->body, clock);
    if (auto clocked = expr.as_if<ClockingAssertionExpr>()) {
        clock(clocked->clocking);
        return property(clocked->expr, clock);
    }
    // The clock never stops, so a sequence with an upper bound is as strong as it is weak.
    if (auto strength = expr.as_if<StrongWeakAssertionExpr>()) {
        auto result = property(strength->expr, clock);
        if (strength->strength == StrongWeakAssertionExpr::Strong)
            for (auto &one : result)
                one.rule = one.open ? Clause::Strong : one.rule;
        return result;
    }
    if (auto choice = expr.as_if<ConditionalAssertionExpr>()) {
        const auto test = condition(choice->condition);
        auto result = after({test}, 0, property(choice->ifExpr, clock));
        if (!choice->elseExpr) return result;
        return both(result, after({unless(test)}, 0, property(*choice->elseExpr, clock)));
    }
    if (auto choice = expr.as_if<CaseAssertionExpr>()) {
        Clauses result;
        Match open{{}, 0};
        for (const auto &group : choice->items) {
            Matches tests;
            for (auto item : group.expressions) {
                tests.push_back(together(open, condition(choice->expr, item)));
                open = together(open, unless(condition(choice->expr, item)));
            }
            result = both(result, after(tests, 0, property(*group.body, clock)));
        }
        if (!choice->defaultCase) return result;
        return both(result, after({open}, 0, property(*choice->defaultCase, clock)));
    }
    if (auto one = expr.as_if<UnaryAssertionExpr>()) {
        using enum UnaryAssertionOperator;
        const auto body = property(one->expr, clock);
        if (one->op == Not) return opposite(body);
        if (one->op == NextTime || one->op == SNextTime)
            return later(body, one->range ? static_cast<int>(one->range->min) : 1);
        const bool all = one->op == Always || one->op == SAlways;
        if (all && (!one->range || !one->range->max)) {
            const int first = one->range ? static_cast<int>(one->range->min) : 0;
            require(first < maxSamples, "expected a range that starts before 256");
            return after(repeat(sample(), {first + 1, std::nullopt}), 0, body);
        }
        require(all || (one->range && one->range->max), endless);
        require(one->range && one->range->max && *one->range->max <= maxSamples,
                "expected a range with an upper bound up to 256");
        std::optional<Clauses> result;
        for (auto i = one->range->min; i <= *one->range->max; ++i) {
            const auto next = later(body, static_cast<int>(i));
            result = !result ? next : all ? both(*result, next) : either(*result, next);
        }
        return result.value();
    }
    auto pair = expr.as_if<BinaryAssertionExpr>();
    require(pair, "unsupported property expression");
    using enum BinaryAssertionOperator;
    const int delay = pair->op == NonOverlappedImplication || pair->op == NonOverlappedFollowedBy;
    switch (pair->op) {
        case OverlappedImplication:
        case NonOverlappedImplication:
            return after(pair->left, clock, delay, property(pair->right, clock));
        case OverlappedFollowedBy:
        case NonOverlappedFollowedBy:
            // Some match must have the property after it.
            return opposite(
                after(pair->left, clock, delay, opposite(property(pair->right, clock))));
        case And:
            return both(property(pair->left, clock), property(pair->right, clock));
        case Or:
            return either(property(pair->left, clock), property(pair->right, clock));
        case Implies:
            return either(opposite(property(pair->left, clock)), property(pair->right, clock));
        case Iff: {
            const auto left = property(pair->left, clock), right = property(pair->right, clock);
            return both(either(opposite(left), right), either(opposite(right), left));
        }
        case Until:
        case UntilWith:
            return until(property(pair->left, clock), refuted(pair->right, clock),
                         pair->op == UntilWith);
        case SUntil:
        case SUntilWith:
            throw std::invalid_argument(endless);
        default:
            throw std::invalid_argument("unsupported temporal operator");
    }
}
} // namespace

Automaton failure(const Clause &one) {
    require(!one.open || one.rule != Clause::Strong, endless);
    if (one.open) return one.rule == Clause::Never ? *one.open : failing(*one.open);
    if (one.ways.empty()) return one.before.end < 0 ? sample() : automaton({one.before});
    const auto fails = failing(automaton(one.ways));
    return one.before.end < 0 ? fails : both(automaton({one.before}), fails, false);
}

std::vector<Clause> property(const AssertionExpr &expr, const CheckClock &clock) {
    Place place(rangeOf(expr));
    auto result = clausesOf(expr, clock);
    for (auto &one : result)
        if (one.open && one.place == slang::SourceRange::NoLocation) one.place = rangeOf(expr);
    return result;
}

Matches cover(const AssertionExpr &expr, const CheckClock &clock) {
    Place place(rangeOf(expr));
    if (isSequence(expr)) return sequence(expr, clock);
    if (auto use = instance(expr)) return cover(use->body, clock);
    if (auto strength = expr.as_if<StrongWeakAssertionExpr>()) return cover(strength->expr, clock);
    using enum BinaryAssertionOperator;
    auto pair = expr.as_if<BinaryAssertionExpr>();
    require(pair && (pair->op == OverlappedFollowedBy || pair->op == NonOverlappedFollowedBy),
            "a cover needs a sequence");
    const int delay = pair->op == NonOverlappedFollowedBy;
    Clauses all;
    for (const auto &first : sequence(pair->left, clock, delay))
        for (const auto &next : cover(pair->right, clock))
            add(all, {together(first, shifted(next, first.end + delay)), {}});
    Matches result;
    for (auto &one : all)
        result.push_back(std::move(one.before));
    return result;
}

Automaton openCover(const AssertionExpr &expr, const CheckClock &clock) {
    Place place(rangeOf(expr));
    if (isSequence(expr)) return openSequence(expr, clock);
    if (auto use = instance(expr)) return openCover(use->body, clock);
    if (auto strength = expr.as_if<StrongWeakAssertionExpr>())
        return openCover(strength->expr, clock);
    using enum BinaryAssertionOperator;
    auto pair = expr.as_if<BinaryAssertionExpr>();
    require(pair && (pair->op == OverlappedFollowedBy || pair->op == NonOverlappedFollowedBy),
            "a cover needs a sequence");
    const int delay = pair->op == NonOverlappedFollowedBy;
    return follow(openSequence(pair->left, clock, delay), {delay, delay},
                  openCover(pair->right, clock));
}
} // namespace native::frontend
