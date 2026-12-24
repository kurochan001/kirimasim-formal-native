// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "sequence.hpp"
#include <cstddef>
#include <optional>
#include <utility>
#include <vector>

namespace native::frontend {
// A sequence without an upper bound, as states that each take one sample. An attempt moves
// from a first state to a last one and can be in several states at once.
struct Automaton {
    struct State {
        // All of them hold at the sample of the state, from which their offsets count.
        std::vector<SequenceTerm> terms;
        std::vector<std::size_t> next;
        bool first = true, last = true;
    };
    std::vector<State> states;
    // A match without any sample, which no path of states can show.
    bool empty = false;

    // How many samples every attempt has behind it in each state.
    std::vector<int> distances() const;
    bool matches() const;
};

// A number of samples or repetitions, without a second number if there is no upper bound.
using Count = std::pair<int, std::optional<int>>;

// One sample at which all terms hold, or any one without terms.
Automaton sample(std::vector<SequenceTerm> terms = {});
Automaton automaton(const Matches &ways);
Automaton unite(Automaton one, const Automaton &other);
// The second one starts "delay" samples after the first one ends.
Automaton follow(const Automaton &one, Count delay, const Automaton &other);
Automaton repeat(const Automaton &body, Count count);
// Both match from the same start. The end is the later one, or the same one with "intersect".
Automaton both(const Automaton &one, const Automaton &other, bool intersect);
Automaton throughout(const std::vector<SequenceTerm> &terms, Automaton other);
Automaton within(const Automaton &one, const Automaton &other);
// Ends at the first match from each start.
Automaton firstOf(const Automaton &all);
// Ends at the first sample at which the sequence has not matched and can no longer do so.
Automaton failing(const Automaton &all);
} // namespace native::frontend
