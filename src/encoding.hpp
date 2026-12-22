// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <array>
#include <unordered_map>
#include <z3++.h>

namespace native {
class Encoder {
    const Model &model;
    z3::context &ctx;

    struct Cache {
        int sample = -1;
        std::unordered_map<ExprId, z3::expr> terms;
    };
    mutable std::array<Cache, 2> cache;
    z3::expr value(const std::string &name, int t) const;
    z3::expr encode(ExprId id, int t) const;
    z3::expr bitOffset(const BitIndex &bit, unsigned size, int t) const;
    z3::expr matches(const Sequence &sequence, int last) const;
    z3::expr active(const Property &property, int start, int end) const;

  public:
    Encoder(const Model &model, z3::context &ctx) : model(model), ctx(ctx) {}

    void initialize(z3::solver &solver) const;
    void transition(z3::solver &solver, int t) const;
    void assume(z3::solver &solver, int t) const;
    void simplePath(z3::solver &solver, int history, int end) const;
    void repeatInputs(z3::solver &solver, int t) const;
    z3::expr eval(ExprId id, int t) const;
    z3::expr antecedent(const Property &property, int t) const;
    z3::expr holds(const Property &property, int t) const;
    z3::expr goal(const Property &property, int t) const;
    Trace trace(const z3::model &solution, int end) const;
};
} // namespace native
