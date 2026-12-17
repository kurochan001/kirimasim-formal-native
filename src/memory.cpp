// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "memory.hpp"
#include "hierarchy.hpp"

namespace native::frontend {

std::string Words::name(const std::string &base, int index) {
    return base + "[" + std::to_string(index) + "]";
}

std::pair<int, int> indexRange(BitType type, int lower, int upper) {
    // No declaration has more than 4096 elements. Reject wide subscripts
    // before shifting. Out-of-range reads would need four-state semantics.
    require(type.width <= 12, "subscript too wide");
    int count = 1 << type.width;
    int start = type.isSigned ? -count / 2 : 0;
    int end = start + count - 1;
    require(lower <= start && upper >= end, "subscript may be out of range");
    return {start, end};
}

Words Words::indexed(const std::string &base, int lower, int upper, ExprId address, BitType type) {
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

ExprId Words::enable(Model &model, ExprId guard, unsigned position) const {
    if (!address) return guard;
    auto type = model.expressions.at(*address).type;
    auto bits = type.width == 1 ? model.add(type, position != 0)
                                : model.add(type, Literal{std::to_string(position)});
    auto selected = model.add({1, false}, Binary{Binary::Equal, *address, bits});
    return model.add({1, false}, Binary{Binary::And, guard, selected});
}

} // namespace native::frontend
