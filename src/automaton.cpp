// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "automaton.hpp"
#include "hierarchy.hpp"
#include <algorithm>
#include <map>

namespace native::frontend {
namespace {
using State = Automaton::State;
constexpr std::size_t maxStates = 256;
constexpr std::size_t maxOutcomes = 1024;

std::size_t add(Automaton &result, State state) {
    require(result.states.size() < maxStates,
            "a sequence without an upper bound needs more than 256 states");
    result.states.push_back(std::move(state));
    return result.states.size() - 1;
}

// Add the states of another automaton and return the number of the first one.
std::size_t append(Automaton &result, const Automaton &other) {
    const auto base = result.states.size();
    for (auto state : other.states) {
        for (auto &next : state.next)
            next += base;
        add(result, std::move(state));
    }
    return base;
}

std::vector<bool> reachable(const Automaton &all, bool forward) {
    std::vector<std::vector<std::size_t>> edges(all.states.size());
    std::vector<std::size_t> open;
    for (std::size_t i = 0; i < all.states.size(); ++i) {
        for (auto next : all.states[i].next)
            forward ? edges[i].push_back(next) : edges[next].push_back(i);
        if (forward ? all.states[i].first : all.states[i].last) open.push_back(i);
    }
    std::vector<bool> result(all.states.size());
    while (!open.empty()) {
        const auto i = open.back();
        open.pop_back();
        if (result[i]) continue;
        result[i] = true;
        open.insert(open.end(), edges[i].begin(), edges[i].end());
    }
    return result;
}

// Leave out states on no path from a first to a last one.
Automaton trimmed(const Automaton &all) {
    const auto from = reachable(all, true), to = reachable(all, false);
    std::vector<std::optional<std::size_t>> place(all.states.size());
    Automaton result{{}, all.empty};
    for (std::size_t i = 0; i < all.states.size(); ++i)
        if (from[i] && to[i]) {
            place[i] = result.states.size();
            result.states.push_back(all.states[i]);
        }
    for (auto &state : result.states) {
        std::vector<std::size_t> next;
        for (auto i : state.next)
            if (place[i]) next.push_back(*place[i]);
        std::ranges::sort(next);
        next.erase(std::ranges::unique(next).begin(), next.end());
        state.next = std::move(next);
    }
    return result;
}

std::vector<std::size_t> firsts(const Automaton &all) {
    std::vector<std::size_t> result;
    for (std::size_t i = 0; i < all.states.size(); ++i)
        if (all.states[i].first) result.push_back(i);
    return result;
}

std::vector<SequenceTerm> joined(std::vector<SequenceTerm> one,
                                 const std::vector<SequenceTerm> &other) {
    one.insert(one.end(), other.begin(), other.end());
    return one;
}

// The other one starts at the next sample.
Automaton then(const Automaton &one, const Automaton &other) {
    auto result = one;
    const auto base = append(result, other);
    const auto starts = firsts(other);
    for (std::size_t i = 0; i < result.states.size(); ++i) {
        auto &state = result.states[i];
        if (i >= base) {
            state.first = state.first && one.empty;
            continue;
        }
        if (state.last)
            for (auto start : starts)
                state.next.push_back(base + start);
        state.last = state.last && other.empty;
    }
    result.empty = one.empty && other.empty;
    return trimmed(result);
}

// The other one starts at the same sample. An empty match has none.
Automaton fuse(const Automaton &one, const Automaton &other) {
    Automaton result{one.states, false};
    const auto base = append(result, other);
    for (std::size_t i = 0; i < result.states.size(); ++i)
        (i < base ? result.states[i].last : result.states[i].first) = false;
    for (std::size_t i = 0; i < base; ++i) {
        if (!one.states[i].last) continue;
        for (auto start : firsts(other)) {
            auto state = result.states[base + start];
            state.terms = joined(one.states[i].terms, state.terms);
            state.first = one.states[i].first;
            const auto added = add(result, std::move(state));
            for (std::size_t from = 0; from < base; ++from)
                if (std::ranges::contains(one.states[from].next, i))
                    result.states[from].next.push_back(added);
        }
    }
    return trimmed(result);
}

// A term or its opposite.
struct Literal {
    SequenceTerm term;
    bool holds = true;
};

Literal literal(const SequenceTerm &term) {
    if (term.expression || term.unless.size() != 1) return {term};
    auto result = literal(term.unless.front());
    result.holds = !result.holds;
    return result;
}

bool same(const SequenceTerm &one, const SequenceTerm &other) {
    return one.expression == other.expression && one.item == other.item &&
           one.offset == other.offset && std::ranges::equal(one.unless, other.unless, same);
}

// Decide one term after the other until it is known which of the states hold, and call the
// function for each outcome. Terms that no longer matter stay open.
template <typename F>
void decide(const std::vector<std::vector<Literal>> &states, std::vector<Literal> &known,
            const F &outcome) {
    std::vector<std::size_t> holding;
    for (std::size_t i = 0; i < states.size(); ++i) {
        const Literal *open = nullptr;
        bool fails = false;
        for (const auto &one : states[i]) {
            auto it = std::ranges::find_if(known, [&](const Literal &other) {
                return same(one.term, other.term);
            });
            if (it == known.end())
                open = open ? open : &one;
            else
                fails = fails || it->holds != one.holds;
        }
        if (fails) continue;
        if (open) {
            for (bool holds : {true, false}) {
                known.push_back({open->term, holds});
                decide(states, known, outcome);
                known.pop_back();
            }
            return;
        }
        holding.push_back(i);
    }
    outcome(holding);
}

SequenceTerm unless(std::vector<SequenceTerm> terms) {
    return {0, nullptr, nullptr, std::move(terms)};
}

// Follow all states that an attempt can be in at the same time. Each new state stands for all
// outcomes of their terms that lead to the same states, so an attempt is in at most one of them.
Automaton determined(const Automaton &source, bool first) {
    const auto all = trimmed(source);
    using Set = std::vector<std::size_t>;
    std::map<Set, std::vector<std::size_t>> known;
    std::vector<Set> open{firsts(all)}, after;
    Automaton result;
    while (!open.empty()) {
        const auto candidates = open.back();
        open.pop_back();
        if (known.contains(candidates)) continue;
        auto &found = known[candidates];
        std::vector<std::vector<Literal>> terms;
        for (auto i : candidates) {
            auto &list = terms.emplace_back();
            for (const auto &term : all.states[i].terms)
                list.push_back(literal(term));
        }
        std::vector<Literal> decided;
        // The outcomes for each set of next states. Nothing follows the wanted end.
        std::map<Set, std::vector<std::vector<SequenceTerm>>> outcomes;
        std::size_t count = 0;
        decide(terms, decided, [&](const Set &holding) {
            require(++count <= maxOutcomes, "too many parts of a sequence without an upper bound "
                                            "can match at once");
            Set next;
            bool match = false;
            for (auto i : holding) {
                const auto &state = all.states[candidates[i]];
                match = match || state.last;
                next.insert(next.end(), state.next.begin(), state.next.end());
            }
            const bool end = match || holding.empty();
            if (end && match != first) return;
            if (end) next.clear();
            std::ranges::sort(next);
            next.erase(std::ranges::unique(next).begin(), next.end());
            auto &outcome = outcomes[next].emplace_back();
            for (const auto &[term, holds] : decided)
                outcome.push_back(holds ? term : unless({term}));
        });
        for (auto &[next, some] : outcomes) {
            State state{std::move(some.front()), {}, candidates == firsts(all), next.empty()};
            if (some.size() > 1) {
                // One of them holds unless none does.
                std::vector<SequenceTerm> none{unless(std::move(state.terms))};
                for (std::size_t i = 1; i < some.size(); ++i)
                    none.push_back(unless(std::move(some[i])));
                state.terms = {unless(std::move(none))};
            }
            if (!next.empty()) open.push_back(next);
            found.push_back(add(result, std::move(state)));
            after.push_back(next);
        }
    }
    for (std::size_t i = 0; i < after.size(); ++i)
        if (!after[i].empty()) result.states[i].next = known.at(after[i]);
    return trimmed(result);
}
} // namespace

std::vector<int> Automaton::distances() const {
    std::vector<int> result(states.size(), -1);
    auto open = firsts(*this);
    for (int distance = 0; !open.empty(); ++distance) {
        std::vector<std::size_t> next;
        for (auto i : open) {
            if (result[i] >= 0) continue;
            result[i] = distance;
            next.insert(next.end(), states[i].next.begin(), states[i].next.end());
        }
        open = std::move(next);
    }
    return result;
}

bool Automaton::matches() const {
    return std::ranges::any_of(states, &State::last);
}

Automaton sample(std::vector<SequenceTerm> terms) {
    return {{{std::move(terms), {}}}, false};
}

Automaton automaton(const Matches &ways) {
    Automaton result;
    for (const auto &way : ways) {
        Automaton chain{{}, true};
        for (int i = 0; i <= way.end; ++i) {
            std::vector<SequenceTerm> terms;
            for (const auto &term : shifted(way, -i).terms)
                if (term.offset == 0) terms.push_back(term);
            chain = then(chain, sample(std::move(terms)));
        }
        result = unite(std::move(result), chain);
    }
    return result;
}

Automaton unite(Automaton one, const Automaton &other) {
    append(one, other);
    one.empty = one.empty || other.empty;
    return one;
}

Automaton follow(const Automaton &one, Count delay, const Automaton &other) {
    const auto [min, max] = delay;
    Automaton result;
    if (min == 0) result = fuse(one, other);
    if (max && *max == 0) return result;
    const auto wait = repeat(sample(), {std::max(min, 1) - 1, max ? std::optional(*max - 1) : max});
    return trimmed(unite(std::move(result), then(one, then(wait, other))));
}

Automaton repeat(const Automaton &body, Count count) {
    const auto [min, max] = count;
    Automaton rest{{}, true};
    if (max) {
        for (int i = min; i < *max; ++i) {
            rest = then(body, rest);
            rest.empty = true;
        }
    } else {
        rest = body;
        const auto starts = firsts(body);
        for (auto &state : rest.states)
            if (state.last) state.next.insert(state.next.end(), starts.begin(), starts.end());
        rest = trimmed(rest);
        rest.empty = body.empty || min == 0;
    }
    for (int i = max ? 0 : 1; i < min; ++i)
        rest = then(body, rest);
    return rest;
}

Automaton both(const Automaton &one, const Automaton &other, bool intersect) {
    // One of the two can have ended before.
    using Place = std::pair<std::optional<std::size_t>, std::optional<std::size_t>>;
    using Places = std::vector<std::optional<std::size_t>>;
    std::map<Place, std::size_t> known;
    std::vector<Place> places;
    Automaton result{{}, one.empty && other.empty};
    auto enter = [&](const Places &left, const Places &right) {
        std::vector<std::size_t> found;
        for (auto a : left)
            for (auto b : right) {
                if (!a && !b) continue;
                const auto [entry, added] = known.try_emplace({a, b}, places.size());
                found.push_back(entry->second);
                if (!added) continue;
                places.push_back({a, b});
                State state{{}, {}, false, true};
                state.last = (!a || one.states[*a].last) && (!b || other.states[*b].last);
                if (a) state.terms = one.states[*a].terms;
                if (b) state.terms = joined(std::move(state.terms), other.states[*b].terms);
                add(result, std::move(state));
            }
        return found;
    };
    auto starts = [&](const Automaton &all) {
        const auto list = firsts(all);
        Places result(list.begin(), list.end());
        if (all.empty && !intersect) result.push_back(std::nullopt);
        return result;
    };
    for (auto i : enter(starts(one), starts(other)))
        result.states[i].first = true;
    auto after = [&](const Automaton &all, std::optional<std::size_t> i) {
        Places result;
        if (i) result.assign(all.states[*i].next.begin(), all.states[*i].next.end());
        if (!intersect && (!i || all.states[*i].last)) result.push_back(std::nullopt);
        return result;
    };
    for (std::size_t i = 0; i < places.size(); ++i) {
        const auto [a, b] = places[i];
        auto next = enter(after(one, a), after(other, b));
        result.states[i].next = std::move(next);
    }
    return trimmed(result);
}

Automaton throughout(const std::vector<SequenceTerm> &terms, Automaton other) {
    for (auto &state : other.states)
        state.terms = joined(terms, state.terms);
    return other;
}

Automaton within(const Automaton &one, const Automaton &other) {
    const auto any = repeat(sample(), {0, std::nullopt});
    return both(then(then(any, one), any), other, true);
}

Automaton firstOf(const Automaton &all) {
    // An empty match is always there and comes before any other.
    return all.empty ? Automaton{{}, true} : determined(all, true);
}

Automaton failing(const Automaton &all) { return determined(all, false); }
} // namespace native::frontend
