// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "unknown.hpp"
#include "queries.hpp"
#include <algorithm>

namespace native {
namespace {
z3::expr truth(const z3::expr &v) { return v.is_bool() ? v : v != 0; }
} // namespace

bool Known::readsUnknown(ExprId id) {
    if (auto it = reads.find(id); it != reads.end()) return it->second;
    const auto &value = model.expressions.at(id).value;
    bool result = std::holds_alternative<Unknown>(value);
    if (auto name = std::get_if<std::string>(&value)) {
        auto wire = model.definitions.find(*name);
        result = wire != model.definitions.end() && readsUnknown(wire->second);
    } else if (auto u = std::get_if<Unary>(&value)) {
        result = readsUnknown(u->operand);
    } else if (auto b = std::get_if<Binary>(&value)) {
        result = readsUnknown(b->left) || readsUnknown(b->right);
    } else if (auto s = std::get_if<Select>(&value)) {
        result = readsUnknown(s->operand) || (s->index && readsUnknown(s->index->selector));
    } else if (auto c = std::get_if<Concat>(&value)) {
        for (auto part : c->parts)
            result = result || readsUnknown(part);
    } else if (auto m = std::get_if<Mux>(&value)) {
        result = readsUnknown(m->condition) || readsUnknown(m->yes) || readsUnknown(m->no);
    } else if (auto since = std::get_if<Since>(&value)) {
        // The operand can depend on the same value one sample earlier.
        result = model.readsUnknown(since->operand);
    } else if (auto calm = std::get_if<Calm>(&value)) {
        result = calm->readsState && !model.outsideReads.empty();
    }
    reads.emplace(id, result);
    return result;
}

z3::expr Known::value(ExprId id, int t) {
    if (!readsUnknown(id)) return ctx.bool_val(true);
    if (auto it = cache.find({id, t}); it != cache.end()) return it->second;
    const auto &expr = model.expressions.at(id).value;
    auto result = ctx.bool_val(false);
    if (auto name = std::get_if<std::string>(&expr)) {
        result = value(model.definitions.at(*name), t);
    } else if (auto u = std::get_if<Unary>(&expr)) {
        result = value(u->operand, t - (u->op == Unary::Past));
    } else if (auto b = std::get_if<Binary>(&expr)) {
        result = value(b->left, t) && value(b->right, t);
        if (b->op == Binary::And || b->op == Binary::Or) {
            bool decisive = b->op == Binary::Or;
            result = result || holds(b->left, t, decisive) || holds(b->right, t, decisive);
        }
    } else if (auto s = std::get_if<Select>(&expr)) {
        result = value(s->operand, t);
        if (s->index) result = result && value(s->index->selector, t);
    } else if (auto c = std::get_if<Concat>(&expr)) {
        result = ctx.bool_val(true);
        for (auto part : c->parts)
            result = result && value(part, t);
    } else if (auto m = std::get_if<Mux>(&expr)) {
        result = value(m->condition, t) && z3::ite(truth(encoder.eval(m->condition, t)),
                                                   value(m->yes, t), value(m->no, t));
    } else if (auto since = std::get_if<Since>(&expr)) {
        result = t < since->first ? ctx.bool_val(true) : value(since->operand, t - since->back);
    } else if (std::holds_alternative<Calm>(expr)) {
        // The condition itself reads no unknown value, but a register can take one here.
        result = transition(t);
    }
    cache.emplace(std::pair{id, t}, result);
    return result;
}

z3::expr Known::holds(ExprId id, int t, bool expected) {
    auto actual = truth(encoder.eval(id, t));
    return value(id, t) && (expected ? actual : !actual);
}

z3::expr Known::transition(int t) {
    auto result = ctx.bool_val(true);
    for (const auto &update : model.updates) {
        auto written = value(update.rhs, t);
        if (update.index) written = written && value(update.index->selector, t);
        result = result && (holds(update.guard, t, false) || (value(update.guard, t) && written));
    }
    return result;
}

z3::expr Known::assumptions(int t) {
    auto result = ctx.bool_val(true);
    for (const auto &p : model.properties) {
        if (p.kind != Property::Assume) continue;
        for (auto attempt : p.attempts())
            result = result && assumption(*attempt, t);
    }
    return result;
}

z3::expr Known::assumption(const Property &p, int t) {
    auto result = ctx.bool_val(true);
    for (const auto &step : p.rhs) {
        int trigger = t - step.offset;
        if (trigger < p.triggerOffset()) break;
        auto clause = holds(step.test, t, true);
        for (const auto &part : p.lhs)
            clause = clause || holds(part.test, trigger - p.triggerOffset() + part.offset, false);
        if (p.disable) {
            auto canceled = !encoder.active(p, trigger - p.triggerOffset(), t);
            // The condition can read a register that takes an unknown value here.
            if (p.disableReadsState) canceled = canceled && transition(t);
            clause = clause || canceled;
        }
        result = result && clause;
    }
    return result;
}

z3::expr Known::goal(const Property &property, int t, bool antecedent) {
    auto result = ctx.bool_val(false);
    for (auto p : property.attempts())
        if (antecedent ? !p->lhs.empty() && t >= p->duration() : t >= p->firstCheck())
            result = result || attempt(*p, t, antecedent);
    return result;
}

z3::expr Known::attempt(const Property &p, int t, bool antecedent) {
    auto matched = [&](const Sequence &sequence, int start) {
        auto result = ctx.bool_val(true);
        for (const auto &part : sequence)
            result = result && holds(part.test, start + part.offset, true);
        return result;
    };
    // The caller asserts the goal itself, so the attempt is not canceled. Registers
    // in the condition have their values from after the last edge.
    auto decided = p.disableReadsState ? transition(t) : ctx.bool_val(true);
    if (antecedent) return decided && matched(p.lhs, t - p.duration());
    if (p.kind == Property::Cover) return decided && matched(p.rhs, t - p.duration());
    auto result = ctx.bool_val(false);
    for (const auto &step : p.rhs) {
        int start = t - step.offset - p.triggerOffset();
        if (start < 0) break;
        auto failed = matched(p.lhs, start) && holds(step.test, t, false);
        if (p.disable) failed = failed && encoder.active(p, start, t);
        result = result || failed;
    }
    return decided && result;
}

// Replay the inputs, first state and pulses of the path, and ask whether another
// value changes a later state, breaks an assumption or loses the event. An
// inconclusive query keeps the value.
std::vector<UnknownRead> neededReads(const Model &model, const Trace &trace,
                                     const std::vector<Pulse> &pulses,
                                     std::vector<UnknownRead> reads,
                                     const std::function<z3::expr(const Encoder &)> &event,
                                     const Budget &budget) {
    if (reads.empty()) return reads;
    z3::context ctx;
    Encoder encoder(model, ctx);
    Queries queries(ctx, budget);
    auto &solver = queries.solver;
    auto same = event(encoder);
    for (int t = 0; t < static_cast<int>(trace.size()); ++t) {
        const auto &frame = trace[static_cast<std::size_t>(t)];
        solver.add(encoder.matches(frame, t, true, t == 0));
        if (t) {
            encoder.transition(solver, t - 1);
            same = same && encoder.matches(frame, t, false, true);
        }
        for (const auto &name : encoder.resetInputs()) {
            bool pulsed = std::ranges::any_of(pulses, [&](const Pulse &pulse) {
                return pulse.input == name && pulse.sample == t;
            });
            solver.add(pulsed ? encoder.pulse(name, t) : !encoder.pulse(name, t));
        }
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume && t >= p.firstDue())
                same = same && encoder.holds(p, t);
    }
    solver.add(!same);
    auto holdsWith = [&](const std::vector<UnknownRead> &fixed) {
        solver.push();
        for (const auto &read : fixed)
            solver.add(encoder.matches(read));
        auto answer = queries.check();
        solver.pop();
        return answer && *answer == z3::unsat;
    };
    if (holdsWith({})) return {};
    for (std::size_t i = 0; i < reads.size();) {
        auto rest = reads;
        rest.erase(rest.begin() + static_cast<std::ptrdiff_t>(i));
        if (holdsWith(rest))
            reads = std::move(rest);
        else
            ++i;
    }
    return reads;
}
} // namespace native
