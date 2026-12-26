// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "cone.hpp"
#include <algorithm>
#include <bit>
#include <unordered_map>

namespace native {
namespace {
// Each group has a solver with its own copy of the logic. More of them save little time
// and cost memory.
constexpr std::size_t maxGroups = 32;
// Two parts belong together if they share at least one eighth of their logic. The value
// comes from measurements. Any other one only changes the speed.
constexpr std::size_t similar = 8;

// A set of numbers below a fixed size.
class Members {
    std::vector<std::uint64_t> words;

  public:
    explicit Members(std::size_t size) : words((size + 63) / 64) {}
    // True if the number is new.
    bool insert(std::size_t i) {
        const auto bit = std::uint64_t{1} << i % 64;
        return !(std::exchange(words[i / 64], words[i / 64] | bit) & bit);
    }
    bool contains(std::size_t i) const { return words[i / 64] >> i % 64 & 1; }
    void add(const Members &other) {
        for (std::size_t i = 0; i < words.size(); ++i)
            words[i] |= other.words[i];
    }
    std::size_t count() const {
        std::size_t result = 0;
        for (auto word : words)
            result += static_cast<std::size_t>(std::popcount(word));
        return result;
    }
    std::size_t shared(const Members &other) const {
        std::size_t result = 0;
        for (std::size_t i = 0; i < words.size(); ++i)
            result += static_cast<std::size_t>(std::popcount(words[i] & other.words[i]));
        return result;
    }
};

struct Part {
    // The expressions tell how much work two parts have in common.
    Members logic, signals, assumptions;
    void add(const Part &other) {
        logic.add(other.logic);
        signals.add(other.signals);
        assumptions.add(other.assumptions);
    }
};

class Dependencies {
    const Model &model;
    std::vector<std::string> names;
    std::unordered_map<std::string, std::size_t> numbers;
    // What the next value of each signal reads, at the clock or by a reset.
    std::vector<std::vector<ExprId>> reads;
    std::vector<std::vector<std::size_t>> sources;
    std::vector<std::pair<std::size_t, Part>> assumed;

  public:
    explicit Dependencies(const Model &model) : model(model) {
        for (const auto *group : {&model.inputs, &model.states})
            for (const auto &[name, type] : *group) {
                numbers.emplace(name, names.size());
                names.push_back(name);
            }
        for (const auto &[name, memory] : model.large) {
            numbers.emplace(name, names.size());
            names.push_back(name);
        }
        reads.resize(names.size());
        sources.resize(names.size());
        auto read = [&](const Update &update) {
            const auto state = numbers.at(update.state);
            reads[state].insert(reads[state].end(), {update.guard, update.rhs});
            if (update.index) reads[state].push_back(update.index->selector);
            for (const auto &index : update.word)
                if (auto id = std::get_if<ExprId>(&index)) reads[state].push_back(*id);
            return state;
        };
        for (const auto &update : model.updates)
            read(update);
        for (const auto &reset : model.resets)
            for (const auto &update : reset.updates)
                for (auto state = read(update); const auto &source : reset.sources)
                    sources[state].push_back(numbers.at(source.signal));
        for (std::size_t i = 0; i < model.properties.size(); ++i)
            if (model.properties[i].kind == Property::Assume)
                assumed.emplace_back(i, support(model.properties[i]));
    }

    Part none() const {
        // Values read outside a memory count as signals after the named ones.
        return {Members(model.expressions.size()),
                Members(names.size() + model.outsideReads.size()),
                Members(model.properties.size())};
    }

    // Everything that the conditions of a property depend on through registers.
    Part support(const Property &p) const {
        auto part = none();
        std::vector<std::size_t> open;
        auto find = [&](std::size_t signal) {
            if (part.signals.insert(signal) && signal < names.size()) open.push_back(signal);
        };
        auto visit = [&](auto &self, ExprId id) -> void {
            if (!part.logic.insert(id)) return;
            const auto &expr = model.expressions.at(id);
            if (auto name = std::get_if<std::string>(&expr.value)) {
                if (auto it = model.definitions.find(*name); it != model.definitions.end())
                    self(self, it->second);
                else
                    find(numbers.at(*name));
            } else if (auto unknown = std::get_if<Unknown>(&expr.value)) {
                find(names.size() + unknown->read);
            } else if (auto access = std::get_if<Access>(&expr.value)) {
                find(numbers.at(access->memory));
            }
            eachOperand(expr, [&](ExprId operand) { self(self, operand); });
        };
        for (auto attempt : p.attempts())
            for (const auto *sequence : {&attempt->lhs, &attempt->rhs})
                for (const auto &step : *sequence)
                    visit(visit, step.test);
        if (p.disable) visit(visit, *p.disable);
        // Whether the condition can be true for a moment also depends on whatever starts the
        // blocks behind it, even if the value does not.
        if (p.disable && p.isDelayed())
            for (const auto &name : model.startsOf(*p.disable)) {
                if (auto wire = model.definitions.find(name); wire != model.definitions.end())
                    visit(visit, wire->second);
                else if (auto number = numbers.find(name); number != numbers.end())
                    find(number->second);
            }
        while (!open.empty()) {
            const auto signal = open.back();
            open.pop_back();
            for (auto id : reads[signal])
                visit(visit, id);
            for (auto source : sources[signal])
                find(source);
        }
        return part;
    }

    // Add the assumptions that share a signal. Each can bring signals that connect others.
    void close(Part &part) const {
        for (bool grown = true; std::exchange(grown, false);)
            for (const auto &[index, other] : assumed)
                if (!part.assumptions.contains(index) && part.signals.shared(other.signals)) {
                    part.add(other);
                    part.assumptions.insert(index);
                    grown = true;
                }
    }

    // The same with facts in addition.
    Cone close(Part part, const std::vector<const Property *> &facts) const {
        std::vector<Part> others;
        for (const auto *fact : facts)
            others.push_back(support(*fact));
        std::set<std::size_t> used;
        for (bool grown = true; std::exchange(grown, false);) {
            close(part);
            for (std::size_t i = 0; i < others.size(); ++i)
                if (!used.contains(i) && part.signals.shared(others[i].signals)) {
                    part.add(others[i]);
                    used.insert(i);
                    grown = true;
                }
        }
        auto result = cone(part);
        result.facts = std::move(used);
        return result;
    }

    Part ofAssumptions() const {
        auto part = none();
        for (const auto &[index, other] : assumed) {
            part.add(other);
            part.assumptions.insert(index);
        }
        return part;
    }

    Cone cone(const Part &part) const {
        Cone result;
        for (std::size_t i = 0; i < names.size(); ++i)
            if (part.signals.contains(i)) result.signals.insert(names[i]);
        for (const auto &[index, other] : assumed)
            if (part.assumptions.contains(index)) result.assumptions.insert(index);
        return result;
    }
};
} // namespace

bool Cone::isWhole(const Model &model) const {
    const auto all = std::ranges::count(model.properties, Property::Assume, &Property::kind);
    return signals.size() == model.inputs.size() + model.states.size() + model.large.size() &&
           std::cmp_equal(assumptions.size(), all);
}

Cone coneOf(const Model &model, const Property &property,
            const std::vector<const Property *> &facts) {
    const Dependencies dependencies(model);
    return dependencies.close(dependencies.support(property), facts);
}

Cone legalityOf(const Model &model, const std::vector<const Property *> &facts) {
    const Dependencies dependencies(model);
    return dependencies.close(dependencies.ofAssumptions(), facts);
}

Partition partition(const Model &model, const std::vector<std::size_t> &goals) {
    const Dependencies dependencies(model);
    struct Candidate {
        Part part;
        std::size_t size;
        std::vector<std::size_t> goals;
    };
    // Start with the largest parts. The smaller ones then find the group that has
    // most of their logic anyway.
    std::vector<Candidate> parts, groups;
    for (auto goal : goals) {
        auto part = dependencies.support(model.properties.at(goal));
        dependencies.close(part);
        const auto size = part.logic.count();
        parts.push_back({std::move(part), size, {goal}});
    }
    std::ranges::stable_sort(parts, std::greater{}, &Candidate::size);
    for (auto &next : parts) {
        auto best = groups.end();
        std::size_t common = 0, total = 1;
        for (auto it = groups.begin(); it != groups.end(); ++it) {
            const auto both = next.part.logic.shared(it->part.logic);
            const auto either = next.size + it->size - both;
            if (both * total > common * either) {
                best = it;
                common = both;
                total = either;
            }
        }
        if (common * similar < total) {
            if (groups.size() < maxGroups) {
                groups.push_back(std::move(next));
                continue;
            }
            best = std::ranges::min_element(groups, {}, &Candidate::size);
        }
        best->part.add(next.part);
        best->size = best->part.logic.count();
        best->goals.push_back(next.goals.front());
    }

    Partition result;
    for (auto &group : groups) {
        std::ranges::sort(group.goals);
        result.groups.push_back({dependencies.cone(group.part), std::move(group.goals)});
    }
    std::ranges::sort(result.groups, {}, &GoalGroup::goals);
    result.legality = dependencies.cone(dependencies.ofAssumptions());
    return result;
}
} // namespace native
