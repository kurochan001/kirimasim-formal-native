// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "helper.hpp"
#include <algorithm>
#include <cctype>

namespace native {
namespace {
constexpr BitType bit{1, false};

class Builder {
    Model &model;
    // The model keeps growing, but the pulses stay those of the design.
    const std::set<std::string> pulsing;
    std::vector<Helper> helpers;
    std::map<ExprId, ExprId> known;
    // The registers for $past by operand, and those for the states of sequences by name.
    std::map<ExprId, ExprId> earlier;
    std::map<std::string, ExprId> states;
    std::set<std::string> visited;
    // The property that the next helpers belong to.
    const Property *owner = nullptr;
    std::vector<BitLevel> sources;
    // Ways to match a sequence often start alike. They share their conditions and registers.
    // The conditions of a property with a disable condition contain its own Calm.
    std::map<std::pair<ExprId, ExprId>, ExprId> pairs;
    std::map<ExprId, ExprId> chained;
    std::map<bool, ExprId> calms;

    template <typename T> ExprId add(T value) { return model.add(bit, std::move(value)); }
    bool isTrue(ExprId id) const {
        auto constant = std::get_if<bool>(&model.expressions.at(id).value);
        return constant && *constant;
    }
    ExprId both(ExprId a, ExprId b) {
        if (isTrue(a) || isTrue(b)) return isTrue(a) ? b : a;
        auto [it, isNew] = pairs.try_emplace({a, b});
        if (isNew) it->second = add(Binary{Binary::And, a, b});
        return it->second;
    }
    // A condition can have any width. It holds if the value is not 0.
    ExprId truth(ExprId id) {
        if (model.isConstant(id) && model.valueAtStart(id).value_or(0)) return add(true);
        return model.expressions.at(id).type.width == 1 ? id : add(Unary{Unary::ReduceOr, id});
    }
    ExprId negated(ExprId id) { return add(Unary{Unary::Not, id}); }

    std::string newName() const {
        std::string base;
        for (unsigned char c : owner->id)
            base += std::isalnum(c) || c == '_' ? static_cast<char>(c) : '_';
        for (int i = 1;; ++i) {
            auto name = base + "_past" + std::to_string(i);
            if (!model.inputs.contains(name) && !model.states.contains(name) &&
                !model.definitions.contains(name) && !model.storage.contains(name))
                return name;
        }
    }

    // A register with the value from the sample before. A pulse of the disable condition clears
    // those that stand for attempts, so that equal states have the same open attempts.
    ExprId remember(ExprId value, bool attempt) {
        auto type = model.expressions.at(value).type;
        type = {type.width, type.isSigned, static_cast<int>(type.width) - 1, 0};
        const auto name = newName();
        const auto zero = type.width == 1 ? add(false) : model.add(type, Literal{"0"});
        model.states.emplace(name, type);
        model.helpers.insert(name);
        model.initial.emplace(name, zero);
        model.updates.push_back({name, add(true), value, 0});
        const auto resets = attempt ? sources : std::vector<BitLevel>{};
        if (!resets.empty()) model.resets.push_back({resets, {{name, add(true), zero, 0}}});
        helpers.push_back({name, owner->id, value, resets});
        return model.add(type, name);
    }

    ExprId rewrite(ExprId id) {
        if (auto it = known.find(id); it != known.end()) return it->second;
        auto expr = model.expressions.at(id);
        auto result = id;
        if (auto name = std::get_if<std::string>(&expr.value)) {
            visit(*name);
        } else if (auto u = std::get_if<Unary>(&expr.value); u && u->op == Unary::Past) {
            auto it = earlier.find(u->operand);
            if (it == earlier.end())
                it = earlier.emplace(u->operand, remember(rewrite(u->operand), false)).first;
            result = it->second;
        } else if (auto since = std::get_if<Since>(&expr.value)) {
            // Before its first sample the condition is false because no attempt is that old.
            result = rewrite(since->operand);
            if (since->back) {
                const auto state = std::get<std::string>(model.expressions.at(result).value);
                auto it = states.find(state);
                if (it == states.end())
                    it = states.emplace(state, remember(result, true)).first;
                result = it->second;
            }
        } else if (auto pair = std::get_if<Binary>(&expr.value); pair && pair->op == Binary::And) {
            result = both(truth(rewrite(pair->left)), truth(rewrite(pair->right)));
        } else {
            bool changed = false;
            eachOperand(expr, [&](ExprId &operand) {
                const auto next = rewrite(operand);
                changed |= next != operand;
                operand = next;
            });
            if (changed) result = model.add(expr.type, expr.value);
        }
        known.emplace(id, result);
        return result;
    }

    // The states of a sequence without an upper bound are definitions that read each other.
    void visit(const std::string &name) {
        if (!name.starts_with('!') || !visited.insert(name).second) return;
        const auto value = rewrite(model.definitions.at(name));
        model.definitions.at(name) = value;
    }

    // The levels of pulsing inputs that make the disable condition true on their own.
    void findSources(ExprId id, bool negative) {
        const auto &expr = model.expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value))
            if (auto it = model.definitions.find(*name); it != model.definitions.end())
                return findSources(it->second, negative);
        if (auto u = std::get_if<Unary>(&expr.value);
            u && (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1)))
            return findSources(u->operand, !negative);
        if (auto b = std::get_if<Binary>(&expr.value)) {
            const bool logical = b->op == (negative ? Binary::And : Binary::Or);
            const bool bitwise = b->op == (negative ? Binary::BitAnd : Binary::BitOr);
            if (logical || (bitwise && expr.type.width == 1)) {
                const auto right = b->right;
                findSources(b->left, negative);
                return findSources(right, negative);
            }
        }
        const auto inputs = model.inputsOf(id);
        if (std::ranges::none_of(inputs, [&](auto &name) { return pulsing.contains(name); }))
            return;
        const auto levels = model.levels(id, !negative);
        if (!levels)
            owner->reject("a proof cannot follow the inputs of this disable iff between samples");
        for (const auto &level : *levels)
            if (pulsing.contains(level.signal)) sources.push_back(level);
    }

    void enter(const Property &p) {
        owner = &p;
        sources.clear();
        calms.clear();
        if (p.disable) findSources(*p.disable, false);
    }

    // The checks of an open attempt count from the sample at which its sequence matches.
    void close(Property &p) {
        if (p.open) {
            const int first = p.lhs.empty() ? 0 : p.lhs.front().offset;
            for (auto &test : p.lhs)
                test.offset -= first;
            p.open = false;
        }
        for (auto *sequence : {&p.lhs, &p.rhs})
            for (auto &test : *sequence)
                test.test = rewrite(test.test);
    }

    // True at each sample at which no attempt fails a check. An attempt goes from register to
    // register as long as its conditions hold.
    ExprId holdsNow(const Property &p, ExprId always) {
        auto result = always;
        const int trigger = p.triggerOffset();
        std::vector<ExprId> open{result};
        auto here = [&](int offset) {
            auto now = open.at(static_cast<std::size_t>(offset));
            if (p.disable) {
                auto [calm, isNew] = calms.try_emplace(offset == 0);
                if (isNew)
                    calm->second = add(Calm{*p.disable, p.disableReadsState, offset == 0});
                now = both(now, calm->second);
            }
            for (const auto &test : p.lhs)
                if (test.offset == offset) now = both(now, truth(test.test));
            return now;
        };
        for (const auto &check : p.rhs) {
            const int due = trigger + check.offset;
            while (std::ssize(open) <= due) {
                const auto last = here(static_cast<int>(open.size()) - 1);
                auto [next, isNew] = chained.try_emplace(last);
                if (isNew) next->second = remember(last, true);
                open.push_back(next->second);
            }
            result = both(result, negated(both(here(due), negated(check.test))));
        }
        return result;
    }

  public:
    explicit Builder(Model &model) : model(model), pulsing(model.pulsingInputs()) {}

    std::vector<Helper> build() {
        for (auto &p : model.properties) {
            const auto attempts = p.attempts();
            const bool assumed = p.kind == Property::Assume && p.isDelayed();
            if (!assumed && std::ranges::none_of(attempts, &Property::open)) continue;
            // The operands of $past keep their registers, but each property has its own states.
            const auto original = p;
            enter(original);
            close(p);
            for (auto &other : p.others)
                close(other);
            if (!assumed) continue;
            const auto always = add(true);
            auto all = always;
            for (auto attempt : p.attempts())
                all = both(all, holdsNow(*attempt, always));
            p = {Property::Assume, original.id, {}, {{0, all}}, std::nullopt, false,
                 original.position};
        }
        if (!helpers.empty()) model.sharesTerms = true;
        return std::move(helpers);
    }
};
} // namespace

std::vector<Helper> addHelpers(Model &model) { return Builder(model).build(); }
} // namespace native
