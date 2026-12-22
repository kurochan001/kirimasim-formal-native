// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "encoding.hpp"
#include <map>

namespace native {
// Conditions under which a path is the same for every value read outside a
// memory. They follow X propagation: a known 0 decides an AND and a known
// condition selects one side of a mux. All other operators need every operand.
class Known {
    const Model &model;
    const Encoder &encoder;
    z3::context &ctx;
    std::map<ExprId, bool> reads;
    std::map<std::pair<ExprId, int>, z3::expr> cache;

    bool readsUnknown(ExprId id);
    z3::expr holds(ExprId id, int t, bool value);

  public:
    Known(const Model &model, const Encoder &encoder, z3::context &ctx)
        : model(model), encoder(encoder), ctx(ctx) {}

    z3::expr value(ExprId id, int t);
    // The state after the edge at sample t is known if the state before it is.
    z3::expr transition(int t);
    // Every assumption that is due at sample t holds for a known reason.
    z3::expr assumptions(int t);
    // The goal is hit at sample t for a known reason.
    z3::expr goal(const Property &property, int t, bool antecedent);
};
} // namespace native
