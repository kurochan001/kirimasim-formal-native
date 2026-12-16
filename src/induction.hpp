// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
struct Candidate {
    const Property &target;
    ExprId predicate;
    std::string expression;
};

// A satisfying assignment to an obligation can start in an unreachable state.
struct Obligation {
    Trace frames;
    std::optional<Stop> stop;
};

struct Induction {
    Obligation initiation, closure, exclusion;
};

Candidate candidate(Model &model, std::string_view label,
                    const std::optional<std::string> &invariant);
Induction induct(const Model &model, const Candidate &candidate, const Budget &budget);
int reportInduction(const Model &model, const Candidate &candidate, const Induction &result,
                    const Budget &budget, const std::filesystem::path &dir);
} // namespace native
