// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include "encoding.hpp"
#include <functional>
#include <map>
#include <string>

namespace native {
// Conditions under which a path is the same for every value read outside a
// memory and for every X literal. They follow X propagation: a known 0 decides an
// AND and a known condition selects one side of a mux. All other operators need
// every operand.
class Known {
    const Model &model;
    const Encoder &encoder;
    z3::context &ctx;
    std::map<ExprId, bool> reads;
    std::map<std::pair<ExprId, int>, z3::expr> cache;
    std::map<std::pair<std::string, int>, z3::expr> kept;

    bool readsUnknown(ExprId id);
    z3::expr holds(ExprId id, int t, bool value);
    z3::expr stored(const std::string &helper, int t);
    // Whether an attempt over these samples is canceled does not depend on an unknown value.
    z3::expr cancels(const Property &property, int start, int end);
    // The attempt is canceled for a known reason.
    z3::expr isCanceled(const Property &property, int start, int end);
    // The same questions for attempts of one length.
    z3::expr assumption(const Property &property, int t);
    z3::expr attempt(const Property &property, int t, bool antecedent);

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
    // The same if it is not hit there.
    z3::expr noGoal(const Property &property, int t);
    // The same right after the edge at sample t.
    z3::expr noGoalAfterEdge(const Property &property, int t);
    // All of this for the path that ends with the goal.
    z3::expr path(const Property &property, int t, bool antecedent);
};

// The reads whose value a path needs. The event is what the path shows in
// addition to its states and the assumptions. A path of a step can start in any state.
enum class Start { Initial, Any };
std::vector<UnknownRead> neededReads(const Model &model, Start start, const Trace &trace,
                                     const std::vector<Pulse> &pulses,
                                     std::vector<UnknownRead> reads,
                                     const std::function<z3::expr(const Encoder &)> &event,
                                     const Budget &budget);
} // namespace native
