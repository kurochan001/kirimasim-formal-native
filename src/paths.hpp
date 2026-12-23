// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
// Whether some path satisfies the assumptions at every sample. If none does, a
// proof says nothing about the samples after the last legal one.
struct LegalPaths {
    // Asks for a legal sample that agrees with the facts and that no input
    // continues. Set if there is none, so every legal path goes on.
    std::string formula;
    // Otherwise a legal path whose last sample repeats this earlier one.
    Witness loop;
    int loopStart = -1;
    // Otherwise the first sample that no legal path reaches.
    int firstIllegal = -1;
    // Neither holds within this many samples if all of the above are unset.
    int checkedSamples = 0;
    std::optional<Stop> stop;

    bool endless() const { return !formula.empty() || loopStart >= 0; }
};

// The facts are proven checks of one sample. Some may hold only from sample 1 on,
// so a legal path must be known to reach that sample.
LegalPaths legalPaths(const Model &model, const std::vector<Property> &facts,
                      const Budget &budget);
} // namespace native
