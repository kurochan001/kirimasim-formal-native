// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <stdexcept>

namespace native {
namespace {
struct Uses {
    bool past = false, state = false;
    std::size_t reads = 0;
    std::set<std::string> inputs, wires;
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
            if (u->op == Unary::Past) uses.past = true;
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
