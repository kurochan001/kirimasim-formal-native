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
    // Reads outside a memory whose value the frames need. Only for k-induction.
    std::vector<UnknownRead> unknownReads;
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

struct KTarget {
    std::size_t index;
    Property step;
};
// Assertions that hold together or not at all. Each step assumes every one of
// them at K observations, so a single UNSAT step shows nothing by itself.
struct KPlan {
    std::vector<KTarget> targets;
    // The first sample at which every target is due, and the samples of history
    // that the step needs before its first observation.
    int firstSample = 0, history = 0;
    // Memory reads whose value of the preceding sample a step uses.
    std::set<std::size_t> earlierReads;
};
struct KInduction {
    Result base;
    // One step for each target, in the same order.
    std::vector<Obligation> steps;
};

KPlan prepareKInduction(Model &model, const std::vector<std::string> &labels);
KInduction kInduct(const Model &model, const KPlan &plan, int k, const Budget &budget);
int reportKInduction(const Model &model, const KPlan &plan, int k, const KInduction &result,
                     const Budget &budget, const std::filesystem::path &dir);
} // namespace native
