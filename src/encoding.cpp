// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include <stdexcept>

namespace native {
z3::expr Encoder::value(const std::string &name, int t) const {
    if (t < 0) throw std::logic_error("signal read before sample zero");
    return ctx.bool_const((name + "@" + std::to_string(t)).c_str());
}

z3::expr Encoder::eval(ExprId id, int t) const {
    const auto &expr = model.expressions.at(id);
    if (expr.type.width != 1) throw std::logic_error("expected scalar IR");
    if (auto v = std::get_if<bool>(&expr.value)) return ctx.bool_val(*v);
    if (auto name = std::get_if<std::string>(&expr.value)) return value(*name, t);
    if (auto u = std::get_if<Unary>(&expr.value)) {
        switch (u->op) {
            case Unary::Not:
                return !eval(u->operand, t);
            case Unary::Convert:
                return eval(u->operand, t);
            case Unary::Past:
                return eval(u->operand, t - 1);
        }
    }
    const auto &b = std::get<Binary>(expr.value);
    auto left = eval(b.left, t);
    auto right = eval(b.right, t);
    switch (b.op) {
        case Binary::And:
            return left && right;
        case Binary::Or:
            return left || right;
        case Binary::Equal:
            return left == right;
        case Binary::NotEqual:
            return left != right;
    }
    throw std::logic_error("unknown binary operator");
}

void Encoder::initialize(z3::solver &solver) const {
    for (const auto &[name, init] : model.initial)
        solver.add(value(name, 0) == eval(init, 0));
}

void Encoder::transition(z3::solver &solver, int t) const {
    std::map<std::string, z3::expr> next;
    for (const auto &[name, type] : model.states)
        next.emplace(name, value(name, t));
    for (const auto &write : model.updates) {
        auto &dest = next.at(write.state);
        auto guard = eval(write.guard, t);
        dest = z3::ite(guard, eval(write.rhs, t), dest);
    }
    for (const auto &[name, expr] : next)
        solver.add(value(name, t + 1) == expr);
}

z3::expr Encoder::holds(const Property &p, int t) const {
    auto rhs = eval(p.rhs, t);
    if (!p.lhs) return rhs;
    return z3::implies(eval(*p.lhs, t - (p.delayed ? 1 : 0)), rhs);
}

void Encoder::assume(z3::solver &solver, int t) const {
    for (const auto &p : model.properties)
        if (p.kind == Property::Assume) solver.add(holds(p, t));
}

z3::expr Encoder::goal(const Property &p, int t) const {
    auto term = holds(p, t);
    return p.kind == Property::Assert ? !term : term;
}

Trace Encoder::trace(const z3::model &solution, int end) const {
    Trace frames;
    for (int t = 0; t <= end; ++t) {
        auto &frame = frames.emplace_back();
        for (auto group : {&model.inputs, &model.states})
            for (const auto &[name, type] : *group)
                frame.emplace_back(name, solution.eval(value(name, t), true).is_true());
    }
    return frames;
}
} // namespace native
