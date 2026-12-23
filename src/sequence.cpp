// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "sequence.hpp"
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssertionExpr.h>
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

std::vector<SequenceTerm> sequence(const AssertionExpr &expr, int delay) {
    std::vector<SequenceTerm> result;
    int offset = delay;
    int size = 0;
    auto append = [&](const AssertionExpr &part) {
        Place place(part.syntax ? part.syntax->sourceRange() : slang::SourceRange::NoLocation);
        auto simple = part.as_if<SimpleAssertionExpr>();
        int count = 1;
        if (auto group = part.as_if<SequenceWithMatchExpr>()) {
            simple = group->expr.as_if<SimpleAssertionExpr>();
            require(group->matchItems.empty() && simple && !simple->repetition,
                    "expected a single expression inside a repeated group");
            count = consecutive(group->repetition);
        } else {
            require(simple, "unsupported property expression");
            count = consecutive(simple->repetition);
        }
        size += count;
        require(size <= 256 && offset + count <= 256, "sequence exceeds 256 samples or terms");
        result.push_back({offset, count, &simple->expr});
        offset += count - 1;
    };
    if (auto concat = expr.as_if<SequenceConcatExpr>()) {
        for (auto &element : concat->elements) {
            offset += fixed(element.delay);
            append(*element.sequence);
        }
    } else {
        append(expr);
    }
    require(!result.empty(), "expected a nonempty sequence");
    return result;
}

} // namespace native::frontend
