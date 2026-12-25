// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "memory.hpp"
#include "hierarchy.hpp"
#include "range.hpp"
#include <algorithm>
#include <cstdint>
#include <ranges>

namespace native::frontend {

std::string Words::name(const std::string &base, int index) {
    return base + "[" + std::to_string(index) + "]";
}

Words Words::indexed(const Model &model, const std::string &base,
                     const std::vector<Subscript> &subscripts) {
    Words words;
    words.access.memory = words.names.emplace_back(base);
    std::string first = base;
    for (const auto &[lower, upper, value] : subscripts) {
        first = name(first, lower);
        words.access.indices.push_back(value);
        std::vector<int> selected;
        if (auto index = std::get_if<int>(&value)) {
            require(lower <= *index && *index <= upper, "selection outside memory: " + base);
            selected = {*index};
        } else {
            const auto address = std::get<ExprId>(value);
            const auto type = model.expressions.at(address).type;
            const auto all = rangeOf(type);
            Choice choice{address, std::nullopt, 0, false};
            if (lower > all.low || upper < all.high) {
                require(!all.within(lower, upper).empty(),
                        "no address selects a word of memory: " + base);
                const auto values = rangeOf(model, address);
                choice.incomplete = lower > values.low || upper < values.high;
                choice.indices = selected = values.within(lower, upper);
            } else {
                const int count = static_cast<int>(all.high - all.low + 1);
                for (int pos = 0; pos < count; ++pos)
                    selected.push_back(type.isSigned && pos >= count / 2 ? pos - count : pos);
            }
            choice.count = static_cast<unsigned>(selected.size());
            words.choices.push_back(std::move(choice));
        }
        std::vector<std::string> names;
        for (const auto &prefix : words.names)
            for (int index : selected)
                names.push_back(name(prefix, index));
        words.names = std::move(names);
    }
    std::size_t stride = 1;
    for (auto &choice : words.choices | std::views::reverse) {
        choice.stride = stride;
        stride *= choice.count;
    }
    // An array can also be an input of the top module.
    const auto &signals = model.inputs.contains(first) ? model.inputs : model.states;
    require(signals.contains(first), "unknown memory word: " + first);
    words.type = signals.at(first);
    return words;
}

// The value for the indices from this dimension on. The words start at "first".
ExprId Words::pick(Model &model, std::size_t dimension, std::size_t first,
                   std::optional<ExprId> unknown) const {
    if (dimension == choices.size()) return model.add(type, names.at(first));
    const auto &choice = choices[dimension];
    auto at = [&](unsigned i) {
        return pick(model, dimension + 1, first + i * choice.stride, unknown);
    };
    if (!choice.indices) {
        std::vector<ExprId> words;
        for (unsigned i = 0; i < choice.count; ++i)
            words.push_back(at(i));
        return choose(model, choice.address, std::move(words));
    }
    auto i = choice.count;
    auto value = choice.incomplete ? *unknown : at(--i);
    while (i--) {
        const auto selected = selects(model, choice, i);
        value = model.add(type, Mux{selected, at(i), value});
    }
    return value;
}

ExprId Words::read(Model &model) const {
    if (std::ranges::none_of(choices, &Choice::incomplete)) {
        const auto value = pick(model, 0, 0, {});
        if (!choices.empty()) model.reads.emplace(value, MemoryRead{access, {}});
        return value;
    }
    const auto unknown = model.add(type, Unknown{model.outsideReads.size()});
    const auto value = pick(model, 0, 0, unknown);
    std::optional<ExprId> outside;
    int history = 0;
    for (const auto &choice : choices) {
        history = std::max(history, model.history(choice.address));
        if (!choice.incomplete) continue;
        auto missed = model.add({1, false}, true);
        for (auto i = choice.count; i--;) {
            const auto other = model.add({1, false}, Unary{Unary::Not, selects(model, choice, i)});
            missed = model.add({1, false}, Binary{Binary::And, missed, other});
        }
        outside = outside ? model.add({1, false}, Binary{Binary::Or, *outside, missed}) : missed;
    }
    model.outsideReads.push_back({access.memory, {}, {}, unknown, *outside, history});
    if (value != unknown) model.reads.emplace(value, MemoryRead{access, unknown});
    return value;
}

LargeAccess LargeAccess::indexed(Model &model, const std::string &base,
                                 const std::vector<Subscript> &subscripts) {
    LargeAccess result{{base, {}}, {}};
    for (const auto &[lower, upper, value] : subscripts) {
        result.access.indices.push_back(value);
        if (auto index = std::get_if<int>(&value)) {
            require(lower <= *index && *index <= upper, "selection outside memory: " + base);
            continue;
        }
        const auto address = std::get<ExprId>(value);
        const auto type = model.expressions.at(address).type;
        const auto all = rangeOf(type), values = rangeOf(model, address);
        require(all.low <= upper && lower <= all.high,
                "no address selects a word of memory: " + base);
        auto bound = [&](Binary::Op op, int limit) {
            const auto one = model.add(
                {1, false}, Binary{op, address, indexLiteral(model, type, limit)});
            result.inside = result.inside
                                ? model.add({1, false}, Binary{Binary::And, *result.inside, one})
                                : one;
        };
        if (values.low < lower) bound(Binary::GreaterEqual, lower);
        if (values.high > upper) bound(Binary::LessEqual, upper);
    }
    return result;
}

ExprId LargeAccess::read(Model &model) const {
    const auto type = model.large.at(access.memory).type;
    const auto word = model.add(type, access);
    if (!inside) return word;
    int history = 0;
    for (const auto &index : access.indices)
        if (auto id = std::get_if<ExprId>(&index)) history = std::max(history, model.history(*id));
    const auto unknown = model.add(type, Unknown{model.outsideReads.size()});
    const auto outside = model.add({1, false}, Unary{Unary::Not, *inside});
    model.outsideReads.push_back({access.memory, {}, {}, unknown, outside, history});
    return model.add(type, Mux{*inside, word, unknown});
}

ExprId choose(Model &model, ExprId address, std::vector<ExprId> words) {
    const auto type = model.expressions.at(words.front()).type;
    // Start at the least significant address bit.
    for (unsigned bit = 0; words.size() > 1; ++bit) {
        auto test = model.add({1, false}, Select{address, bit});
        for (std::size_t i = 0; i < words.size(); i += 2)
            words[i / 2] = model.add(type, Mux{test, words[i + 1], words[i]});
        words.resize(words.size() / 2);
    }
    return words.front();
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

ExprId Words::selects(Model &model, const Choice &choice, unsigned position) const {
    const auto index = choice.indices ? choice.indices->at(position) : static_cast<int>(position);
    return frontend::selects(model, choice.address, index);
}

ExprId Words::enable(Model &model, ExprId guard, unsigned position) const {
    for (const auto &choice : choices) {
        const auto index = static_cast<unsigned>(position / choice.stride) % choice.count;
        guard = model.add({1, false}, Binary{Binary::And, guard, selects(model, choice, index)});
    }
    return guard;
}

} // namespace native::frontend
