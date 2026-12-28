// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "encoding.hpp"
#include "queries.hpp"
#include <algorithm>
#include <stdexcept>

namespace native {
namespace {
constexpr BitType bit{1, false};

// A separate Boolean grammar keeps candidate text out of the design and preprocessor.
// Precedence follows SystemVerilog for this one-bit subset.
struct Operator {
    std::string_view token;
    int precedence;
    Binary::Op op;
};
constexpr Operator operators[] = {
    {"||", 1, Binary::Or},       {"&&", 2, Binary::And}, {"|", 3, Binary::Or},
    {"^", 4, Binary::NotEqual},  {"&", 5, Binary::And},  {"==", 6, Binary::Equal},
    {"!=", 6, Binary::NotEqual},
};

class Predicate {
    Model &model;
    std::string_view rest;
    unsigned nodes = 0;

    void skip() { rest.remove_prefix(std::min(rest.size(), rest.find_first_not_of(" \t\r\n"))); }

    bool take(std::string_view token) {
        skip();
        if (!rest.starts_with(token)) return false;
        rest.remove_prefix(token.size());
        return true;
    }

    ExprId atom() {
        if (++nodes > 256) throw std::invalid_argument("invariant too complex");
        if (take("(")) {
            auto id = expression(1);
            if (!take(")")) throw std::invalid_argument("missing ')' in invariant");
            return id;
        }
        if (take("!") || take("~")) return model.add(bit, Unary{Unary::Not, atom()});
        if (take("1'b1")) return model.add(bit, true);
        if (take("1'b0")) return model.add(bit, false);
        auto n = rest.find_first_not_of(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.[]-");
        std::string name(rest.substr(0, n));
        if (!model.states.contains(name))
            throw std::invalid_argument("invariant requires a state signal: " + name);
        rest.remove_prefix(name.size());
        return model.add(bit, name);
    }

    ExprId expression(int minimum) {
        auto left = atom();
        while (true) {
            skip();
            if (rest.starts_with("^~"))
                throw std::invalid_argument("unsupported invariant operator");
            auto op =
                std::ranges::find_if(operators, [&](auto &o) { return rest.starts_with(o.token); });
            if (op == std::end(operators) || op->precedence < minimum) return left;
            rest.remove_prefix(op->token.size());
            auto right = expression(op->precedence + 1);
            left = model.add(bit, Binary{op->op, left, right});
        }
    }

  public:
    Predicate(Model &model, std::string_view text) : model(model), rest(text) {}
    ExprId parse() {
        auto id = expression(1);
        skip();
        if (!rest.empty()) throw std::invalid_argument("unexpected text in invariant");
        return id;
    }
};

// Also validate the inferred predicate. Only emit known tokens and validated identifiers.
std::string render(const Model &model, ExprId id) {
    const auto &expr = model.expressions.at(id);
    if (expr.type.width != 1)
        throw std::invalid_argument("supply a scalar --invariant for this expression");
    if (auto v = std::get_if<bool>(&expr.value)) return *v ? "1'b1" : "1'b0";
    if (auto signal = std::get_if<std::string>(&expr.value)) {
        if (!model.states.contains(*signal))
            throw std::invalid_argument(
                "input in inferred predicate, supply a state-only --invariant");
        return *signal;
    }
    if (auto u = std::get_if<Unary>(&expr.value)) {
        if (u->op != Unary::Not && u->op != Unary::Convert && u->op != Unary::SignExtend)
            throw std::invalid_argument("supply --invariant for this expression");
        auto operand = render(model, u->operand);
        if (u->op == Unary::Not) operand.insert(0, "!");
        return operand;
    }
    auto binary = std::get_if<Binary>(&expr.value);
    if (!binary || (binary->op != Binary::And && binary->op != Binary::Or &&
                    binary->op != Binary::Equal && binary->op != Binary::NotEqual))
        throw std::invalid_argument("supply --invariant for this expression");
    const auto &b = *binary;
    const char *op = b.op == Binary::And     ? " && "
                     : b.op == Binary::Or    ? " || "
                     : b.op == Binary::Equal ? " == "
                                             : " != ";
    auto text = render(model, b.left);
    text.insert(0, "(");
    return text + op + render(model, b.right) + ")";
}
} // namespace

Candidate candidate(Model &model, std::string_view label,
                    const std::optional<std::string> &invariant) {
    auto target = std::ranges::find(model.properties, label, &Property::id);
    if (target == model.properties.end() || target->kind == Property::Assume)
        throw std::invalid_argument("expected an assert or cover label");
    if (!model.looksAtEverySample())
        throw std::invalid_argument(
            "induction requires a single clock with one edge and without a gate");
    if (auto p = model.delayedAssumption()) p->reject("induction requires same-cycle assumptions");
    if (auto p = model.disabled()) p->reject("induction does not support disable iff");
    if (!model.resets.empty())
        throw std::invalid_argument("induction does not support asynchronous reset");
    if (target->readsBefore)
        target->reject("induction requires a previous sample for sampled functions");
    if (!model.outsideReads.empty())
        throw std::invalid_argument(
            "induction requires addresses inside each memory and no X literal, and a single "
            "process for each bit, and no net that can be Z, and no C function, and a value on "
            "every path of each combinational block");
    if (!target->others.empty() || target->open || target->duration() > 1 ||
        target->lhs.size() > 1 || target->rhs.size() != 1 ||
        (target->duration() && target->lhs.empty()))
        target->reject("induction requires a simple assertion or cover");
    if (model.hasVectors()) throw std::invalid_argument("induction requires scalar signals");
    // An elaborated genvar or a width calculation may be wider than one bit
    // even when the state, inputs and candidate are all scalar.
    ExprId id;
    if (invariant) {
        id = Predicate(model, *invariant).parse();
    } else {
        if (target->duration())
            target->reject("next-cycle assertion requires --invariant");
        id = target->rhs.front().test;
        if (!target->lhs.empty()) {
            auto neg = model.add(bit, Unary{Unary::Not, target->lhs.front().test});
            id = model.add(bit, Binary{Binary::Or, neg, id});
        }
        if (target->kind == Property::Cover) id = model.add(bit, Unary{Unary::Not, id});
    }
    return {*target, id, render(model, id)};
}

Induction induct(const Model &model, const std::vector<const Property *> &targets,
                 ExprId predicate, const Budget &budget, bool showsAll) {
    z3::context ctx;
    Encoder encoder(model, ctx);
    auto holds = encoder.eval(predicate, 0);
    auto steps = [&](z3::solver &solver, int last) {
        if (!showsAll)
            return solver.add(encoder.neededSteps(z3::mk_and(solver.assertions()), 0, last));
        for (int t = 0; t < last; ++t)
            encoder.transition(solver, t);
    };
    auto check = [&](int end, auto constrain) {
        Obligation result;
        // For a single query, the default solver of Z3 5.3.3 applies a bit-vector
        // strategy that does not finish on some small formulas. Skip it.
        Queries queries(budget, z3::solver(ctx, z3::solver::simple()));
        constrain(queries.solver);
        result.formula = queries.text();
        auto answer = queries.check();
        if (!answer)
            result.stop = answer.error();
        else if (*answer == z3::sat) {
            result.trace = encoder.trace(queries.solver.get_model(), end);
            result.driven = encoder.driven(queries.solver.get_model(), end);
        }
        return result;
    };

    Induction result;
    result.initiation = check(0, [&](auto &solver) {
        encoder.initialize(solver);
        solver.add(!holds);
    });
    result.closure = check(1, [&](auto &solver) {
        solver.add(holds);
        encoder.startAnywhere(solver);
        encoder.assume(solver, 0);
        solver.add(!encoder.eval(predicate, 1));
        steps(solver, 1);
    });
    for (const auto *target : targets) {
        const int end = target->lastDue();
        result.exclusions.push_back(check(end, [&](auto &solver) {
            solver.add(holds);
            encoder.startAnywhere(solver);
            encoder.assume(solver, 0);
            solver.add(encoder.failsFrom(*target));
            steps(solver, end);
        }));
    }
    return result;
}

CheckedCandidate checkCandidate(const Model &model, const Candidate &candidate,
                                const Budget &budget) {
    CheckedCandidate result;
    result.checks = induct(model, {&candidate.target}, candidate.predicate, budget, true);
    if (!result.checks.allUnsat()) return result;
    const Property fact{Property::Assert, "", {}, {{0, candidate.predicate}}};
    result.paths = legalPaths(model, {&fact}, 0, budget);
    const int end = result.paths->firstIllegal;
    if (end < 0) return result;

    // The bounded search has to confirm the contradiction. Other goals do not matter.
    auto bounded = model;
    std::erase_if(bounded.properties, [&](const Property &p) {
        return p.kind != Property::Assume && p.id != candidate.target.id;
    });
    const auto base = search(bounded, end + 1, budget);
    if (base.firstIllegal == end) {
        result.paths.reset();
        result.firstIllegal = end;
    } else if (base.pathStop) {
        result.paths->firstIllegal = -1;
        result.paths->stop = base.pathStop;
    } else {
        throw std::logic_error("the bounded search does not confirm the contradiction");
    }
    return result;
}
} // namespace native
