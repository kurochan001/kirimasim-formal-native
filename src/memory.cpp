// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "memory.hpp"
#include "hierarchy.hpp"
#include <cstdint>

namespace native::frontend {

std::string Words::name(const std::string &base, int index) {
    return base + "[" + std::to_string(index) + "]";
}

std::pair<int, int> indexRange(BitType type, int lower, int upper) {
    // No declaration has more than 4096 elements. Reject wide subscripts
    // before shifting. Out-of-range bit reads would need four-state semantics.
    require(type.width <= 12, "subscript too wide");
    int count = 1 << type.width;
    int start = type.isSigned ? -count / 2 : 0;
    int end = start + count - 1;
    require(lower <= start && upper >= end, "subscript may be out of range");
    return {start, end};
}

static bool represents(BitType type, int index) {
    if (!type.isSigned)
        return index >= 0 && (type.width >= 31 || index < (std::int64_t{1} << type.width));
    if (type.width >= 32) return true;
    auto half = std::int64_t{1} << (type.width - 1);
    return index >= -half && index < half;
}

Words Words::indexed(const std::string &base, int lower, int upper, ExprId address, BitType type) {
    bool complete = false;
    if (type.width <= 12) {
        int count = 1 << type.width;
        int first = type.isSigned ? -count / 2 : 0;
        complete = lower <= first && upper >= first + count - 1;
    }
    if (!complete) {
        Words words{{}, address, {}, base};
        for (int i = lower;; ++i) {
            if (represents(type, i)) {
                words.names.push_back(name(base, i));
                words.indices.push_back(i);
            }
            if (i == upper) break;
        }
        require(!words.names.empty(), "no address selects a word of memory: " + base);
        return words;
    }
    auto [start, end] = indexRange(type, lower, upper);
    int count = end - start + 1;
    Words words{{}, address};
    for (int pos = 0; pos < count; ++pos) {
        int index = type.isSigned && pos >= count / 2 ? pos - count : pos;
        words.names.push_back(name(base, index));
    }
    return words;
}

ExprId Words::read(Model &model) const {
    if (!indices.empty()) {
        auto type = model.states.at(names.front());
        auto unknown = model.add(type, Unknown{model.outsideReads.size()});
        auto value = unknown;
        auto outside = model.add({1, false}, true);
        for (auto i = static_cast<unsigned>(names.size()); i--;) {
            auto selected = selects(model, i);
            value = model.add(type, Mux{selected, model.add(type, names[i]), value});
            auto missed = model.add({1, false}, Unary{Unary::Not, selected});
            outside = model.add({1, false}, Binary{Binary::And, outside, missed});
        }
        model.outsideReads.push_back({memory, unknown, outside, model.usesPast(*address) ? 1 : 0});
        return value;
    }
    // A balanced mux tree, starting at the least significant address bit.
    std::vector<ExprId> level;
    for (const auto &word : names) {
        require(model.states.contains(word), "unknown memory word: " + word);
        level.push_back(model.add(model.states.at(word), word));
    }
    auto type = model.states.at(names.front());
    for (unsigned bit = 0; level.size() > 1; ++bit) {
        auto test = model.add({1, false}, Select{address.value(), bit});
        for (std::size_t i = 0; i < level.size(); i += 2)
            level[i / 2] = model.add(type, Mux{test, level[i + 1], level[i]});
        level.resize(level.size() / 2);
    }
    return level.front();
}

ExprId Words::selects(Model &model, unsigned position) const {
    auto type = model.expressions.at(*address).type;
    std::int64_t bits = indices.empty() ? position : indices.at(position);
    ExprId index;
    if (type.width == 1) {
        index = model.add(type, bits != 0);
    } else if (type.width <= 32) {
        if (bits < 0) bits += std::int64_t{1} << type.width;
        index = model.add(type, Literal{std::to_string(bits)});
    } else {
        // Extend the 32-bit pattern. A negative index only reaches signed addresses.
        auto low = bits < 0 ? bits + (std::int64_t{1} << 32) : bits;
        index = model.add({32, true}, Literal{std::to_string(low)});
        index = model.add(type, Unary{Unary::SignExtend, index});
    }
    return model.add({1, false}, Binary{Binary::Equal, *address, index});
}

ExprId Words::enable(Model &model, ExprId guard, unsigned position) const {
    if (!address) return guard;
    return model.add({1, false}, Binary{Binary::And, guard, selects(model, position)});
}

} // namespace native::frontend
