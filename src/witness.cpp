// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "witness.hpp"
#include "unknown.hpp"
#include <algorithm>

namespace native {
Endings::Endings(const Model &model, const Property &goal) : ordersClocks(!model.balanced.empty()) {
    for (std::size_t i = 0; i < model.endings.size(); ++i) {
        const auto &ending = model.endings[i];
        const bool own = !ending.reached && ending.property == goal.id;
        const Property *when = ending.reached ? &*ending.reached : nullptr;
        if (!when) {
            // A proof leaves out the assertions that the user has not named.
            const auto found = std::ranges::find(model.properties, ending.property, &Property::id);
            if (found == model.properties.end()) continue;
            when = &*found;
        }
        // A failure that a sample has can show right after the edge before it.
        int afterEdge = never;
        if (ending.afterEdge) afterEdge = own ? 2 : ending.afterEdge->contains(goal.id);
        all.push_back({i, when, own || ending.after.contains(goal.id), afterEdge});
    }
}

std::optional<z3::expr> Endings::happens(const One &one, const Encoder &encoder, int t, int end) {
    if (t < one.when->firstDue()) return std::nullopt;
    std::optional<z3::expr> result;
    if (!one.late || t < end) result = encoder.goal(*one.when, t);
    if (t + one.afterEdge <= end) {
        const auto after = encoder.afterEdge(encoder.goal(*one.when, t), t);
        result = result ? *result || after : after;
    }
    return result;
}

z3::expr Endings::isFree(const Encoder &encoder, std::size_t i, int end) const {
    auto result = encoder.context().bool_val(true);
    for (int t = 0; t <= end; ++t)
        if (auto now = happens(all[i], encoder, t, end)) result = result && !*now;
    return result;
}

z3::expr Endings::isFree(const Encoder &encoder, int end) const {
    auto result = encoder.context().bool_val(true);
    for (std::size_t i = 0; i < all.size(); ++i)
        result = result && isFree(encoder, i, end);
    return result;
}

z3::expr Endings::isFree(Known &known, z3::context &ctx, int end) const {
    auto result = ctx.bool_val(true);
    for (const auto &one : all)
        for (int t = one.when->firstDue(); t <= end; ++t) {
            if (!one.late || t < end) result = result && known.noGoal(*one.when, t);
            if (t + one.afterEdge <= end)
                result = result && known.noGoalAfterEdge(*one.when, t);
        }
    return result;
}

std::optional<Witness::End> Endings::first(const Encoder &encoder, const z3::model &solution,
                                           int end) const {
    if (ordersClocks && solution.eval(encoder.isBalanced(true), true).is_true())
        return std::nullopt;
    for (int t = 0; t <= end; ++t)
        for (const auto &one : all)
            if (auto now = happens(one, encoder, t, end);
                now && solution.eval(*now, true).is_true())
                return Witness::End{one.position, t};
    return std::nullopt;
}

void record(const Encoder &encoder, const z3::model &solution, Witness &witness, int end,
            const Endings *endings) {
    witness.trace = encoder.trace(solution, end);
    witness.driven = encoder.driven(solution, end);
    witness.pulses = encoder.pulses(solution, end);
    witness.unknownReads = encoder.unknownReads(solution, end);
    if (endings) witness.end = endings->first(encoder, solution, end);
}

void simplify(const Encoder &encoder, Queries &queries, Witness &witness, int end,
              const Endings *endings) {
    auto &solver = queries.solver;
    auto attempt = [&](const std::vector<Pulse> &allowed) {
        solver.push();
        for (const auto &name : encoder.resetInputs())
            for (int t = 0; t <= end; ++t)
                for (int moment = 0; moment < encoder.pulseMoments(); ++moment)
                    if (!std::ranges::contains(allowed, Pulse{name, t, moment}))
                        solver.add(!encoder.pulse(name, t, moment));
        auto answer = queries.check();
        bool found = answer && *answer == z3::sat;
        if (found) record(encoder, solver.get_model(), witness, end, endings);
        solver.pop();
        return found;
    };
    if (witness.pulses.empty() || attempt({})) return;
    // Prefer few moments, so that the order is easy to follow.
    const auto last = std::ranges::max(witness.pulses, {}, &Pulse::moment).moment;
    for (int moments = 1; moments <= last; ++moments) {
        std::vector<Pulse> allowed;
        for (const auto &name : encoder.resetInputs())
            for (int t = 0; t <= end; ++t)
                for (int moment = 0; moment < moments; ++moment)
                    allowed.push_back({name, t, moment});
        if (attempt(allowed)) break;
    }
    for (const auto &pulse : std::vector(witness.pulses)) {
        auto rest = witness.pulses;
        std::erase(rest, pulse);
        if (rest.size() < witness.pulses.size()) attempt(rest);
    }
}
} // namespace native
