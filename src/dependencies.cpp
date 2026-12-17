// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <stdexcept>

namespace native {
namespace {
bool walk(const Model &model, std::optional<ExprId> root) {
    const auto &definitions = model.definitions;
    const auto &expressions = model.expressions;
    bool past = false;
    enum Mark { Unseen, Active, Done };
    std::vector<Mark> marks(expressions.size());
    auto visit = [&](auto &self, ExprId id) -> void {
        auto &mark = marks.at(id);
        if (mark == Done) return;
        if (mark == Active) throw std::invalid_argument("combinational cycle");
        mark = Active;
        const auto &value = expressions.at(id).value;
        if (auto name = std::get_if<std::string>(&value)) {
            if (auto it = definitions.find(*name); it != definitions.end()) self(self, it->second);
        } else if (auto u = std::get_if<Unary>(&value)) {
            if (u->op == Unary::Past) past = true;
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
    return past;
}
} // namespace

void Model::checkDependencies() const {
    if (!definitions.empty()) walk(*this, std::nullopt);
}

bool Model::usesPast(ExprId id) const { return walk(*this, id); }
} // namespace native
