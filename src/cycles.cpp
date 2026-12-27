// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "cycles.hpp"
#include <algorithm>
#include <ranges>
#include <span>
#include <stdexcept>

namespace native {
namespace {
constexpr int unseen = -1, active = -2;
// The levels need this many places at most, about 250 MB.
constexpr std::size_t maxPlaces = 64'000'000;
// The encoder follows definitions in a row by recursion.
constexpr int maxLevels = 2048;

BitType plain(unsigned width) { return {width, false, static_cast<int>(width) - 1, 0}; }

// Call the function with the operands. The encoder can also use the indices of a read of a
// memory, which the model keeps beside the expression.
template <typename Visit> void eachPart(const Model &model, ExprId id, Visit visit) {
    eachOperand(model.expressions[id], visit);
    if (const auto read = model.reads.find(id); read != model.reads.end())
        for (const auto &index : read->second.indices)
            if (auto part = std::get_if<ExprId>(&index)) visit(*part);
}

// Call the function with what reads something and with what it reads.
template <typename Visit> void eachRead(const Model &model, ExprId id, Visit visit) {
    if (auto name = std::get_if<std::string>(&model.expressions[id].value))
        if (auto it = model.definitions.find(*name); it != model.definitions.end())
            visit(it->second);
    eachPart(model, id, visit);
}

// The readers of each expression, one after the other, and where those of each one start.
struct Readers {
    std::vector<std::size_t> starts;
    std::vector<ExprId> all;

    explicit Readers(const Model &model) : starts(model.expressions.size() + 1) {
        const auto count = model.expressions.size();
        for (ExprId id = 0; id < count; ++id)
            eachRead(model, id, [&](ExprId operand) { ++starts[operand + 1]; });
        for (ExprId id = 0; id < count; ++id)
            starts[id + 1] += starts[id];
        all.resize(starts.back());
        auto next = starts;
        for (ExprId id = 0; id < count; ++id)
            eachRead(model, id, [&](ExprId operand) { all[next[operand]++] = id; });
    }
    std::span<const ExprId> operator[](ExprId id) const {
        return std::span(all).subspan(starts[id], starts[id + 1] - starts[id]);
    }
};

// The operands with the same number of bits of which each bit of the result needs only one.
// Nothing if it needs all bits.
std::optional<std::vector<ExprId>> bitwise(const Model &model, ExprId id) {
    // The search follows the writes of a memory only if nothing takes its reads apart.
    if (model.reads.contains(id)) return std::nullopt;
    const auto &[type, value] = model.expressions[id];
    std::optional<std::vector<ExprId>> result;
    if (auto u = std::get_if<Unary>(&value); u && u->op == Unary::Invert)
        result = {u->operand};
    else if (auto b = std::get_if<Binary>(&value);
             b && (b->op == Binary::BitAnd || b->op == Binary::BitOr || b->op == Binary::BitXor))
        result = {b->left, b->right};
    else if (auto m = std::get_if<Mux>(&value))
        result = {m->yes, m->no};
    if (result)
        for (auto operand : *result)
            if (model.expressions[operand].type.width != type.width) return std::nullopt;
    return result;
}

// Call "one" with each bit and "whole" with each operand on which one bit of a value depends.
// "choice" gives the branch of a "? :" if it is known.
template <typename Choice, typename One, typename Whole>
void eachNeed(const Model &model, ConcatParts &parts, ExprId id, unsigned bit, Choice choice,
              One one, Whole whole) {
    const auto &[type, value] = model.expressions[id];
    auto widthOf = [&](ExprId operand) { return model.expressions[operand].type.width; };
    if (auto name = std::get_if<std::string>(&value)) {
        if (auto it = model.definitions.find(*name); it != model.definitions.end())
            one(it->second, bit);
        return;
    }
    if (const auto operands = bitwise(model, id)) {
        if (auto mux = std::get_if<Mux>(&value)) {
            if (const std::optional<bool> yes = choice(id))
                return one(*yes ? mux->yes : mux->no, bit);
            whole(mux->condition);
        }
        for (auto operand : *operands)
            one(operand, bit);
        return;
    }
    const auto unary = std::get_if<Unary>(&value);
    const auto select = std::get_if<Select>(&value);
    const auto concat = std::get_if<Concat>(&value);
    if (unary && unary->op == Unary::Convert) {
        if (bit < widthOf(unary->operand)) one(unary->operand, bit);
    } else if (unary && unary->op == Unary::SignExtend) {
        one(unary->operand, std::min(bit, widthOf(unary->operand) - 1));
    } else if (select && !select->index) {
        one(select->operand, select->offset + bit);
    } else if (concat) {
        const auto [part, place] = parts.find(model, id, bit % (type.width / concat->repeat));
        one(part, place);
    } else {
        eachPart(model, id, whole);
    }
}
} // namespace

std::pair<ExprId, unsigned> ConcatParts::find(const Model &model, ExprId id, unsigned bit) {
    const auto &parts = std::get<Concat>(model.expressions[id].value).parts;
    auto &begins = known[id];
    if (begins.empty()) {
        unsigned begin = 0;
        for (auto part : parts | std::views::reverse) {
            begins.push_back(begin);
            begin += model.expressions[part].type.width;
        }
    }
    const auto next = std::ranges::upper_bound(begins, bit);
    return {parts[begins.end() - next], bit - *std::prev(next)};
}

std::vector<bool> bitsReadBy(const Model &model, const std::vector<ExprId> &roots,
                             const std::vector<ExprId> &signals) {
    // Look only at expressions that read one of the signals.
    const Readers readers(model);
    std::vector<bool> leads(model.expressions.size());
    std::vector<ExprId> open;
    auto lead = [&](ExprId id) {
        if (!leads[id]) open.push_back(id);
        leads[id] = true;
    };
    std::ranges::for_each(signals, lead);
    while (!open.empty()) {
        const auto id = open.back();
        open.pop_back();
        std::ranges::for_each(readers[id], lead);
    }
    struct Seen {
        std::vector<bool> bits;
        bool isWhole = false;
    };
    std::unordered_map<ExprId, Seen> seen;
    std::vector<std::pair<ExprId, unsigned>> waiting;
    auto one = [&](ExprId id, unsigned bit) {
        if (!leads[id]) return;
        auto &bits = seen[id].bits;
        bits.resize(model.expressions[id].type.width);
        if (!bits[bit]) waiting.emplace_back(id, bit);
        bits[bit] = true;
    };
    auto whole = [&](ExprId id) {
        if (!leads[id] || std::exchange(seen[id].isWhole, true)) return;
        for (unsigned i = 0; i < model.expressions[id].type.width; ++i)
            one(id, i);
    };
    std::ranges::for_each(roots, whole);
    ConcatParts parts;
    while (!waiting.empty()) {
        const auto [id, bit] = waiting.back();
        waiting.pop_back();
        eachNeed(model, parts, id, bit, [](ExprId) { return std::nullopt; }, one, whole);
    }
    std::vector<bool> result;
    for (auto id : signals)
        result.push_back(seen.contains(id));
    return result;
}

Cycles::Cycles(Model &m) : model(m) {
    const auto count = model.expressions.size();
    const Readers readers(model);
    std::vector<std::size_t> waiting(count), read(count);
    for (ExprId id = 0; id < count; ++id)
        eachRead(model, id, [&](ExprId) { ++waiting[id]; });

    // Leave out everything whose operands are settled, and then what no cycle reads.
    open.assign(count, true);
    constant.assign(count, false);
    std::vector<ExprId> ready;
    for (ExprId id = 0; id < count; ++id)
        if (!waiting[id]) ready.push_back(id);
    while (!ready.empty()) {
        const auto id = ready.back();
        ready.pop_back();
        open[id] = false;
        const auto &value = model.expressions[id].value;
        auto name = std::get_if<std::string>(&value);
        bool known = !name || model.definitions.contains(*name);
        if (std::holds_alternative<Unknown>(value) || std::holds_alternative<Access>(value) ||
            std::holds_alternative<Early>(value) || std::holds_alternative<Since>(value))
            known = false;
        eachRead(model, id, [&](ExprId operand) { known = known && constant[operand]; });
        constant[id] = known;
        for (auto reader : readers[id])
            if (!--waiting[reader]) ready.push_back(reader);
    }
    for (ExprId id = 0; id < count; ++id) {
        for (auto reader : readers[id])
            read[id] += open[reader];
        if (open[id] && !read[id]) ready.push_back(id);
    }
    while (!ready.empty()) {
        const auto id = ready.back();
        ready.pop_back();
        open[id] = false;
        eachRead(model, id, [&](ExprId operand) {
            if (open[operand] && !--read[operand]) ready.push_back(operand);
        });
    }

    std::size_t total = 0;
    std::vector<std::pair<const std::string *, ExprId>> cyclic;
    for (const auto &[name, id] : model.definitions)
        if (open[id]) cyclic.emplace_back(&name, id);
    if (cyclic.empty()) return;
    for (ExprId id = 0; id < count; ++id) {
        if (!open[id]) continue;
        places.emplace(id, total);
        total += widthOf(id) + 1;
        if (total > maxPlaces)
            throw CombinationalCycle(*cyclic.front().first, {}, "too many bits on a cycle");
    }
    levels.assign(total, unseen);
    for (const auto &[name, id] : cyclic) {
        const auto width = widthOf(id);
        auto &groups = parts[*name];
        for (unsigned i = 0; i < width; ++i) {
            follow({id, i});
            if (i && levelOf({id, i}) == levelOf({id, i - 1})) ++groups.back().width;
            else groups.push_back({i, 1});
        }
    }
}

std::optional<bool> Cycles::choice(ExprId id) {
    const auto &mux = std::get<Mux>(model.expressions[id].value);
    if (!constant[mux.condition]) return std::nullopt;
    const auto [it, isNew] = chosen.try_emplace(id);
    if (isNew)
        if (const auto value = model.valueAtStart(mux.condition)) it->second = *value != 0;
    return it->second;
}

// Call the function with everything that the value of a bit depends on. One place after the last
// bit stands for the whole.
template <typename Visit> void Cycles::needs(const Bit &bit, Visit visit) {
    const auto [id, i] = bit;
    const auto width = widthOf(id);
    auto one = [&](ExprId operand, unsigned offset) {
        if (open[operand]) visit(Bit{operand, offset});
    };
    auto whole = [&](ExprId operand) { one(operand, widthOf(operand)); };
    if (i == width) {
        for (unsigned k = 0; k < width; ++k)
            visit(Bit{id, k});
        return;
    }
    eachNeed(model, concats, id, i, [&](ExprId mux) { return choice(mux); }, one, whole);
}

void Cycles::follow(const Bit &root) {
    // An entry comes back once everything behind it has a level.
    std::vector<Bit> stack{root};
    while (!stack.empty()) {
        const auto bit = stack.back();
        if (levelOf(bit) == unseen) {
            levelOf(bit) = active;
            needs(bit, [&](const Bit &operand) {
                const auto level = levelOf(operand);
                if (level == unseen) stack.push_back(operand);
                if (level != active) return;
                // The bits of the cycle are at the end of the stack. Name one of a signal.
                for (const auto &one : stack | std::views::reverse) {
                    if (levelOf(one) != active || one.offset == widthOf(one.id)) continue;
                    const auto &value = model.expressions[one.id].value;
                    if (auto name = std::get_if<std::string>(&value))
                        throw CombinationalCycle(*name, one.offset);
                }
                throw std::logic_error("a cycle without a signal");
            });
            continue;
        }
        stack.pop_back();
        if (levelOf(bit) != active) continue;
        int level = 0;
        needs(bit, [&](const Bit &operand) { level = std::max(level, levelOf(operand)); });
        const auto name = bit.offset < widthOf(bit.id)
                              ? std::get_if<std::string>(&model.expressions[bit.id].value)
                              : nullptr;
        levelOf(bit) = level + (name != nullptr);
        if (name && level >= maxLevels)
            throw CombinationalCycle(*name, bit.offset,
                                     "more than " + std::to_string(maxLevels) +
                                         " signals in a row on a path");
    }
}

ExprId Cycles::select(ExprId id, unsigned offset, unsigned width) {
    if (!offset && width == widthOf(id)) return id;
    return model.add(plain(width), Select{id, offset});
}

// Some bits of an expression, as an expression that reads only what these bits need. The
// expressions on a cycle keep their old operands until the end, so that this can read them.
ExprId Cycles::slice(ExprId id, unsigned offset, unsigned width) {
    if (id >= open.size() || !open[id]) return select(id, offset, width);
    const std::tuple key{id, offset, width};
    if (auto it = slices.find(key); it != slices.end()) return it->second;
    // Adding expressions moves them.
    const auto expr = model.expressions[id];
    const bool isWhole = !offset && width == expr.type.width;
    const auto type = isWhole ? expr.type : plain(width);
    const auto end = offset + width;
    const auto unary = std::get_if<Unary>(&expr.value);
    const auto selection = std::get_if<Select>(&expr.value);
    auto compute = [&]() -> ExprId {
        if (auto name = std::get_if<std::string>(&expr.value)) {
            Concat word;
            for (const auto &[part, named] : names.at(*name) | std::views::reverse) {
                const auto first = std::max(offset, part.offset);
                const auto last = std::min(end, part.offset + part.width);
                if (first < last)
                    word.parts.push_back(select(named, first - part.offset, last - first));
            }
            return word.parts.size() == 1 ? word.parts.front() : model.add(type, std::move(word));
        }
        if (bitwise(model, id)) {
            if (auto mux = std::get_if<Mux>(&expr.value)) {
                if (const auto yes = choice(id))
                    return slice(*yes ? mux->yes : mux->no, offset, width);
                settle(mux->condition);
                const auto yes = slice(mux->yes, offset, width);
                const auto no = slice(mux->no, offset, width);
                return model.add(type, Mux{mux->condition, yes, no});
            }
            if (unary)
                return model.add(type, Unary{unary->op, slice(unary->operand, offset, width)});
            const auto &binary = std::get<Binary>(expr.value);
            const auto left = slice(binary.left, offset, width);
            const auto right = slice(binary.right, offset, width);
            return model.add(type, Binary{binary.op, left, right});
        }
        if (unary && (unary->op == Unary::Convert || unary->op == Unary::SignExtend)) {
            const bool sign = unary->op == Unary::SignExtend;
            const auto size = widthOf(unary->operand);
            if (offset >= size && !sign)
                return width == 1 ? model.add(type, false) : model.add(type, Literal{"0"});
            const auto first = std::min(offset, size - 1);
            const auto inner = slice(unary->operand, first, std::min(end, size) - first);
            return widthOf(inner) == width && !isWhole ? inner
                                                       : model.add(type, Unary{unary->op, inner});
        }
        if (selection && !selection->index)
            return slice(selection->operand, selection->offset + offset, width);
        if (auto concat = std::get_if<Concat>(&expr.value)) {
            Concat word;
            // From the right, as the bits are counted.
            unsigned place = 0;
            for (unsigned copy = 0; copy < concat->repeat; ++copy)
                for (auto part : concat->parts | std::views::reverse) {
                    const auto size = widthOf(part);
                    const auto first = std::max(offset, place), last = std::min(end, place + size);
                    if (first < last)
                        word.parts.push_back(slice(part, first - place, last - first));
                    place += size;
                }
            if (word.parts.size() == 1) return word.parts.front();
            std::ranges::reverse(word.parts);
            return model.add(type, std::move(word));
        }
        // Every bit needs all of the operands.
        std::vector<ExprId> operands;
        eachPart(model, id, [&](ExprId operand) { operands.push_back(operand); });
        std::ranges::for_each(operands, [&](ExprId operand) { settle(operand); });
        return select(id, offset, width);
    };
    const auto result = compute();
    slices.emplace(key, result);
    return result;
}

// Make the expression itself read only what it needs. Its place stays the same, because other
// parts of the reader know it.
void Cycles::settle(ExprId id) {
    if (!open[id] || edits.contains(id)) return;
    const auto type = model.expressions[id].type;
    const auto value = slice(id, 0, type.width);
    if (value != id) edits.emplace(id, Expr{type, Unary{Unary::Convert, value}});
}

void Cycles::split(const std::function<std::string(const std::string &, const Part &)> &nameOf) {
    for (const auto &[signal, groups] : parts)
        for (const auto &part : groups)
            names[signal].emplace_back(part, model.add(plain(part.width), nameOf(signal, part)));
    std::vector<std::pair<std::string, ExprId>> definitions;
    for (const auto &[signal, groups] : names) {
        const auto root = model.definitions.at(signal);
        for (const auto &[part, named] : groups) {
            // Copy the name before new expressions move it.
            auto name = std::get<std::string>(model.expressions[named].value);
            definitions.emplace_back(std::move(name), slice(root, part.offset, part.width));
        }
    }
    // Whatever else reads one of the signals gets all of its groups.
    for (ExprId id = 0; id < open.size(); ++id) {
        const auto name = std::get_if<std::string>(&model.expressions[id].value);
        const auto it = name ? names.find(*name) : names.end();
        if (it == names.end() || it->second.size() == 1) continue;
        Concat word;
        for (const auto &[part, named] : it->second | std::views::reverse)
            word.parts.push_back(named);
        edits.insert_or_assign(id, Expr{model.expressions[id].type, std::move(word)});
    }
    for (auto &[id, expr] : edits)
        model.expressions[id] = std::move(expr);
    for (const auto &[signal, groups] : names)
        model.definitions.erase(signal);
    for (auto &[name, value] : definitions)
        model.definitions.emplace(name, value);
}
} // namespace native
