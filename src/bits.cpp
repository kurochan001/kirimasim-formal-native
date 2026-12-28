// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "bits.hpp"
#include "memory.hpp"
#include <algorithm>

namespace native::frontend {

unsigned Bits::runEnd(unsigned first) const {
    auto end = first + 1;
    if (!bits[first]) {
        while (end < bits.size() && !bits[end])
            ++end;
        return end;
    }
    const auto [expr, bit, only] = *bits[first];
    while (end < bits.size() && bits[end] == Source{expr, bit + (end - first), only})
        ++end;
    return end;
}

bool Bits::known(unsigned offset, unsigned width) const {
    const auto first = bits.begin() + offset;
    return std::all_of(first, first + width, [](const auto &bit) { return bit && !bit->only; });
}

bool Bits::empty(unsigned offset, unsigned width) const {
    const auto first = bits.begin() + offset;
    return std::none_of(first, first + width, [](const auto &bit) { return bit.has_value(); });
}

void Bits::assign(unsigned offset, unsigned width, ExprId value) {
    for (unsigned i = 0; i < width; ++i)
        bits.at(offset + i) = Source{value, i};
}

void Bits::assign(Model &model, unsigned offset, unsigned width, ExprId condition, ExprId value,
                  bool holds) {
    const auto end = offset + width;
    for (auto i = offset; i < end;) {
        if (!bits.at(i)) {
            if (holds) bits[i] = Source{value, i - offset, condition};
            ++i;
            continue;
        }
        const auto only = bits[i]->only;
        auto last = i + 1;
        while (last < end && bits[last] && bits[last]->only == only)
            ++last;
        const auto count = last - i;
        const BitType type{count, false, static_cast<int>(count) - 1, 0};
        const auto one = count == model.expressions.at(value).type.width
                             ? value
                             : model.add(type, Select{value, i - offset});
        assign(i, count, model.add(type, Mux{condition, one, read(model, type, i)}));
        if (only) limit(i, count, model.add({1, false}, Binary{Binary::Or, *only, condition}));
        i = last;
    }
}

void Bits::limit(unsigned offset, unsigned width, ExprId condition) {
    for (unsigned i = 0; i < width; ++i)
        bits.at(offset + i)->only = condition;
}

void Bits::merge(Model &model, BitType type, ExprId condition, const Bits &yes, bool holds,
                 Idle idle) {
    const BitType bit{1, false};
    for (unsigned i = 0; i < bits.size();) {
        const bool missing = !bits[i] || !yes.bits[i];
        if (bits[i] ? !yes.bits[i] && idle.yes : yes.bits[i] && idle.no) {
            const auto &other = bits[i] ? *this : yes;
            const auto width = std::min(runEnd(i), yes.runEnd(i)) - i;
            const auto only = other.bits[i]->only;
            const BitType part{width, false, int(width) - 1, 0};
            const auto value = other.read(model, part, i);
            assign(i, width, model.add(part, Mux{condition, value, value}));
            if (only) limit(i, width, *only);
            i += width;
            continue;
        }
        if (bits[i] == yes.bits[i] || (missing && !holds)) {
            if (!yes.bits[i]) bits[i].reset();
            ++i;
            continue;
        }
        const auto width = std::min(runEnd(i), yes.runEnd(i)) - i;
        if (missing) {
            // Only one path has a value.
            auto here = condition;
            if (bits[i])
                here = model.add(bit, Unary{Unary::Not, condition});
            else
                std::copy_n(yes.bits.begin() + i, width, bits.begin() + i);
            if (const auto only = bits[i]->only)
                here = model.add(bit, Binary{Binary::And, here, *only});
            limit(i, width, here);
            i += width;
            continue;
        }
        // It does not matter where an idle path has no value.
        const bool holdsNo = !idle.no && bits[i]->only, holdsYes = !idle.yes && yes.bits[i]->only;
        const ExprId no = bits[i]->only.value_or(0), own = yes.bits[i]->only.value_or(0);
        auto part = width == bits.size() ? type : BitType{width, false, int(width) - 1, 0};
        assign(i, width, model.add(part, Mux{condition, yes.read(model, part, i),
                                             read(model, part, i)}));
        if (holdsNo || holdsYes) {
            const auto first = holdsYes ? own : model.add(bit, true);
            const auto second = holdsNo ? no : model.add(bit, true);
            limit(i, width, model.add(bit, Mux{condition, first, second}));
        }
        i += width;
    }
}

std::vector<Bits::Gap> Bits::gaps(unsigned offset, unsigned width) const {
    std::vector<Gap> result;
    for (auto i = offset; i < offset + width;) {
        const auto only = bits.at(i) ? bits[i]->only : std::nullopt;
        const bool missing = !bits[i];
        auto end = i + 1;
        while (end < offset + width && !bits[end] == missing &&
               (missing || bits[end]->only == only))
            ++end;
        if (missing || only) result.push_back({i, end - i, only});
        i = end;
    }
    return result;
}

ExprId Bits::read(Model &model, BitType type, unsigned offset) const {
    std::vector<ExprId> parts;
    for (auto i = offset; i < offset + type.width;) {
        const auto width = std::min(runEnd(i), offset + type.width) - i;
        const auto &[expr, bit, only] = bits.at(i).value();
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
