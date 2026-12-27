// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "range.hpp"
#include "hierarchy.hpp"
#include "memory.hpp"
#include <algorithm>
#include <cstdlib>
#include <map>
#include <numeric>
#include <optional>

namespace native::frontend {
namespace {
constexpr auto limit = std::int64_t{1} << 62;

bool bounded(const Range &r) { return r.low > -limit && r.high < limit; }

// The bounds of all bit patterns with as many bits as the value.
std::int64_t patterns(std::int64_t value) {
    std::int64_t count = 1;
    while (count <= value)
        count *= 2;
    return count - 1;
}

class Ranges {
    const Model &model;
    std::map<ExprId, Range> known;

    BitType typeOf(ExprId id) const { return model.expressions.at(id).type; }

    // The bits read as an unsigned or as a signed number.
    Range plain(ExprId id) {
        const auto r = of(id);
        return r.low >= 0 ? r : rangeOf(BitType{typeOf(id).width, false});
    }
    Range extended(ExprId id) {
        const auto r = of(id);
        const auto all = rangeOf(BitType{typeOf(id).width, true});
        return r.high <= all.high ? r : all;
    }

    // Whether a condition always holds or never does, if the ranges show it.
    std::optional<bool> truth(ExprId id) {
        const auto r = of(id);
        if (r.low > 0 || r.high < 0) return true;
        if (r.low == 0 && r.high == 0) return false;
        return std::nullopt;
    }
    std::optional<bool> decision(const Binary &b) {
        const bool both = b.op == Binary::And;
        if (both || b.op == Binary::Or) {
            const auto x = truth(b.left), y = truth(b.right);
            if (x == !both || y == !both) return !both;
            return x && y ? std::optional(both) : std::nullopt;
        }
        const auto x = of(b.left), y = of(b.right);
        if (!bounded(x) || !bounded(y)) return std::nullopt;
        // Whether "a" is always below "b", or never.
        auto below = [](const Range &a, const Range &b) -> std::optional<bool> {
            if (a.high < b.low) return true;
            if (a.low >= b.high) return false;
            return std::nullopt;
        };
        auto opposite = [](std::optional<bool> known) {
            return known ? std::optional(!*known) : known;
        };
        if (b.op == Binary::Less) return below(x, y);
        if (b.op == Binary::Greater) return below(y, x);
        if (b.op == Binary::LessEqual) return opposite(below(y, x));
        if (b.op == Binary::GreaterEqual) return opposite(below(x, y));
        return std::nullopt;
    }

    Range compute(ExprId id) {
        const auto &[type, value] = model.expressions.at(id);
        const auto all = rangeOf(type);
        // A result outside the type wraps around, and then any value is possible.
        auto fit = [&](Range r) {
            return bounded(r) && r.low >= all.low && r.high <= all.high ? r : all;
        };
        auto single = [](std::int64_t n) { return Range{n, n, 0}; };
        if (auto b = std::get_if<bool>(&value)) return single(*b ? (type.isSigned ? -1 : 1) : 0);
        if (auto n = std::get_if<Literal>(&value)) {
            if (n->decimal.size() > 18) return all;
            const auto pattern = std::stoll(n->decimal);
            const bool negative = type.width <= 62 && pattern > all.high;
            return single(negative ? pattern - (std::int64_t{1} << type.width) : pattern);
        }
        if (type.width == 1 && !type.isSigned) {
            std::optional<bool> known;
            if (auto b = std::get_if<Binary>(&value)) known = decision(*b);
            if (auto u = std::get_if<Unary>(&value); u && u->op == Unary::Not)
                if (const auto operand = truth(u->operand)) known = !*operand;
            if (known) return single(*known);
        }
        if (auto u = std::get_if<Unary>(&value)) {
            if (u->op == Unary::Past) return of(u->operand);
            if (u->op == Unary::Convert) return fit(plain(u->operand));
            if (u->op == Unary::SignExtend) return fit(extended(u->operand));
            if (u->op != Unary::Negate) return all;
            const auto r = of(u->operand);
            return bounded(r) ? fit({-r.high, -r.low, r.step}) : all;
        }
        if (auto b = std::get_if<Binary>(&value)) return fit(binary(*b, type, all));
        if (auto c = std::get_if<Concat>(&value)) {
            if (c->repeat != 1 || type.width > 62) return all;
            Range sum = single(0);
            unsigned offset = 0;
            for (auto i = c->parts.size(); i--;) {
                const auto part = plain(c->parts[i]);
                const auto scale = std::int64_t{1} << offset;
                sum = {sum.low + part.low * scale, sum.high + part.high * scale,
                       std::gcd(sum.step, part.step * scale)};
                offset += typeOf(c->parts[i]).width;
            }
            return fit(sum);
        }
        if (auto m = std::get_if<Mux>(&value)) {
            const auto a = of(m->yes), b = of(m->no);
            if (!bounded(a) || !bounded(b)) return all;
            return fit({std::min(a.low, b.low), std::max(a.high, b.high),
                        std::gcd(std::gcd(a.step, b.step), a.low - b.low)});
        }
        return all;
    }

    Range binary(const Binary &b, BitType type, Range all) {
        const auto x = of(b.left), y = of(b.right);
        if (typeOf(b.left).width != type.width || !bounded(x) || !bounded(y)) return all;
        const bool positive = x.low >= 0 && y.low >= 0;
        // Without a rule for the step only a single value has one.
        auto span = [](std::int64_t low, std::int64_t high) {
            return Range{low, high, low == high ? 0 : 1};
        };
        auto times = [&](Range factor) {
            constexpr auto most = std::int64_t{1} << 30;
            for (auto n : {x.low, x.high, factor.low, factor.high})
                if (std::abs(n) > most) return all;
            const auto corners = {x.low * factor.low, x.low * factor.high, x.high * factor.low,
                                  x.high * factor.high};
            return Range{std::min(corners), std::max(corners),
                         std::gcd(std::gcd(x.low * factor.step, factor.low * x.step),
                                  x.step * factor.step)};
        };
        switch (b.op) {
            case Binary::Add:
                return {x.low + y.low, x.high + y.high, std::gcd(x.step, y.step)};
            case Binary::Subtract:
                return {x.low - y.high, x.high - y.low, std::gcd(x.step, y.step)};
            case Binary::Multiply:
                return times(y);
            case Binary::ShiftLeft:
                if (y.step != 0 || y.low < 0 || y.low > 30) return all;
                return times({std::int64_t{1} << y.low, std::int64_t{1} << y.low, 0});
            case Binary::ShiftRight:
            case Binary::ShiftRightSigned:
                if (!positive) return all;
                return span(x.low >> std::min<std::int64_t>(y.high, 62),
                            x.high >> std::min<std::int64_t>(y.low, 62));
            case Binary::Divide:
                if (!positive || y.low != y.high) return all;
                return span(x.low / y.low, x.high / y.low);
            case Binary::Remainder:
                if (!positive || y.low != y.high) return all;
                return x.high < y.low ? x : Range{0, y.low - 1, 1};
            case Binary::BitAnd:
                if (x.low < 0 && y.low < 0) return all;
                return span(0, x.low < 0 ? y.high : y.low < 0 ? x.high : std::min(x.high, y.high));
            case Binary::BitOr:
            case Binary::BitXor:
                if (!positive) return all;
                return span(0, patterns(std::max(x.high, y.high)));
            default:
                return all;
        }
    }

  public:
    explicit Ranges(const Model &model) : model(model) {}

    Range of(ExprId id) {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto result = compute(id);
        known.emplace(id, result);
        return result;
    }
};
} // namespace

std::vector<int> Range::within(int first, int last) const {
    std::vector<int> result;
    auto value = low;
    if (value < first && step > 0) value += (first - value + step - 1) / step * step;
    for (; value >= first && value <= std::min<std::int64_t>(last, high); value += step) {
        result.push_back(static_cast<int>(value));
        if (step == 0) break;
    }
    return result;
}

Range rangeOf(BitType type) {
    if (type.width > 62) return {type.isSigned ? -limit : 0, limit, 1};
    const auto count = std::int64_t{1} << type.width;
    return type.isSigned ? Range{-count / 2, count / 2 - 1, 1} : Range{0, count - 1, 1};
}

Range rangeOf(const Model &model, ExprId id) { return Ranges(model).of(id); }

Moving::Moving(const Model &model, ExprId selector, int right, bool ascending, unsigned width,
               unsigned size)
    : index{selector, right, ascending}, width(width), places{0, 0, 0}, size(size) {
    auto place = [&](Range values) {
        return ascending ? Range{right - values.high, right - values.low, values.step}
                         : Range{values.low - right, values.high - right, values.step};
    };
    places = place(rangeOf(model.expressions.at(selector).type));
    require(width <= size && !touching().empty(), "selection outside declared range");
    places = place(rangeOf(model, selector));
}

std::vector<int> Moving::touching() const {
    return places.within(1 - static_cast<int>(width), static_cast<int>(size) - 1);
}

bool Moving::covers(int place) const {
    return place >= 0 && static_cast<unsigned>(place) + width <= size;
}

bool Moving::inside() const {
    return places.low >= 0 && places.high <= static_cast<int>(size - width);
}

std::vector<int> Moving::partial() const {
    auto result = touching();
    std::erase_if(result, [this](int place) { return covers(place); });
    return result;
}

std::vector<int> Moving::all(const Model &model) const {
    const auto type = model.expressions.at(index.selector).type;
    std::vector<int> result;
    if (type.width > 12) return result;
    const int count = 1 << type.width;
    for (int pattern = 0; pattern < count; ++pattern) {
        const int value = type.isSigned && pattern >= count / 2 ? pattern - count : pattern;
        const int place = index.ascending ? index.right - value : value - index.right;
        if (!covers(place)) return {};
        result.push_back(place);
    }
    return result;
}

int Moving::value(int place) const {
    return index.ascending ? index.right - place : index.right + place;
}

ExprId Moving::at(Model &model, int place) const {
    return selects(model, index.selector, value(place));
}

ExprId Moving::wholly(Model &model) const {
    const int last = static_cast<int>(size - width);
    if (places.within(0, last).empty()) return model.add({1, false}, false);
    const auto type = model.expressions.at(index.selector).type;
    std::optional<ExprId> result;
    auto bound = [&](Binary::Op op, int place) {
        const auto limit = indexLiteral(model, type, value(place));
        auto one = model.add({1, false}, Binary{op, index.selector, limit});
        result = result ? model.add({1, false}, Binary{Binary::And, *result, one}) : one;
    };
    if (places.low < 0) bound(index.ascending ? Binary::LessEqual : Binary::GreaterEqual, 0);
    if (places.high > last)
        bound(index.ascending ? Binary::GreaterEqual : Binary::LessEqual, last);
    return result ? *result : model.add({1, false}, true);
}

} // namespace native::frontend
