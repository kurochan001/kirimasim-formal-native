// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "memory.hpp"
#include "hierarchy.hpp"
#include "range.hpp"
#include <cstdint>

namespace native::frontend {

std::string Words::name(const std::string &base, int index) {
    return base + "[" + std::to_string(index) + "]";
}

Words Words::indexed(const Model &model, const std::string &base, int lower, int upper,
                     ExprId address) {
    const auto type = model.expressions.at(address).type;
    const auto all = rangeOf(type);
    if (lower > all.low || upper < all.high) {
        require(!all.within(lower, upper).empty(), "no address selects a word of memory: " + base);
        const auto values = rangeOf(model, address);
        const bool incomplete = lower > values.low || upper < values.high;
        Words words{{},   address, values.within(lower, upper), incomplete,
                    base, model.states.at(name(base, lower))};
        for (int index : words.indices)
            words.names.push_back(name(base, index));
        return words;
    }
    const int count = static_cast<int>(all.high - all.low + 1);
    Words words{{}, address};
    for (int pos = 0; pos < count; ++pos) {
        int index = type.isSigned && pos >= count / 2 ? pos - count : pos;
        words.names.push_back(name(base, index));
    }
    return words;
}

ExprId Words::read(Model &model) const {
    if (incomplete || !indices.empty()) {
        auto i = static_cast<unsigned>(names.size());
        if (!incomplete) {
            auto value = model.add(type, names[--i]);
            while (i--)
                value = model.add(type, Mux{selects(model, i), model.add(type, names[i]), value});
            return value;
        }
        auto unknown = model.add(type, Unknown{model.outsideReads.size()});
        auto value = unknown;
        auto outside = model.add({1, false}, true);
        while (i--) {
            auto selected = selects(model, i);
            value = model.add(type, Mux{selected, model.add(type, names[i]), value});
            auto missed = model.add({1, false}, Unary{Unary::Not, selected});
            outside = model.add({1, false}, Binary{Binary::And, outside, missed});
        }
        model.outsideReads.push_back({memory, unknown, outside, model.history(*address)});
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

ExprId indexLiteral(Model &model, BitType type, std::int64_t index) {
    if (type.width == 1) return model.add(type, index != 0);
    if (type.width <= 32) {
        if (index < 0) index += std::int64_t{1} << type.width;
        return model.add(type, Literal{std::to_string(index)});
    }
    // Extend the 32-bit pattern. A negative index only reaches signed addresses.
    auto low = index < 0 ? index + (std::int64_t{1} << 32) : index;
    auto value = model.add({32, true}, Literal{std::to_string(low)});
    return model.add(type, Unary{Unary::SignExtend, value});
}

ExprId selects(Model &model, ExprId address, std::int64_t index) {
    auto value = indexLiteral(model, model.expressions.at(address).type, index);
    return model.add({1, false}, Binary{Binary::Equal, address, value});
}

ExprId Words::selects(Model &model, unsigned position) const {
    return frontend::selects(model, *address, indices.empty() ? position : indices.at(position));
}

ExprId Words::enable(Model &model, ExprId guard, unsigned position) const {
    if (!address) return guard;
    return model.add({1, false}, Binary{Binary::And, guard, selects(model, position)});
}

} // namespace native::frontend
