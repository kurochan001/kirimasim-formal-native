// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "bits.hpp"
#include "memory.hpp"
#include <algorithm>

namespace native::frontend {

unsigned Bits::runEnd(unsigned first) const {
    auto end = first + 1;
    while (end < bits.size() && bits[end] &&
           *bits[end] == Source{bits[first]->expr, bits[first]->bit + (end - first)})
        ++end;
    return end;
}

bool Bits::known(unsigned offset, unsigned width) const {
    const auto first = bits.begin() + offset;
    return std::all_of(first, first + width, [](const auto &bit) { return bit.has_value(); });
}

void Bits::assign(unsigned offset, unsigned width, ExprId value) {
    for (unsigned i = 0; i < width; ++i)
        bits.at(offset + i) = Source{value, i};
}

void Bits::assign(Model &model, unsigned offset, unsigned width, const BitIndex &index,
                  ExprId value) {
    for (auto i = offset; i < offset + width; ++i) {
        // Bits without a value may stay without one, since another bit may be selected.
        if (!bits.at(i)) continue;
        const auto position = static_cast<int>(i);
        auto selected = selects(model, index.selector,
                                index.ascending ? index.right - position : index.right + position);
        assign(i, 1, model.add({1, false}, Mux{selected, value, read(model, {1, false}, i)}));
    }
}

void Bits::merge(Model &model, BitType type, ExprId condition, const Bits &yes) {
    for (unsigned i = 0; i < bits.size();) {
        if (!bits[i] || !yes.bits[i] || bits[i] == yes.bits[i]) {
            if (!yes.bits[i]) bits[i].reset();
            ++i;
            continue;
        }
        const auto width = std::min(runEnd(i), yes.runEnd(i)) - i;
        auto part = width == bits.size() ? type : BitType{width, false, int(width) - 1, 0};
        assign(i, width, model.add(part, Mux{condition, yes.read(model, part, i),
                                             read(model, part, i)}));
        i += width;
    }
}

ExprId Bits::read(Model &model, BitType type, unsigned offset) const {
    std::vector<ExprId> parts;
    for (auto i = offset; i < offset + type.width;) {
        const auto width = std::min(runEnd(i), offset + type.width) - i;
        const auto [expr, bit] = bits.at(i).value();
        const bool whole = width == model.expressions.at(expr).type.width;
        parts.push_back(whole ? expr
                              : model.add(BitType{width, false, int(width) - 1, 0},
                                          Select{expr, bit}));
        i += width;
    }
    if (parts.size() == 1) {
        if (model.expressions.at(parts[0]).type.isSigned == type.isSigned) return parts[0];
        return model.add(type, Unary{Unary::Convert, parts[0]});
    }
    // The first part of a concatenation holds the most significant bits.
    std::ranges::reverse(parts);
    return model.add(type, Concat{std::move(parts)});
}

} // namespace native::frontend
