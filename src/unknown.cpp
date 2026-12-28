// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "unknown.hpp"
#include "queries.hpp"
#include <algorithm>
#include <set>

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
        result = wire != model.definitions.end()
                     ? readsUnknown(wire->second)
                     : model.openGates.contains(*name) ||
                           (model.isHelper(*name) && !model.outsideReads.empty());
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
    } else if (auto early = std::get_if<Early>(&value)) {
        result = readsUnknown(early->before) || readsUnknown(early->after);
    } else if (auto calm = std::get_if<Calm>(&value)) {
        result = readsUnknown(calm->condition) ||
                 (calm->readsState && !model.outsideReads.empty());
    } else if (std::holds_alternative<Access>(value)) {
        // No write may store an unknown value, see below.
        eachOperand(model.expressions.at(id),
                    [&](ExprId index) { result = result || readsUnknown(index); });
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
        auto wire = model.definitions.find(*name);
        result = wire != model.definitions.end() ? value(wire->second, t) : stored(*name, t);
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
        const auto yes = value(m->yes, t), no = value(m->no, t);
        const auto unknown = std::get_if<Unknown>(&model.expressions.at(m->condition).value);
        // Often a wire has the same value before and after the edge.
        result = unknown && !model.outsideReads.at(unknown->read).late.empty()
                     ? yes && no && encoder.eval(m->yes, t) == encoder.eval(m->no, t)
                     : value(m->condition, t) &&
                           z3::ite(truth(encoder.eval(m->condition, t)), yes, no);
    } else if (auto since = std::get_if<Since>(&expr)) {
        result = t < since->first ? ctx.bool_val(true) : value(since->operand, t - since->back);
    } else if (auto early = std::get_if<Early>(&expr)) {
        result = value(t < early->first ? early->before : early->after, t);
    } else if (auto calm = std::get_if<Calm>(&expr)) {
        // A register can take an unknown value here.
        result = calm->readsState ? transition(t) : ctx.bool_val(true);
        if (readsUnknown(calm->condition))
            result = result && encoder.throughout(*calm, t, value(calm->condition, t));
    } else if (std::holds_alternative<Access>(expr)) {
        result = ctx.bool_val(true);
        eachOperand(model.expressions.at(id),
                    [&](ExprId index) { result = result && value(index, t); });
    }
    cache.emplace(std::pair{id, t}, result);
    return result;
}

z3::expr Known::holds(ExprId id, int t, bool expected) {
    auto actual = truth(encoder.eval(id, t));
    return value(id, t) && (expected ? actual : !actual);
}

// A register of the design may never take an unknown value. One that the checker added can, as
// long as the goal does not depend on it, because it also carries the conditions of attempts
// that show nothing. What a latch of a gate held at the start is unknown.
z3::expr Known::stored(const std::string &helper, int t) {
    if (t == 0) return ctx.bool_val(!model.openGates.contains(helper));
    if (auto it = kept.find({helper, t}); it != kept.end()) return it->second;
    const auto &update = *std::ranges::find(model.updates, helper, &Update::state);
    const auto result = value(update.guard, t - 1) &&
                        z3::ite(truth(encoder.eval(update.guard, t - 1)),
                                value(update.rhs, t - 1), stored(helper, t - 1));
    kept.emplace(std::pair{helper, t}, result);
    return result;
}

z3::expr Known::transition(int t) {
    auto result = ctx.bool_val(true);
    for (const auto &update : model.updates) {
        if (model.isHelper(update.state) || model.openGates.contains(update.state)) continue;
        auto written = value(update.rhs, t);
        if (update.index) written = written && value(update.index->selector, t);
        for (const auto &index : update.word)
            if (auto word = std::get_if<ExprId>(&index)) written = written && value(*word, t);
        result = result && (holds(update.guard, t, false) || (value(update.guard, t) && written));
    }
    return result;
}

z3::expr Known::cancels(const Property &p, int start, int end) {
    auto result = ctx.bool_val(true);
    if (!p.disable || !readsUnknown(*p.disable)) return result;
    for (int t = start; t <= end; ++t)
        result = result && encoder.throughout({*p.disable, p.disableReadsState, t == start}, t,
                                              value(*p.disable, t));
    return result;
}

z3::expr Known::isCanceled(const Property &p, int start, int end) {
    if (!p.disable) return ctx.bool_val(false);
    auto result = !encoder.active(p, start, end) && cancels(p, start, end);
    // The condition can read a register that takes an unknown value here.
    return p.disableReadsState ? result && transition(end) : result;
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
        result = result && (clause || isCanceled(p, trigger - p.triggerOffset(), t));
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

z3::expr Known::noGoal(const Property &property, int t) {
    auto result = ctx.bool_val(true);
    for (auto p : property.attempts()) {
        if (p->kind != Property::Cover) {
            result = result && assumption(*p, t);
            continue;
        }
        const int start = t - p->duration();
        if (t < p->firstCheck()) continue;
        auto missed = ctx.bool_val(false);
        for (const auto &part : p->rhs)
            missed = missed || holds(part.test, start + part.offset, false);
        result = result && (missed || isCanceled(*p, start, t));
    }
    return result;
}

z3::expr Known::noGoalAfterEdge(const Property &property, int t) {
    return transition(t) && encoder.afterEdge(noGoal(property, t), t);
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
    if (antecedent || p.kind == Property::Cover)
        return decided && cancels(p, t - p.duration(), t) &&
               matched(antecedent ? p.lhs : p.rhs, t - p.duration());
    auto result = ctx.bool_val(false);
    for (const auto &step : p.rhs) {
        int start = t - step.offset - p.triggerOffset();
        if (start < 0) break;
        auto failed = matched(p.lhs, start) && holds(step.test, t, false);
        if (p.disable) failed = failed && encoder.active(p, start, t) && cancels(p, start, t);
        result = result || failed;
    }
    return decided && result;
}

z3::expr Known::path(const Property &property, int t, bool antecedent) {
    auto result = goal(property, t, antecedent);
    for (int i = 0; i <= t; ++i) {
        result = result && assumptions(i);
        if (i < t) result = result && transition(i);
    }
    return result;
}

// Replay the inputs, first state and pulses of the path, and ask whether another
// value changes a later state, breaks an assumption or loses the event. An
// inconclusive query keeps the value.
std::vector<UnknownRead> neededReads(const Model &model, Start start, const Trace &trace,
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
        auto frame = trace[static_cast<std::size_t>(t)];
        // The first values of these are among the reads.
        if (t || start == Start::Initial)
            std::erase_if(frame,
                          [&](const auto &one) { return model.openGates.contains(one.first); });
        if (!t && start == Start::Initial)
            for (const auto &[name, clock] : model.openGates)
                solver.add(encoder.value(name, 0) == encoder.eval(model.initial.at(name), 0));
        solver.add(encoder.matches(frame, t, true, t == 0));
        if (t) {
            encoder.transition(solver, t - 1);
            // Nobody sees the registers that tell what can be X.
            auto seen = frame;
            std::erase_if(seen,
                          [&](const auto &one) { return model.flagsOfX.contains(one.first); });
            same = same && encoder.matches(seen, t, false, true);
        }
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume && t >= p.firstDue())
                same = same && encoder.holds(p, t);
    }
    encoder.pulseOnly(solver, pulses, static_cast<int>(trace.size()) - 1);
    solver.add(!same);
    using Chosen = std::set<std::size_t>;
    std::vector<z3::expr> names;
    for (const auto &read : reads) {
        names.push_back(ctx.bool_const(("read!" + std::to_string(names.size())).c_str()));
        solver.add(z3::implies(names.back(), encoder.matches(read)));
    }
    // Those of the chosen values that are enough, or nothing if they may not be.
    auto enough = [&](const Chosen &chosen) -> std::optional<Chosen> {
        z3::expr_vector fixed(ctx);
        for (auto i : chosen)
            fixed.push_back(names[i]);
        auto answer = queries.check(fixed);
        if (!answer || *answer != z3::unsat) return std::nullopt;
        std::set<unsigned> core;
        for (const auto &name : solver.unsat_core())
            core.insert(name.id());
        Chosen result;
        for (auto i : chosen)
            if (core.contains(names[i].id())) result.insert(i);
        return result;
    };
    if (enough({})) return {};
    Chosen chosen;
    for (std::size_t i = 0; i < reads.size(); ++i)
        chosen.insert(i);
    if (auto some = enough(chosen)) chosen = std::move(*some);
    for (auto i : Chosen(chosen)) {
        if (!chosen.contains(i)) continue;
        auto rest = chosen;
        rest.erase(i);
        if (auto some = enough(rest)) chosen = std::move(*some);
    }
    std::vector<UnknownRead> result;
    for (auto i : chosen)
        result.push_back(std::move(reads[i]));
    return result;
}
} // namespace native
