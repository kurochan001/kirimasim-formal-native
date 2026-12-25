// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"

namespace native {
namespace {
// Adds a register to the model for each one that can be X. It is true as long as simulation could
// have an X there, or another value than the model because an X decided about an assignment. The
// rules follow the simulator where that is easy and otherwise take the X to spread.
class Spread {
    // Something that this does not follow.
    struct Unsupported {};
    Model &model;
    Uncertain &uncertain;
    // The results of the comparisons are 0 or 1 in simulation.
    const std::set<ExprId> results;
    std::map<ExprId, ExprId> known;
    std::set<std::string> followed;
    std::vector<std::string> open;
    const ExprId never = bit(false), always = bit(true);

    ExprId bit(bool value) { return model.add({1, false}, value); }

    ExprId either(ExprId a, ExprId b) {
        if (a == never || b == always) return b;
        if (b == never || a == always) return a;
        return model.add({1, false}, Binary{Binary::Or, a, b});
    }

    ExprId both(ExprId a, ExprId b) {
        if (a == never || b == never) return never;
        return model.add({1, false}, Binary{Binary::And, a, b});
    }

    ExprId flagOf(const std::string &name) {
        if (followed.insert(name).second) open.push_back(name);
        return model.add({1, false}, name + "!x");
    }

    ExprId compute(ExprId id) {
        if (results.contains(id) || !uncertain.reason(id)) return never;
        const auto expr = model.expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value)) {
            if (auto it = model.definitions.find(*name); it != model.definitions.end())
                return of(it->second);
            return flagOf(*name);
        }
        if (std::holds_alternative<Unknown>(expr.value)) return always;
        if (std::holds_alternative<Access>(expr.value) || std::holds_alternative<Calm>(expr.value))
            throw Unsupported{};
        if (auto m = std::get_if<Mux>(&expr.value)) {
            const auto yes = of(m->yes), no = of(m->no);
            return either(of(m->condition),
                          yes == no ? yes : model.add({1, false}, Mux{m->condition, yes, no}));
        }
        if (auto early = std::get_if<Early>(&expr.value))
            return model.add({1, false}, Early{of(early->before), of(early->after), early->first});
        if (auto since = std::get_if<Since>(&expr.value))
            return model.add({1, false}, Since{of(since->operand), since->back, since->first});
        if (auto u = std::get_if<Unary>(&expr.value); u && u->op == Unary::Past)
            return model.add({1, false}, Unary{Unary::Past, of(u->operand)});
        if (auto b = std::get_if<Binary>(&expr.value)) {
            const auto left = of(b->left), right = of(b->right);
            const bool bitwise = b->op == Binary::BitAnd || b->op == Binary::BitOr;
            if (b->op == Binary::And || b->op == Binary::Or || (bitwise && expr.type.width == 1)) {
                // A known 0 decides an AND, and a known 1 an OR.
                const bool isAnd = b->op == Binary::And || b->op == Binary::BitAnd;
                auto leavesOpen = [&](ExprId side) {
                    if (model.expressions.at(side).type.width > 1)
                        side = model.add({1, false}, Unary{Unary::ReduceOr, side});
                    return isAnd ? side : model.add({1, false}, Unary{Unary::Not, side});
                };
                return either(both(left, either(right, leavesOpen(b->right))),
                              both(right, either(left, leavesOpen(b->left))));
            }
            return either(left, right);
        }
        ExprId result = never;
        eachOperand(expr, [&](ExprId operand) { result = either(result, of(operand)); });
        return result;
    }

    // The same assignments for the flag of a register.
    void follow(const std::string &name, std::vector<Update> &updates) {
        const auto count = updates.size();
        for (std::size_t i = 0; i < count; ++i) {
            if (updates[i].state != name) continue;
            auto update = updates[i];
            const auto guard = of(update.guard);
            auto value = either(guard, of(update.rhs));
            if (update.index) value = either(value, of(update.index->selector));
            // The other bits keep theirs.
            if (update.index || model.expressions.at(update.rhs).type.width !=
                                    model.states.at(name).width)
                value = either(value, flagOf(name));
            update.state = name + "!x";
            update.guard = either(guard, update.guard);
            update.rhs = value;
            update.offset = 0;
            update.index.reset();
            updates.push_back(std::move(update));
        }
    }

    void addFlags() {
        while (!open.empty()) {
            const auto name = std::move(open.back());
            open.pop_back();
            if (!model.states.contains(name)) throw Unsupported{};
            model.flagsOfX.insert(name + "!x");
            model.states.emplace(name + "!x", BitType{1, false});
            model.initial.emplace(name + "!x", model.initial.contains(name) ? never : always);
            follow(name, model.updates);
            for (auto &reset : model.resets) {
                if (!std::ranges::contains(reset.updates, name, &Update::state)) continue;
                for (const auto &source : reset.sources)
                    if (model.states.contains(source.signal) &&
                        !model.stable.contains(source.signal))
                        throw Unsupported{};
                follow(name, reset.updates);
            }
        }
    }

  public:
    Spread(Model &model, Uncertain &uncertain, const std::vector<Comparison> &comparisons)
        : model(model), uncertain(uncertain), results([&] {
              std::set<ExprId> result;
              for (const auto &one : comparisons)
                  result.insert(one.result);
              return result;
          }()) {}

    ExprId of(ExprId id) {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto result = compute(id);
        known.emplace(id, result);
        return result;
    }

    bool apply(const std::vector<Comparison> &comparisons) {
        try {
            std::vector<ExprId> flags;
            for (const auto &one : comparisons)
                flags.push_back(either(of(one.left), of(one.right)));
            addFlags();
            for (std::size_t i = 0; i < flags.size(); ++i) {
                // Everything that reads the result now reads this instead.
                const auto exact = model.expressions.at(comparisons[i].result);
                const auto same = model.add(exact.type, exact.value);
                const auto any = model.add(exact.type, Unknown{model.outsideReads.size()});
                model.outsideReads.push_back({.memory = {},
                                              .literal = {},
                                              .processes = {},
                                              .value = any,
                                              .condition = flags[i],
                                              .firstSample = model.history(flags[i]),
                                              .comparison = comparisons[i].place});
                model.expressions.at(comparisons[i].result).value = Mux{flags[i], any, same};
            }
            return true;
        } catch (const Unsupported &) {
            return false;
        }
    }
};
} // namespace

bool followX(Model &model, Uncertain &uncertain, const std::vector<Comparison> &comparisons) {
    return Spread(model, uncertain, comparisons).apply(comparisons);
}
} // namespace native
