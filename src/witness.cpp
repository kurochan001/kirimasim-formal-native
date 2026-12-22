// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "witness.hpp"
#include <algorithm>

namespace native {
void record(const Encoder &encoder, const z3::model &solution, Witness &witness, int end) {
    witness.trace = encoder.trace(solution, end);
    witness.pulses = encoder.pulses(solution, end);
    witness.unknownReads = encoder.unknownReads(solution, end);
}

void simplify(const Encoder &encoder, Queries &queries, Witness &witness, int end) {
    auto &solver = queries.solver;
    auto attempt = [&](const std::vector<Pulse> &allowed) {
        solver.push();
        for (const auto &name : encoder.resetInputs())
            for (int t = 0; t <= end; ++t)
                if (std::ranges::none_of(allowed, [&](const Pulse &pulse) {
                        return pulse.input == name && pulse.sample == t;
                    }))
                    solver.add(!encoder.pulse(name, t));
        auto answer = queries.check();
        bool found = answer && *answer == z3::sat;
        if (found) record(encoder, solver.get_model(), witness, end);
        solver.pop();
        return found;
    };
    if (witness.pulses.empty() || attempt({})) return;
    for (const auto &pulse : std::vector(witness.pulses)) {
        auto rest = witness.pulses;
        std::erase_if(rest, [&](const Pulse &other) {
            return other.input == pulse.input && other.sample == pulse.sample;
        });
        if (rest.size() < witness.pulses.size()) attempt(rest);
    }
}
} // namespace native
