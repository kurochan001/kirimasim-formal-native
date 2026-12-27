// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "helper.hpp"
#include <algorithm>
#include <bit>
#include <cctype>
#include <cstdint>
#include <numeric>
#include <ranges>

namespace native {
std::string newName(const Model &model, std::string_view text, std::string_view ending) {
    std::string base;
    for (unsigned char c : text)
        base += std::isalnum(c) || c == '_' ? static_cast<char>(c) : '_';
    for (int i = 1;; ++i) {
        auto name = base + std::string(ending) + std::to_string(i);
        if (!model.inputs.contains(name) && !model.states.contains(name) &&
            !model.definitions.contains(name) && !model.storage.contains(name))
            return name;
    }
}

namespace {
constexpr BitType bit{1, false};

class Builder {
    Model &model;
    // The model keeps growing, but the pulses stay those of the design.
    const std::set<std::string> pulsing;
    // Tells at which samples each clock has an edge. Empty if there is only one clock.
    const std::vector<ExprId> ticks;
    // What the properties of one clock share.
    struct Shared {
        std::map<ExprId, ExprId> known;
        // The registers for $past by operand.
        std::map<ExprId, ExprId> earlier;
        // True once the clock has had 0, 1, 2 edges and so on.
        std::vector<ExprId> started;
        // The registers that carry an attempt on by its conditions so far.
        std::map<ExprId, ExprId> chained;
    };
    std::vector<Shared> clocks;
    // The registers for the states of sequences by name.
    std::map<std::string, ExprId> states;
    std::set<std::string> visited;
    // The property that the next helpers belong to, and the clock of the present attempt.
    const Property *owner = nullptr;
    std::size_t clock = 0;
    std::vector<BitLevel> sources;
    // False if the sources cannot tell all pulses that make the disable condition true.
    bool knowsSources = true;
    // Ways to match a sequence often start alike. They share their conditions and registers.
    // The conditions of a property with a disable condition contain its own Calm.
    std::map<std::pair<ExprId, ExprId>, ExprId> pairs;
    std::map<bool, ExprId> calms;

    template <typename T> ExprId add(T value) { return model.add(bit, std::move(value)); }
    bool isTrue(ExprId id) const {
        auto constant = std::get_if<bool>(&model.expressions.at(id).value);
        return constant && *constant;
    }
    ExprId both(ExprId a, ExprId b) {
        if (isTrue(a) || isTrue(b)) return isTrue(a) ? b : a;
        auto [it, isNew] = pairs.try_emplace({a, b});
        if (isNew) it->second = add(Binary{Binary::And, a, b});
        return it->second;
    }
    // A condition can have any width. It holds if the value is not 0.
    ExprId truth(ExprId id) {
        if (model.isConstant(id) && model.valueAtStart(id).value_or(0)) return add(true);
        return model.expressions.at(id).type.width == 1 ? id : add(Unary{Unary::ReduceOr, id});
    }
    ExprId negated(ExprId id) { return add(Unary{Unary::Not, id}); }

    Shared &shared() { return clocks.at(clock); }

    // True if the disable condition has not become true since the sample before. At the first
    // sample of an attempt it counts from the edge on.
    std::optional<ExprId> calm(bool start) {
        if (!owner->disable) return std::nullopt;
        auto [it, isNew] = calms.try_emplace(start);
        if (isNew) it->second = add(Calm{*owner->disable, owner->disableReadsState, start});
        return it->second;
    }

    // A register with the value from the sample before, or from the last edge of its clock if
    // there are several. A pulse of the disable condition clears those that stand for attempts,
    // so that equal states have the same open attempts.
    ExprId remember(ExprId value, bool attempt) {
        auto type = model.expressions.at(value).type;
        type = {type.width, type.isSigned, static_cast<int>(type.width) - 1, 0};
        const auto name = newName(model, owner->id, "_past");
        const auto zero = type.width == 1 ? add(false) : model.add(type, Literal{"0"});
        const auto self = model.add(type, name);
        model.states.emplace(name, type);
        model.initial.emplace(name, zero);
        const auto quiet = attempt && !ticks.empty() ? calm(false) : std::nullopt;
        if (quiet) {
            // The condition also cancels attempts at samples without an edge of this clock.
            const auto tick = ticks[clock];
            const auto kept = both(negated(tick), both(self, *quiet));
            model.updates.push_back(
                {name, add(true), add(Binary{Binary::Or, both(tick, value), kept}), 0});
        } else {
            model.updates.push_back(
                {name, ticks.empty() ? add(true) : ticks[clock], value, 0});
        }
        const auto resets = attempt ? sources : std::vector<BitLevel>{};
        if (!resets.empty()) model.resets.push_back({resets, {{name, add(true), zero, 0}}});
        model.helpers.push_back({name, owner->id, value, resets,
                                 quiet ? owner->disable : std::nullopt, clock,
                                 !attempt || knowsSources});
        return self;
    }

    ExprId rewrite(ExprId id) {
        auto &known = shared().known;
        if (auto it = known.find(id); it != known.end()) return it->second;
        auto expr = model.expressions.at(id);
        auto result = id;
        if (auto name = std::get_if<std::string>(&expr.value)) {
            visit(*name);
        } else if (auto u = std::get_if<Unary>(&expr.value); u && u->op == Unary::Past) {
            auto &earlier = shared().earlier;
            auto it = earlier.find(u->operand);
            if (it == earlier.end()) {
                it = earlier.emplace(u->operand, remember(rewrite(u->operand), false)).first;
                if (model.testsOfX.contains(u->operand))
                    model.flagsOfX.insert(std::get<std::string>(
                        model.expressions.at(it->second).value));
            }
            result = it->second;
        } else if (auto since = std::get_if<Since>(&expr.value)) {
            // Before its first sample the condition is false because no attempt is that old.
            result = rewrite(since->operand);
            if (since->back) {
                const auto state = std::get<std::string>(model.expressions.at(result).value);
                auto it = states.find(state);
                if (it == states.end())
                    it = states.emplace(state, remember(result, true)).first;
                result = it->second;
            }
        } else if (auto early = std::get_if<Early>(&expr.value)) {
            auto &started = shared().started;
            if (started.empty()) started.push_back(add(true));
            while (std::ssize(started) <= early->first)
                started.push_back(remember(started.back(), false));
            const auto seen = started.at(static_cast<std::size_t>(early->first));
            const auto after = rewrite(early->after), before = rewrite(early->before);
            result = model.add(expr.type, Mux{seen, after, before});
        } else if (auto pair = std::get_if<Binary>(&expr.value); pair && pair->op == Binary::And) {
            result = both(truth(rewrite(pair->left)), truth(rewrite(pair->right)));
        } else {
            bool changed = false;
            eachOperand(expr, [&](ExprId &operand) {
                const auto next = rewrite(operand);
                changed |= next != operand;
                operand = next;
            });
            if (changed) result = model.add(expr.type, expr.value);
            // A search that follows the accesses to a memory needs the new address as well.
            if (auto read = model.reads.find(id); changed && read != model.reads.end()) {
                auto access = read->second;
                for (auto &index : access.indices)
                    if (auto selector = std::get_if<ExprId>(&index)) *selector = rewrite(*selector);
                model.reads.emplace(result, std::move(access));
            }
        }
        known.emplace(id, result);
        return result;
    }

    // The states of a sequence without an upper bound are definitions that read each other.
    void visit(const std::string &name) {
        if (!name.starts_with('!') || !visited.insert(name).second) return;
        const auto value = rewrite(model.definitions.at(name));
        model.definitions.at(name) = value;
    }

    // The levels of pulsing inputs that make the disable condition true on their own.
    void findSources(ExprId id, bool negative) {
        const auto &expr = model.expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value))
            if (auto it = model.definitions.find(*name); it != model.definitions.end())
                return findSources(it->second, negative);
        if (auto u = std::get_if<Unary>(&expr.value);
            u && (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1)))
            return findSources(u->operand, !negative);
        if (auto b = std::get_if<Binary>(&expr.value)) {
            const bool logical = b->op == (negative ? Binary::And : Binary::Or);
            const bool bitwise = b->op == (negative ? Binary::BitAnd : Binary::BitOr);
            if (logical || (bitwise && expr.type.width == 1)) {
                const auto right = b->right;
                findSources(b->left, negative);
                return findSources(right, negative);
            }
        }
        // A wire can have bits of several inputs, so follow the only bit that counts here.
        const auto bit = expr.type.width == 1 ? model.source(id, 0) : std::nullopt;
        const auto inputs = model.inputsOf(bit ? bit->id : id);
        if (std::ranges::none_of(inputs, [&](auto &name) { return pulsing.contains(name); }))
            return;
        const auto levels = model.levels(id, !negative);
        if (!levels) {
            // With several clocks the conditions of each attempt see all pulses. An attempt that
            // a pulse has canceled is then only still in the state at the next sample.
            if (ticks.empty())
                owner->reject(
                    "a proof cannot follow the inputs of this disable iff between samples");
            knowsSources = false;
            return;
        }
        for (const auto &level : *levels)
            if (pulsing.contains(level.signal)) sources.push_back(level);
    }

    void enter(const Property &p) {
        owner = &p;
        clock = p.clock;
        sources.clear();
        calms.clear();
        knowsSources = true;
        if (p.disable) findSources(*p.disable, false);
        if (!knowsSources) sources.clear();
    }

    // The checks of an open attempt count from the sample at which its sequence matches.
    void close(Property &p) {
        clock = p.clock;
        if (p.open) {
            const int first = p.lhs.empty() ? 0 : p.lhs.front().offset;
            for (auto &test : p.lhs)
                test.offset -= first;
            p.open = false;
        }
        p.readsBefore = false;
        for (auto *sequence : {&p.lhs, &p.rhs})
            for (auto &test : *sequence)
                test.test = rewrite(test.test);
    }

    // True at each sample at which an attempt has this age and has met its conditions so far.
    // "open" tells the same without the conditions at that sample for each age up to there. The
    // attempt goes from register to register as long as its conditions hold.
    ExprId reached(std::vector<ExprId> &open, const Sequence &conditions, int age) {
        while (std::ssize(open) <= age) {
            const auto last = reached(open, conditions, static_cast<int>(open.size()) - 1);
            auto [next, isNew] = shared().chained.try_emplace(last);
            if (isNew) next->second = remember(last, true);
            open.push_back(next->second);
        }
        auto now = open.at(static_cast<std::size_t>(age));
        if (auto quiet = calm(age == 0)) now = both(now, *quiet);
        for (const auto &condition : conditions)
            if (condition.offset == age) now = both(now, truth(condition.test));
        return now;
    }

    ExprId atEdge(ExprId id) { return ticks.empty() ? id : both(ticks[clock], id); }

    // True at each sample at which no attempt fails a check.
    ExprId holdsNow(const Property &p, ExprId always) {
        auto result = always;
        std::vector<ExprId> open{always};
        for (const auto &check : p.rhs) {
            const auto now = reached(open, p.lhs, p.triggerOffset() + check.offset);
            result = both(result, negated(atEdge(both(now, negated(check.test)))));
        }
        return result;
    }

    // True at each sample at which an attempt of a cover has matched.
    ExprId hitNow(const Property &p, ExprId always) {
        std::vector<ExprId> open{always};
        return atEdge(reached(open, p.rhs, p.duration()));
    }

  public:
    Builder(Model &model, std::vector<ExprId> edges)
        : model(model), pulsing(model.pulsingInputs()), ticks(std::move(edges)),
          clocks(std::max<std::size_t>(ticks.size(), 1)) {}

    void build() {
        for (auto &p : model.properties)
            build(p);
        for (auto &ending : model.endings)
            if (ending.reached) build(*ending.reached);
        if (!model.helpers.empty()) model.sharesTerms = true;
    }

  private:
    void build(Property &p) {
        const auto attempts = p.attempts();
        // An ungated clock that is the only input has an edge at every sample.
        if (!ticks.empty() && !model.hasSeveralClocks() && !model.isGated(p)) return;
        const bool whole = !ticks.empty() || (p.kind == Property::Assume && p.isDelayed());
        if (!whole && !p.readsBefore && std::ranges::none_of(attempts, &Property::open)) return;
        // The operands of $past keep their registers, but each property has its own states.
        const auto original = p;
        enter(original);
        close(p);
        for (auto &other : p.others)
            close(other);
        if (!whole) return;
        const auto always = add(true);
        std::optional<ExprId> all;
        for (auto attempt : p.attempts()) {
            const bool cover = p.kind == Property::Cover;
            clock = attempt->clock;
            const auto one = cover ? hitNow(*attempt, always) : holdsNow(*attempt, always);
            all = !all ? one : cover ? add(Binary{Binary::Or, *all, one}) : both(*all, one);
        }
        p = {original.kind, original.id, {}, {{0, *all}}, std::nullopt, false, original.position};
    }
};

// The clocks with a period run by themselves. For each of their edges a register has the time to
// the next one. The run can start at any moment, and all values that a register can have are
// possible at the start. So a proof can begin at any sample as well. Returns the registers by the
// position of the clock.
std::map<std::size_t, ExprId> addWaits(Model &model, const std::vector<ExprId> &ticks) {
    struct Edge {
        std::size_t clock;
        std::int64_t period, place;
        std::size_t group;
    };
    std::vector<Edge> edges;
    // Nobody knows the distance between two groups. Clocks with a phase are in the same one.
    std::map<std::string, std::size_t> groups;
    std::map<std::size_t, std::int64_t> origins;
    std::int64_t unit = 0;
    for (std::size_t i = 0; i < ticks.size() && model.clocks[i].isInput(); ++i) {
        const auto &clock = model.clocks[i];
        const auto given = model.periods.find(clock.name);
        if (given == model.periods.end()) continue;
        // In halves, because a falling edge can be between two units.
        const auto [length, phase] = given->second;
        const auto group =
            groups.try_emplace(phase ? std::string() : clock.name, groups.size()).first->second;
        const auto place = 2 * std::int64_t{phase.value_or(0)} + (clock.rising ? 0 : length);
        const auto distance = place - origins.try_emplace(group, place).first->second;
        edges.push_back({i, 2 * std::int64_t{length}, distance, group});
        unit = std::gcd(unit, std::gcd(edges.back().period, distance));
    }
    if (edges.empty()) return {};
    // Only the order of the edges matters. It depends on the whole units between two groups and
    // on the order of their fractions, for which as many fractions as groups are enough.
    const auto fractions = std::ssize(groups);
    std::int64_t longest = 0;
    for (auto &edge : edges) {
        edge.period = edge.period / unit * fractions;
        edge.place = edge.place / unit * fractions;
        longest = std::max(longest, edge.period);
    }
    auto bitsOf = [](std::int64_t value) {
        return static_cast<unsigned>(std::bit_width(static_cast<std::uint64_t>(value)));
    };
    const BitType time{bitsOf(longest) + 1, false};
    auto number = [&](std::int64_t value) {
        return model.add(time, Literal{std::to_string(value)});
    };
    auto pair = [&](Binary::Op op, ExprId a, ExprId b) { return model.add(bit, Binary{op, a, b}); };
    auto assume = [&](ExprId test) {
        model.properties.push_back({Property::Assume, "", {}, {{0, test}}});
    };
    std::map<std::size_t, ExprId> waits;
    std::vector<std::string> names;
    std::vector<ExprId> now, after;
    std::optional<ExprId> starts, runs, shortest;
    for (const auto &edge : edges) {
        const auto &name = names.emplace_back(
            newName(model, model.clocks[edge.clock].name, "_wait"));
        const auto width = std::max(bitsOf(edge.period - 1), 1u);
        const BitType type{width, false, static_cast<int>(width) - 1, 0};
        model.states.emplace(name, type);
        model.waits.emplace(name, Wait{edge.clock, static_cast<std::uint64_t>(edge.period)});
        const auto wait = model.add(time, Unary{Unary::Convert, model.add(type, name)});
        waits.emplace(edge.clock, wait);
        now.push_back(pair(Binary::Equal, wait, number(0)));
        after.push_back(model.add(time, Mux{now.back(), number(edge.period), wait}));
        const auto tick = ticks[edge.clock];
        starts = starts ? pair(Binary::Or, *starts, now.back()) : now.back();
        runs = runs ? pair(Binary::Or, *runs, tick) : tick;
        shortest = !shortest ? after.back()
                             : model.add(time, Mux{pair(Binary::Less, *shortest, after.back()),
                                                   *shortest, after.back()});
        assume(pair(Binary::Less, wait, number(edge.period)));
    }
    assume(*starts);
    // Clocks without a period can have edges in between.
    for (std::size_t i = 0; i < edges.size(); ++i) {
        const auto [clock, period, place, group] = edges[i];
        assume(pair(Binary::Equal, ticks[clock], pair(Binary::And, *runs, now[i])));
        const auto type = model.states.at(names[i]);
        const auto left = model.add(time, Binary{Binary::Subtract, after[i], *shortest});
        model.updates.push_back({names[i], *runs, model.add(type, Unary{Unary::Convert, left}), 0});
        for (std::size_t j = 0; j < i; ++j) {
            // The moments that both edges allow. If each pair of a group has one, all have.
            const auto common = std::gcd(period, edges[j].period);
            if (group != edges[j].group || common == 1) continue;
            const auto ahead = ((edges[j].place - place) % common + common) % common;
            auto rest = [&](ExprId value) {
                return model.add(time, Binary{Binary::Remainder, value, number(common)});
            };
            const auto moved =
                model.add(time, Binary{Binary::Add, waits.at(clock), number(ahead)});
            assume(pair(Binary::Equal, rest(moved), rest(waits.at(edges[j].clock))));
        }
    }
    model.sharesTerms = true;
    return waits;
}
} // namespace

void addHelpers(Model &model) { Builder(model, {}).build(); }

void separateClocks(Model &model) {
    if (model.looksAtEverySample()) return;
    const bool several = model.hasSeveralClocks();
    std::vector<ExprId> ticks;
    for (const auto &clock : model.clocks) {
        if (!clock.sources.empty()) {
            auto any = ticks.at(clock.sources.front());
            for (auto source : clock.sources | std::views::drop(1))
                any = model.add(bit, Binary{Binary::Or, any, ticks.at(source)});
            ticks.push_back(any);
        } else if (clock.gate) {
            const auto [input, enable] = *clock.gate;
            ticks.push_back(several ? model.add(bit, Binary{Binary::And, ticks[input], enable})
                                    : enable);
        } else if (several) {
            model.inputs.emplace(clock.tick(), bit);
            ticks.push_back(clock.now ? *clock.now : model.add(bit, true));
            model.expressions.at(ticks.back()).value = clock.tick();
        } else {
            ticks.push_back(model.add(bit, true));
        }
    }
    if (!several) {
        Builder(model, ticks).build();
        return;
    }
    auto limit = [&](Update &update) {
        update.guard = model.add(bit, Binary{Binary::And, ticks[update.clock], update.guard});
    };
    std::ranges::for_each(model.updates, limit);
    for (auto &[name, memory] : model.memories)
        for (auto &write : memory.writes)
            limit(write.update);
    Builder(model, ticks).build();
    // Nothing happens at a sample without an edge. This assumption has no label.
    auto some = ticks.front();
    for (std::size_t i = 1; i < ticks.size(); ++i)
        if (model.clocks[i].isInput()) some = model.add(bit, Binary{Binary::Or, some, ticks[i]});
    model.properties.push_back({Property::Assume, "", {}, {{0, some}}});
    const auto waits = addWaits(model, ticks);
    // The two edges of a clock follow each other in turn. Its level at the start is open.
    for (std::size_t i = 0; i + 1 < ticks.size() && model.clocks[i + 1].isInput(); ++i) {
        // With periods the times already tell which edge is next.
        const auto &name = model.clocks[i].name;
        if (model.clocks[i].other != i + 1 ||
            (waits.contains(i) && !model.levelsOfClocks.contains(name)))
            continue;
        const auto rises = ticks[i], falls = ticks[i + 1];
        model.states.emplace(name, bit);
        model.levelsOfClocks.insert(name);
        const auto high = model.add(bit, name), low = model.add(bit, Unary{Unary::Not, high});
        model.updates.push_back({name, model.add(bit, Binary{Binary::Or, rises, falls}), rises, 0});
        if (waits.contains(i)) {
            const auto next = model.add(bit, Binary{Binary::Less, waits.at(i + 1), waits.at(i)});
            model.properties.push_back({Property::Assume, "", {},
                                        {{0, model.add(bit, Binary{Binary::Equal, high, next})}}});
            continue;
        }
        for (const auto &[tick, level] : {std::pair{rises, low}, {falls, high}}) {
            const auto stays = model.add(bit, Unary{Unary::Not, tick});
            model.properties.push_back({Property::Assume, "", {}, {{0, model.add(bit,
                                       Binary{Binary::Or, stays, level})}}});
        }
    }
}
} // namespace native
