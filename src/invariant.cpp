// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "relations.hpp"
#include <algorithm>
#include <stdexcept>

namespace native {
namespace {
constexpr BitType bit{1, false};

// Halve the list in each round. A long chain would nest as deep as it is long.
ExprId join(Model &model, Binary::Op op, std::vector<ExprId> terms) {
    if (terms.empty()) return model.add(bit, op == Binary::And);
    while (terms.size() > 1) {
        std::vector<ExprId> pairs;
        for (std::size_t i = 0; i + 1 < terms.size(); i += 2)
            pairs.push_back(model.add(bit, Binary{op, terms[i], terms[i + 1]}));
        if (terms.size() % 2) pairs.push_back(terms.back());
        terms = std::move(pairs);
    }
    return terms.front();
}

ExprId predicateOf(Model &model, const Clause &clause) {
    std::vector<ExprId> any;
    for (const auto &[state, offset, value] : clause) {
        const auto type = model.states.at(state);
        auto term = model.add(type, state);
        if (type.width > 1) term = model.add(bit, Select{term, offset});
        any.push_back(value ? term : model.add(bit, Unary{Unary::Not, term}));
    }
    return join(model, Binary::Or, any);
}

// Use the declared index of each bit, so that the text can go into an assertion.
std::string render(const Model &model, const Clause &clause) {
    std::string text;
    for (const auto &[state, offset, value] : clause) {
        const auto &type = model.states.at(state);
        text += text.empty() ? "" : " || ";
        text += (value ? "" : "!") + state;
        if (type.width > 1) {
            const auto distance = static_cast<int>(offset);
            const int index = type.right + (type.left < type.right ? -distance : distance);
            text += "[" + std::to_string(index) + "]";
        }
    }
    return text.empty() ? "1'b0" : text;
}

// If a query of the search ran out of time, keep only the samples before it. The
// result is the one of a complete search to the returned depth, or zero if there
// is no such search. Assumptions are checked first at each sample.
int shorten(const Model &model, Result &base) {
    if (base.firstIllegal >= 0 || (base.pathStop && endsRun(*base.pathStop))) return 0;
    int depth = 256;
    for (std::size_t i = 0; i < base.findings.size(); ++i) {
        const auto &finding = base.findings[i];
        if (!finding.trace.empty()) return 0;
        if (model.properties[i].kind != Property::Assume)
            depth = std::min(depth, finding.checkedSamples);
    }
    if (depth < 2) return 0;
    base.pathStop.reset();
    for (auto &finding : base.findings) {
        finding.stop.reset();
        finding.checkedSamples = std::min(finding.checkedSamples, depth);
    }
    return depth;
}
} // namespace

FoundInvariant findInvariant(Model &model, const KPlan &plan, const Budget &budget) {
    FoundInvariant found;
    // A short prefix finds early failures and assumptions that soon contradict each other.
    auto examine = [&](int depth) {
        found.depth = depth;
        found.base = search(model, depth, budget);
        return found.base.allUnsat();
    };
    if (!examine(8)) {
        // The proof does not depend on the length of the prefix.
        const int depth = shorten(model, found.base);
        if (!depth) return found;
        found.depth = depth;
    }

    // Search each group of related targets alone. The checks below use the whole design, so
    // they do not rely on the groups.
    std::vector<const Property *> targets;
    std::vector<std::size_t> goals;
    for (const auto &target : plan.targets) {
        targets.push_back(&model.properties[target.index]);
        goals.push_back(target.index);
    }
    std::vector<Property> facts;
    std::vector<std::string> clauses;
    auto add = [&](std::string text, ExprId test) {
        if (std::ranges::contains(clauses, text)) return;
        clauses.push_back(std::move(text));
        facts.push_back({Property::Assert, "", {}, {{0, test}}});
    };
    found.search.emplace();
    const auto groups = partition(model, goals).groups;
    const auto allRelations = findRelations(model, groups, budget);
    for (std::size_t n = 0; n < groups.size(); ++n) {
        const auto &group = groups[n];
        const auto &relations = allRelations[n];
        std::vector<const Property *> members;
        for (auto i : group.goals)
            members.push_back(&model.properties[i]);
        std::vector<ExprId> known;
        for (const auto &relation : relations)
            known.push_back(relation.test);
        const auto part = reach(model, group.cone, members, known, budget);
        found.search->frames = std::max(found.search->frames, part.frames);
        found.search->queries += part.queries;
        found.search->stop = part.stop;
        if (part.stop) return found;
        if (!part.invariant) {
            if (examine(part.steps + plan.firstSample + 1))
                throw std::logic_error("the bounded search does not confirm the failing path");
            return found;
        }
        for (auto i : part.relations)
            add(relations[i].text, relations[i].test);
        for (const auto &clause : *part.invariant)
            add(render(model, clause), predicateOf(model, clause));
    }
    found.search->complete = true;
    std::vector<ExprId> parts;
    for (const auto &fact : facts)
        parts.push_back(fact.rhs.front().test);
    const auto predicate = join(model, Binary::And, parts);
    auto checks = induct(model, targets, predicate, budget);
    auto fails = [](const Obligation &check) { return !check.trace.empty(); };
    if (fails(checks.initiation) || fails(checks.closure) ||
        std::ranges::any_of(checks.exclusions, fails))
        throw std::logic_error("the invariant found does not pass its checks");
    if (checks.allUnsat()) {
        std::vector<const Property *> known;
        for (const auto &fact : facts)
            known.push_back(&fact);
        found.paths = legalPaths(model, known, budget);
        if (const int end = found.paths->firstIllegal; end >= 0) {
            // The proof is empty from this sample on. Report only the contradiction.
            found.paths.reset();
            if (examine(end + 1))
                throw std::logic_error("the bounded search does not confirm the contradiction");
            return found;
        }
    }
    found.checks = std::move(checks);
    found.clauses = std::move(clauses);
    return found;
}
} // namespace native
