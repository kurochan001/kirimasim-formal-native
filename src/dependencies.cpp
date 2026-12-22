// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <stdexcept>

namespace native {
namespace {
struct Uses {
    bool past = false, state = false;
    std::size_t reads = 0;
    std::set<std::string> inputs, wires;
    std::set<ExprId> previous;
    std::set<std::size_t> outside;
};

Uses walk(const Model &model, std::optional<ExprId> root) {
    const auto &definitions = model.definitions;
    const auto &expressions = model.expressions;
    Uses uses;
    enum Mark { Unseen, Active, Done };
    std::vector<Mark> marks(expressions.size());
    auto visit = [&](auto &self, ExprId id) -> void {
        auto &mark = marks.at(id);
        if (mark == Done) return;
        if (mark == Active) throw std::invalid_argument("combinational cycle");
        mark = Active;
        const auto &value = expressions.at(id).value;
        if (auto name = std::get_if<std::string>(&value)) {
            ++uses.reads;
            if (auto it = definitions.find(*name); it != definitions.end()) {
                uses.wires.insert(*name);
                self(self, it->second);
            } else if (model.inputs.contains(*name))
                uses.inputs.insert(*name);
            else
                uses.state = true;
        } else if (auto u = std::get_if<Unary>(&value)) {
            if (u->op == Unary::Past) {
                uses.past = true;
                uses.previous.insert(u->operand);
            }
            self(self, u->operand);
        } else if (auto b = std::get_if<Binary>(&value)) {
            self(self, b->left);
            self(self, b->right);
        } else if (auto s = std::get_if<Select>(&value)) {
            self(self, s->operand);
            if (s->index) self(self, s->index->selector);
        } else if (auto c = std::get_if<Concat>(&value)) {
            for (auto part : c->parts)
                self(self, part);
        } else if (auto m = std::get_if<Mux>(&value)) {
            self(self, m->condition);
            self(self, m->yes);
            self(self, m->no);
        } else if (auto unknown = std::get_if<Unknown>(&value)) {
            uses.outside.insert(unknown->read);
            ++uses.reads;
            uses.state = true;
        }
        mark = Done;
    };
    if (root)
        visit(visit, *root);
    else
        for (const auto &[name, id] : definitions)
            visit(visit, id);
    return uses;
}
} // namespace

void Model::checkDependencies() const {
    if (!definitions.empty()) walk(*this, std::nullopt);
}

bool Model::usesPast(ExprId id) const { return walk(*this, id).past; }
bool Model::readsState(ExprId id) const { return walk(*this, id).state; }

std::set<std::size_t> Model::outsideReadsOf(ExprId id, bool previous) const {
    auto uses = walk(*this, id);
    if (!previous) return uses.outside;
    std::set<std::size_t> result;
    for (auto operand : uses.previous)
        result.merge(walk(*this, operand).outside);
    return result;
}

bool Model::isConstant(ExprId id) const { return walk(*this, id).reads == 0; }

std::optional<std::uint64_t> Model::valueAtStart(ExprId root) const {
    using Value = std::optional<std::uint64_t>;
    std::map<ExprId, Value> known;
    auto visit = [&](auto &self, ExprId id) -> Value {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto &[type, value] = expressions.at(id);
        auto compute = [&]() -> Value {
            if (type.width > 64) return std::nullopt;
            const auto mask = ~std::uint64_t{0} >> (64 - type.width);
            if (auto bit = std::get_if<bool>(&value)) return *bit;
            if (auto word = std::get_if<Literal>(&value)) return std::stoull(word->decimal);
            if (auto name = std::get_if<std::string>(&value)) {
                if (auto it = definitions.find(*name); it != definitions.end())
                    return self(self, it->second);
                auto it = initial.find(*name);
                if (it == initial.end()) return std::nullopt;
                auto start = self(self, it->second);
                // An active reset replaces the initial value before sample 0.
                for (const auto &reset : resets)
                    for (const auto &update : reset.updates)
                        if (update.state == *name &&
                            (update.index || expressions.at(update.rhs).type.width != type.width ||
                             self(self, update.rhs) != start))
                            return std::nullopt;
                return start;
            }
            if (auto u = std::get_if<Unary>(&value)) {
                if (u->op == Unary::Past) return std::nullopt;
                auto arg = self(self, u->operand);
                if (!arg) return std::nullopt;
                auto width = expressions.at(u->operand).type.width;
                switch (u->op) {
                    case Unary::Not:
                        return *arg == 0;
                    case Unary::SignExtend:
                        if (width < 64 && (*arg >> (width - 1))) *arg |= ~std::uint64_t{0} << width;
                        return *arg & mask;
                    case Unary::Convert:
                        return *arg & mask;
                    case Unary::ReduceOr:
                        return *arg != 0;
                    default:
                        return std::nullopt;
                }
            }
            if (auto b = std::get_if<Binary>(&value)) {
                auto left = self(self, b->left), right = self(self, b->right);
                bool conjunction = b->op == Binary::And;
                if (conjunction || b->op == Binary::Or) {
                    // One operand can decide the result while the other is unknown.
                    for (auto side : {left, right})
                        if (side && (*side != 0) != conjunction) return !conjunction;
                    return left && right ? Value(conjunction) : std::nullopt;
                }
                if (!left || !right) return std::nullopt;
                if (b->op == Binary::Equal) return *left == *right;
                if (b->op == Binary::NotEqual) return *left != *right;
                return std::nullopt;
            }
            if (auto m = std::get_if<Mux>(&value)) {
                auto condition = self(self, m->condition);
                return condition ? self(self, *condition ? m->yes : m->no) : std::nullopt;
            }
            return std::nullopt;
        };
        auto result = compute();
        known.emplace(id, result);
        return result;
    };
    return visit(visit, root);
}

std::optional<std::pair<std::string, bool>> Model::inputLevel(ExprId id) const {
    const auto &expr = expressions.at(id);
    auto invert = [&](ExprId operand) {
        auto result = inputLevel(operand);
        if (result) result->second = !result->second;
        return result;
    };
    if (auto name = std::get_if<std::string>(&expr.value)) {
        if (auto it = definitions.find(*name); it != definitions.end())
            return inputLevel(it->second);
        if (auto it = inputs.find(*name); it != inputs.end() && it->second.width == 1)
            return std::pair{*name, true};
    } else if (auto u = std::get_if<Unary>(&expr.value)) {
        if (u->op == Unary::Convert) return inputLevel(u->operand);
        if (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1))
            return invert(u->operand);
    } else if (auto b = std::get_if<Binary>(&expr.value);
               b && (b->op == Binary::Equal || b->op == Binary::NotEqual)) {
        // Conversions extend with zeros, so the other operand must be 0 or 1.
        auto digit = [&](auto &self, ExprId operand) -> std::optional<bool> {
            const auto &value = expressions.at(operand).value;
            if (auto bit = std::get_if<bool>(&value)) return *bit;
            // Sign extension preserves 0 and 1 unless the source is a single bit.
            if (auto u = std::get_if<Unary>(&value);
                u && (u->op == Unary::Convert ||
                      (u->op == Unary::SignExtend && expressions.at(u->operand).type.width > 1)))
                return self(self, u->operand);
            if (auto word = std::get_if<Literal>(&value))
                if (word->decimal == "0" || word->decimal == "1") return word->decimal == "1";
            return std::nullopt;
        };
        auto constant = digit(digit, b->right);
        auto operand = constant ? b->left : b->right;
        if (!constant) constant = digit(digit, b->left);
        if (constant)
            return *constant == (b->op == Binary::Equal) ? inputLevel(operand) : invert(operand);
    }
    return std::nullopt;
}

std::set<std::string> Model::wiresOf(ExprId id) const { return walk(*this, id).wires; }

bool Model::hasSingleInputTerms(ExprId root) const {
    std::set<std::pair<ExprId, bool>> seen;
    auto visit = [&](auto &self, ExprId id, bool negated) -> bool {
        if (!seen.emplace(id, negated).second) return true;
        const auto &expr = expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value))
            if (auto it = definitions.find(*name); it != definitions.end())
                return self(self, it->second, negated);
        if (auto u = std::get_if<Unary>(&expr.value))
            if (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1))
                return self(self, u->operand, !negated);
        if (auto b = std::get_if<Binary>(&expr.value)) {
            // By De Morgan, a negated conjunction is a disjunction of negated terms.
            bool bitwise =
                expr.type.width == 1 && b->op == (negated ? Binary::BitAnd : Binary::BitOr);
            if (bitwise || b->op == (negated ? Binary::And : Binary::Or))
                return self(self, b->left, negated) && self(self, b->right, negated);
        }
        // Wires update one after another. With n = !rst, rst && n is briefly
        // true when rst rises, so each name may be read only once.
        auto uses = walk(*this, id);
        return uses.inputs.size() <= 1 &&
               (uses.wires.empty() || uses.reads <= uses.wires.size() + uses.inputs.size());
    };
    return visit(visit, root, false);
}
} // namespace native
