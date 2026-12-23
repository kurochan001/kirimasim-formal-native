// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
// The part of a model that can influence some properties. It is closed in two ways. It has
// everything that the next value of one of its registers reads. It also has every
// assumption that shares a signal with it, with all that this assumption depends on.
// The other assumptions therefore only limit signals outside. A legal path inside and
// a legal path outside always fit together, so a search inside is exact.
struct Cone {
    std::set<std::string> signals;
    // Indices in Model::properties, like the goals below.
    std::set<std::size_t> assumptions;
    // Positions in the list of facts that was given.
    std::set<std::size_t> facts;

    bool isWhole(const Model &model) const;
};

// What one property depends on. Facts are further properties to assume. Like assumptions,
// they come along if they share a signal.
Cone coneOf(const Model &model, const Property &property,
            const std::vector<const Property *> &facts = {});
// All assumptions with what they depend on. This decides whether a path is legal.
Cone legalityOf(const Model &model, const std::vector<const Property *> &facts = {});

// Goals that depend on much of the same logic and are searched together.
struct GoalGroup {
    Cone cone;
    std::vector<std::size_t> goals;
};

struct Partition {
    std::vector<GoalGroup> groups;
    Cone legality;
};

// Every goal is in exactly one group. Groups and goals keep the order of the goals.
Partition partition(const Model &model, const std::vector<std::size_t> &goals);
} // namespace native
