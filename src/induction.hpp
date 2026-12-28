// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "helper.hpp"
#include "model.hpp"
#include "paths.hpp"
#include "pdr.hpp"
#include <algorithm>

namespace native {
struct Candidate {
    const Property &target;
    ExprId predicate;
    std::string expression;
};

// A satisfying assignment to an obligation can start in an unreachable state.
struct Obligation : Witness {
    std::optional<Stop> stop;
    // The query in SMT-LIB 2, so that another solver can repeat it.
    std::string formula;

    bool unsat() const { return !stop && trace.empty(); }
};

struct Induction {
    Obligation initiation, closure;
    // One for each target, in the same order.
    std::vector<Obligation> exclusions;

    bool allUnsat() const {
        return initiation.unsat() && closure.unsat() &&
               std::ranges::all_of(exclusions, &Obligation::unsat);
    }
};

struct CheckedCandidate {
    Induction checks;
    // Set once all of these checks pass, unless the assumptions contradict each other.
    std::optional<LegalPaths> paths;
    int firstIllegal = -1;
};

Candidate candidate(Model &model, std::string_view label,
                    const std::optional<std::string> &invariant);
// Check that a state predicate holds initially, is kept by every legal step and
// rules out a failure or a hit of each target.
// The traces have the values of all registers only if "showsAll" is true. That takes longer.
Induction induct(const Model &model, const std::vector<const Property *> &targets,
                 ExprId predicate, const Budget &budget, bool showsAll);
CheckedCandidate checkCandidate(const Model &model, const Candidate &candidate,
                                const Budget &budget);
int reportInduction(const Model &model, const Candidate &candidate, const CheckedCandidate &result,
                    const Budget &budget, const std::filesystem::path &dir);

struct KTarget {
    std::size_t index;
    Property step;
};
// Assertions that hold together or not at all. Each step assumes every one of
// them at K observations, so a single UNSAT step shows nothing by itself.
struct KPlan {
    std::vector<KTarget> targets;
    // The first sample from which all checks of every target are due, and the samples of
    // history that the step needs before its first observation.
    int firstSample = 0, history = 0;
    // The design as the proofs see it, with helpers. The bounded searches do not use it, so
    // they confirm every failure on their own.
    Model proof;
};
struct KInduction {
    // Usually K samples in which every target is due. More if the assumptions
    // contradict each other only later.
    int depth = 0;
    Result base;
    // One step for each target, in the same order.
    std::vector<Obligation> steps;
    // Set once the base and all steps are UNSAT.
    std::optional<LegalPaths> paths;
};

struct FoundInvariant {
    // The bounded search, first over a short prefix. If the invariant search meets
    // a failing path, this runs again up to that failure, so every reported failure comes from it.
    int depth = 0;
    Result base;
    // The search over all groups of targets. Set once the prefix has no failure.
    struct Search {
        bool complete = false;
        std::optional<Stop> stop;
        unsigned frames = 0, queries = 0;
    };
    std::optional<Search> search;
    // Conjunction of clauses in RTL syntax. No clause means that any state is safe.
    std::vector<std::string> clauses;
    std::optional<Induction> checks;
    // Set once all of these checks pass.
    std::optional<LegalPaths> paths;
};

KPlan prepareKInduction(Model &model, const std::vector<std::string> &labels);
KInduction kInduct(const Model &model, const KPlan &plan, int k, const Budget &budget);
FoundInvariant findInvariant(const Model &model, KPlan &plan, const Budget &budget);
int reportInvariant(const Model &model, const KPlan &plan, const FoundInvariant &result,
                    const Budget &budget, const std::filesystem::path &dir);
int reportKInduction(const Model &model, const KPlan &plan, int k, const KInduction &result,
                     const Budget &budget, const std::filesystem::path &dir);
} // namespace native
