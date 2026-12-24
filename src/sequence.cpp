// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "sequence.hpp"
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/syntax/SyntaxNode.h>

namespace native::frontend {
using namespace slang::ast;

static int fixed(SequenceRange range) {
    require(range.max && *range.max == range.min && range.min <= 256,
            "expected a fixed delay or repetition count up to 256");
    return static_cast<int>(range.min);
}

static int consecutive(const std::optional<SequenceRepetition> &repeat) {
    if (!repeat) return 1;
    require(repeat->kind == SequenceRepetition::Consecutive, "expected a consecutive repetition");
    auto count = fixed(repeat->range);
    require(count > 0, "empty sequence is not supported");
    return count;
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

std::vector<SequenceTerm> sequence(const AssertionExpr &expr, int delay, const CheckClock &clock) {
    std::vector<SequenceTerm> result;
    int offset = delay;
    int size = 0;
    auto append = [&](auto &self, const AssertionExpr &part) -> void {
        Place place(part.syntax ? part.syntax->sourceRange() : slang::SourceRange::NoLocation);
        if (auto concat = part.as_if<SequenceConcatExpr>()) {
            for (auto &element : concat->elements) {
                offset += fixed(element.delay);
                self(self, *element.sequence);
            }
            return;
        }
        if (auto clocked = part.as_if<ClockingAssertionExpr>()) {
            clock(clocked->clocking);
            return self(self, clocked->expr);
        }
        auto repeat = [&](int count, const AssertionExpr &body) {
            for (int i = 0; i < count; ++i) {
                if (i) ++offset;
                self(self, body);
            }
        };
        if (auto group = part.as_if<SequenceWithMatchExpr>()) {
            require(group->matchItems.empty(), "a sequence cannot assign variables");
            return repeat(consecutive(group->repetition), group->expr);
        }
        auto simple = part.as_if<SimpleAssertionExpr>();
        require(simple, "unsupported property expression");
        const int count = consecutive(simple->repetition);
        if (auto use = instance(part)) return repeat(count, use->body);
        size += count;
        require(size <= 256 && offset + count <= 256, "sequence exceeds 256 samples or terms");
        result.push_back({offset, count, &simple->expr});
        offset += count - 1;
    };
    append(append, expr);
    require(!result.empty(), "expected a nonempty sequence");
    return result;
}

} // namespace native::frontend
