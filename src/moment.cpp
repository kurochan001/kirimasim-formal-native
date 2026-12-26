// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include <algorithm>
#include <utility>

namespace native {
namespace {
z3::expr truth(const z3::expr &v) { return v.is_bool() ? v : v != 0; }
} // namespace

// The signals of a condition change one after another, so that it can be true for a moment
// although it is false before and after. The standard leaves the order open, and a disable iff
// sees such a moment. An attempt counts as canceled only if the condition is true once all
// signals have settled. A path on which no order can cancel it is still the better evidence.

const std::vector<ExprId> &Encoder::mixedTerms(ExprId condition) const {
    auto [entry, isNew] = mixed.try_emplace(condition);
    if (isNew) entry->second = model.mixedTerms(condition);
    return entry->second;
}

bool Encoder::canFlicker(const Property &property) const {
    return property.disable && property.isDelayed() && !mixedTerms(*property.disable).empty();
}

// The blocks that can start this one after it has started them, with the block itself. Nothing if
// it never starts itself again.
const std::set<std::size_t> &Encoder::circleOf(std::size_t block) const {
    if (auto it = circles.find(block); it != circles.end()) return it->second;
    // All blocks that can lead to this one, and which blocks each of them starts at once.
    std::map<std::size_t, std::set<std::size_t>> starts;
    std::set<std::size_t> found{block};
    for (std::vector<std::size_t> todo{block}; !todo.empty();) {
        const auto one = todo.back();
        todo.pop_back();
        for (auto before : model.blocksBefore(one)) {
            starts[before].insert(one);
            if (found.insert(before).second) todo.push_back(before);
        }
    }
    std::set<std::size_t> circle;
    for (std::vector<std::size_t> todo{block}; !todo.empty();) {
        const auto one = todo.back();
        todo.pop_back();
        for (auto next : starts[one])
            if (circle.insert(next).second) todo.push_back(next);
    }
    for (auto one : circle)
        circles.insert_or_assign(one, circle);
    return circles.try_emplace(block).first->second;
}

// Nothing starts the block at that moment. Each time it runs it can write other values on its way.
z3::expr Encoder::keepsBlock(std::size_t block, int t, bool atEdge) const {
    if (auto it = assumed.find(block); it != assumed.end()) return it->second;
    const std::tuple key{block, t, atEdge};
    if (auto it = keptBlocks.find(key); it != keptBlocks.end()) return it->second;
    auto compute = [&](std::size_t one) {
        auto result = ctx.bool_val(true);
        for (const auto &read : model.triggers.at(one))
            result = result && keepsSignal(read, t, atEdge);
        return result;
    };
    const auto &circle = circleOf(block);
    if (circle.empty()) return keptBlocks.emplace(key, compute(block)).first->second;
    // Blocks can start each other, but only something else can start the first of them. So begin
    // as if none ran. In each round at least one more block gets its result, if any changes.
    const auto outer = std::exchange(assumed, {});
    const auto outerPreliminary = std::exchange(preliminary, {});
    for (auto one : circle)
        assumed.emplace(one, ctx.bool_val(true));
    for (std::size_t round = 0; round < circle.size(); ++round) {
        std::map<std::size_t, z3::expr> next;
        for (auto one : circle)
            next.emplace(one, compute(one));
        for (const auto &one : std::exchange(preliminary, {}))
            kept.erase(one);
        assumed = std::move(next);
    }
    for (const auto &[one, result] : assumed)
        keptBlocks.emplace(std::tuple{one, t, atEdge}, result);
    assumed = outer;
    preliminary = outerPreliminary;
    return keptBlocks.at(key);
}

// The signal has one value while the inputs change before the sample, or at the edge after it.
z3::expr Encoder::keepsSignal(const std::string &name, int t, bool atEdge) const {
    if (auto block = model.blocks.find(name); block != model.blocks.end())
        return keepsBlock(block->second, t, atEdge);
    if (auto wire = model.definitions.find(name); wire != model.definitions.end())
        return keeps(wire->second, t, atEdge);
    if (!model.inputs.contains(name) && !registers.contains(name)) return ctx.bool_val(false);
    const auto now = value(name, t);
    if (!registers.contains(name)) {
        if (atEdge) return ctx.bool_val(true);
        const auto same = value(name, t - 1) == now;
        return pulsing.contains(name) ? same && !pulse(name, t) : same;
    }
    const auto &[assigned, settled] = edgeAt(atEdge ? t : t - 1);
    auto result = settled.at(name) == now;
    if (!atEdge) return result;
    if (assigned) result = result && assigned->at(name) == now;
    // The first of two assignments can give it another value.
    return model.writtenOnce(name, std::nullopt) ? result : ctx.bool_val(false);
}

// The expression has one value there, whatever the order of the changes is.
z3::expr Encoder::keeps(ExprId id, int t, bool atEdge) const {
    if (auto it = kept.find({id, t, atEdge}); it != kept.end()) return it->second;
    const auto &expr = model.expressions.at(id).value;
    auto result = ctx.bool_val(true);
    if (auto name = std::get_if<std::string>(&expr)) {
        result = keepsSignal(*name, t, atEdge);
    } else if (auto b = std::get_if<Binary>(&expr);
               b && (b->op == Binary::And || b->op == Binary::Or)) {
        auto decides = [&](ExprId side) {
            const auto value = truth(eval(side, t));
            return keeps(side, t, atEdge) && (b->op == Binary::Or ? value : !value);
        };
        result = (keeps(b->left, t, atEdge) && keeps(b->right, t, atEdge)) || decides(b->left) ||
                 decides(b->right);
    } else if (auto m = std::get_if<Mux>(&expr)) {
        const auto yes = keeps(m->yes, t, atEdge), no = keeps(m->no, t, atEdge);
        result = (keeps(m->condition, t, atEdge) &&
                  z3::ite(truth(eval(m->condition, t)), yes, no)) ||
                 (yes && no && eval(m->yes, t) == eval(m->no, t));
    } else if (std::holds_alternative<Access>(expr) || std::holds_alternative<Unknown>(expr)) {
        result = ctx.bool_val(false);
    } else {
        eachOperand(model.expressions.at(id), [&](ExprId operand) {
            result = result && keeps(operand, t, atEdge);
        });
    }
    kept.emplace(std::tuple{id, t, atEdge}, result);
    if (!assumed.empty()) preliminary.emplace_back(id, t, atEdge);
    return result;
}

z3::expr Encoder::steady(const Property &property, int start, int end) const {
    auto result = ctx.bool_val(true);
    // An open attempt can have started at any sample.
    for (int t = (property.open ? 0 : start) + 1; t <= end; ++t)
        for (auto term : mixedTerms(*property.disable))
            result = result && keeps(term, t, false) && keeps(term, t, true);
    return result;
}

// The attempt is canceled if a pulse makes the condition true. The pulses of different inputs
// follow each other, before or after the other inputs change. Only if a reset needs several
// levels at once, each moment has values for all inputs.
z3::expr Encoder::canceledByPulse(const z3::expr &condition, int t) const {
    auto result = ctx.bool_val(false);
    auto change = [&](z3::expr term, const std::vector<std::pair<z3::expr, z3::expr>> &values,
                      const std::string &moment) {
        z3::expr_vector from(ctx), to(ctx);
        for (const auto &[signal, other] : values) {
            from.push_back(signal);
            to.push_back(other);
        }
        if (!moment.empty()) atMoment(moment, t, from, to);
        return term.substitute(from, to);
    };
    if (hasFunctions) {
        for (int moment = 0; moment < moments; ++moment) {
            std::vector<std::pair<z3::expr, z3::expr>> values;
            auto any = ctx.bool_val(false);
            for (const auto &name : resetInputs()) {
                const auto now = value(name, t), changes = pulse(name, t, moment);
                values.emplace_back(now, now != changes);
                any = any || changes;
            }
            result = result ||
                     (any && change(condition, values, "moment" + std::to_string(moment)));
        }
        return result;
    }
    for (const auto &name : resetInputs()) {
        const auto now = value(name, t);
        if (z3::eq(change(condition, {{now, !now}}, {}), condition)) continue;
        const auto after = change(condition, {{now, !now}}, "after!" + name);
        std::vector<std::pair<z3::expr, z3::expr>> values{{now, !now}};
        for (const auto &[other, type] : model.inputs)
            if (t && other != name) values.emplace_back(value(other, t), value(other, t - 1));
        result = result ||
                 (pulse(name, t) && after && change(condition, values, "before!" + name));
    }
    return result;
}
} // namespace native
