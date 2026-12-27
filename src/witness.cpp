// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "witness.hpp"
#include <algorithm>

namespace native {
void record(const Encoder &encoder, const z3::model &solution, Witness &witness, int end) {
    witness.trace = encoder.trace(solution, end);
    witness.driven = encoder.driven(solution, end);
    witness.pulses = encoder.pulses(solution, end);
    witness.unknownReads = encoder.unknownReads(solution, end);
}

void simplify(const Encoder &encoder, Queries &queries, Witness &witness, int end) {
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
        if (found) record(encoder, solver.get_model(), witness, end);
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
