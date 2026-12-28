// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "relations.hpp"
#include "encoding.hpp"
#include "watchdog.hpp"
#include <algorithm>
#include <array>
#include <random>
#include <ranges>
#include <unordered_set>

namespace native {
namespace {
constexpr BitType boolean{1, false};

struct Interrupted {
    Stop stop;
};

// A register or memory word of at most 64 bits and its value in each sample.
struct Column {
    std::string name;
    BitType type;
    std::vector<std::uint64_t> values;

    bool isWord() const { return name.ends_with(']'); }
};
// Words of a memory by index, as positions in the list of columns.
using Words = std::map<std::uint64_t, std::size_t>;
struct Memory {
    std::string name;
    Words words;

    // Only then the text can select a word by a register.
    bool isWhole() const { return words.size() > 1 && words.rbegin()->first == words.size() - 1; }
};

std::uint64_t maskOf(unsigned width) { return width == 64 ? ~0ull : (1ull << width) - 1; }

// Queries over one step share these formulas.
class Steps {
    z3::context ctx;
    Encoder encoder;
    Watchdog watchdog;

  public:
    Steps(const Model &model, const Cone &cone, const Budget &budget)
        : encoder(model, ctx, &cone), watchdog(ctx, budget) {}
    z3::context &context() { return ctx; }
    const Encoder &encode() const { return encoder; }
    z3::solver solver() { return z3::solver(ctx, "QF_FD"); }

    bool satisfiable(z3::solver &solver, const z3::expr_vector &assumptions) {
        if (auto stop = watchdog.fired()) throw Interrupted{*stop};
        watchdog.begin();
        auto answer = solver.check(assumptions);
        watchdog.end();
        if (answer == z3::unknown) throw Interrupted{watchdog.fired().value_or(Stop::Unknown)};
        return answer == z3::sat;
    }
    std::optional<Stop> stopped() const { return watchdog.fired(); }
};

// Random legal paths from initial states. They need not be typical: a wrong
// guess that they allow is only a loss of time.
class Walks {
    // Fewer paths for a design with many state bits, which make each step slower.
    static constexpr std::size_t walks = 24, length = 32, bitSamples = 400'000;

  public:
    // With more state bits than this even two paths take too long.
    static constexpr std::size_t mostBits = 50'000;

  private:
    Steps &steps;
    std::vector<Column> &columns;
    z3::expr_vector now, next, choices;
    // The input behind each bit in choices, and its chance to be 1 in 64ths.
    std::vector<std::string> inputs;
    std::map<std::string, unsigned> chances;
    std::mt19937_64 random{1};
    unsigned names = 0;

    // Name each bit of a term, because assumptions have to be literals.
    void split(z3::solver &solver, const z3::expr &term, z3::expr_vector &bits) {
        const unsigned width = term.is_bool() ? 1 : term.get_sort().bv_size();
        for (unsigned i = 0; i < width; ++i) {
            auto bit = steps.context().bool_const(("bit!" + std::to_string(names++)).c_str());
            solver.add(bit == (term.is_bool() ? term : term.extract(i, i) == 1));
            bits.push_back(bit);
        }
    }

    // Prefer random values. Give up those that the assumptions do not allow.
    bool choose(z3::solver &solver, const z3::expr_vector &fixed, const z3::expr_vector &free,
                bool biased) {
        auto &ctx = steps.context();
        std::vector<std::pair<z3::expr, bool>> wanted;
        for (unsigned i = 0; i < free.size(); ++i) {
            const auto chance = biased ? chances.at(inputs[i]) : 32;
            wanted.emplace_back(random() % 64 < chance ? free[i] : !free[i], true);
        }
        for (int round = 0; round < 8; ++round) {
            z3::expr_vector assumptions(ctx);
            for (unsigned i = 0; i < fixed.size(); ++i)
                assumptions.push_back(fixed[i]);
            if (round < 7)
                for (const auto &[literal, keep] : wanted)
                    if (keep) assumptions.push_back(literal);
            if (steps.satisfiable(solver, assumptions)) return true;
            std::unordered_set<unsigned> conflict;
            for (const auto &term : solver.unsat_core())
                conflict.insert(term.id());
            for (auto &[literal, keep] : wanted)
                keep = keep && !conflict.contains(literal.id());
        }
        return false;
    }

    void read(const z3::model &model, int t) {
        for (auto &column : columns) {
            auto value = model.eval(steps.encode().value(column.name, t), true);
            column.values.push_back(value.is_bool() ? value.is_true() : value.get_numeral_uint64());
        }
    }

  public:
    std::vector<bool> first; // For each sample, whether it is the first of a path.

    Walks(const Model &model, Steps &steps, std::vector<Column> &columns)
        : steps(steps), columns(columns), now(steps.context()), next(steps.context()),
          choices(steps.context()) {
        auto &ctx = steps.context();
        const auto &encoder = steps.encode();
        auto initial = steps.solver(), step = steps.solver();
        initial.add(formula(ctx, [&](auto &s) {
            encoder.initialize(s);
            encoder.assume(s, 0);
        }));
        auto legal = formula(ctx, [&](auto &s) {
            encoder.startAnywhere(s);
            encoder.assume(s, 0);
            encoder.transition(s, 0);
        });
        step.add(legal);
        std::unordered_set<std::string> registers;
        z3::expr_vector start(ctx);
        for (const auto &[name, type] : encoder.allRegisters()) {
            split(step, encoder.value(name, 0), now);
            split(step, encoder.value(name, 1), next);
            split(initial, encoder.value(name, 0), start);
            for (int t : {0, 1})
                registers.insert(encoder.value(name, t).decl().name().str());
        }
        for (const auto &term : constantsOf(legal)) {
            const auto name = term.decl().name().str();
            if (registers.contains(name)) continue;
            split(step, term, choices);
            inputs.resize(choices.size(), name.substr(0, name.rfind('@')));
        }

        const auto paths = std::clamp<std::size_t>(bitSamples / (length * now.size()), 2, walks);
        for (std::size_t walk = 0; walk < paths; ++walk) {
            // Some registers need an input to stay the same for many samples. A reset
            // would often undo what a path has reached.
            for (const auto &input : inputs) {
                auto type = model.inputs.find(input);
                const bool scalar = type != model.inputs.end() && type->second.width == 1;
                chances[input] = scalar ? std::array{4u, 32u, 60u}[random() % 3] : 32;
            }
            for (const auto &reset : model.resets)
                for (const auto &source : reset.sources)
                    if (model.inputs.contains(source.signal)) {
                        chances[source.signal] = source.level ? 1 : 63;
                        chances[source.signal + "!pulse"] = 1;
                        for (int moment = 1; moment < encoder.pulseMoments(); ++moment)
                            chances[source.signal + "!pulse" + std::to_string(moment)] = 1;
                    }
            z3::expr_vector none(ctx);
            if (!choose(initial, none, start, false)) return;
            auto sample = initial.get_model();
            read(sample, 0);
            first.push_back(true);
            z3::expr_vector state(ctx);
            for (unsigned i = 0; i < start.size(); ++i)
                state.push_back(sample.eval(start[i], true).is_true() ? now[i] : !now[i]);
            for (std::size_t t = 1; t < length && choose(step, state, choices, true); ++t) {
                auto moved = step.get_model();
                read(moved, 1);
                first.push_back(false);
                state = z3::expr_vector(ctx);
                for (unsigned i = 0; i < next.size(); ++i)
                    state.push_back(moved.eval(next[i], true).is_true() ? now[i] : !now[i]);
            }
        }
    }
};

// Collect relations of a few fixed forms that hold in all samples.
class Guesses {
    static constexpr std::size_t most = 4000, support = 6;
    Model &model;
    const std::vector<Column> &columns;
    std::vector<Memory> memories;

    // Samples in which a one-bit register has a value, or all samples.
    struct Guard {
        std::optional<std::size_t> column;
        bool value = true;
        std::vector<std::size_t> samples;
    };

    ExprId reference(const Column &column) { return model.add(column.type, column.name); }
    ExprId number(unsigned width, std::uint64_t value) {
        return width == 1 ? model.add(boolean, value != 0)
                          : model.add({width, false}, Literal{std::to_string(value)});
    }
    ExprId binary(Binary::Op op, ExprId left, ExprId right, unsigned width = 1) {
        return model.add({width, false}, Binary{op, left, right});
    }
    static std::string text(unsigned width, std::uint64_t value) {
        return std::to_string(width) + "'d" + std::to_string(value);
    }

    // The low bits of a register, with its declared indices.
    std::pair<ExprId, std::string> low(const Column &column, unsigned width) {
        const auto &type = column.type;
        if (type.width == width) return {reference(column), column.name};
        const auto value = model.add({width, false}, Select{reference(column), 0});
        // A range would select elements of the first of several dimensions.
        if (model.shapes.contains(column.name))
            return {value, std::to_string(width) + "'(" + column.name + ")"};
        const int last = static_cast<int>(width) - 1;
        const int left = type.right + (type.left < type.right ? -last : last);
        return {value,
                column.name + "[" + std::to_string(left) + ":" + std::to_string(type.right) + "]"};
    }

    void add(const Guard &guard, ExprId test, std::string statement) {
        if (guard.column) {
            const auto &bit = columns[*guard.column];
            auto off = reference(bit);
            if (guard.value) off = model.add(boolean, Unary{Unary::Not, off});
            test = binary(Binary::Or, off, test);
            statement = (guard.value ? "!" : "") + bit.name + " || " + statement;
        }
        found.push_back({test, std::move(statement)});
    }

    // For each guard and pair of registers, whether their difference is constant.
    using Pairs = std::unordered_set<std::uint64_t>;
    static std::uint64_t key(std::size_t a, std::size_t b) { return a << 32 | b; }

    void constants(const Guard &guard, std::vector<bool> &known) {
        for (std::size_t i = 0; i < columns.size(); ++i) {
            const auto &[name, type, values] = columns[i];
            if (known[i] || type.width == 1) continue;
            const auto value = values[guard.samples.front()];
            if (!std::ranges::all_of(guard.samples, [&](auto s) { return values[s] == value; }))
                continue;
            known[i] = true;
            add(guard, binary(Binary::Equal, reference(columns[i]), number(type.width, value)),
                name + " == " + text(type.width, value));
        }
    }

    void differences(const Guard &guard, const std::vector<bool> &constant, Pairs &related) {
        for (std::size_t i = 0; i < columns.size(); ++i)
            for (std::size_t j = i + 1; j < columns.size() && found.size() < most; ++j) {
                const auto &a = columns[i], &b = columns[j];
                const auto width = a.type.width;
                if (width != b.type.width || constant[i] || constant[j] ||
                    related.contains(key(i, j)) || (width == 1 && guard.column))
                    continue;
                const auto mask = maskOf(width);
                const auto s0 = guard.samples.front();
                const auto offset = (a.values[s0] - b.values[s0]) & mask;
                if (!std::ranges::all_of(guard.samples, [&](auto s) {
                        return ((a.values[s] - b.values[s]) & mask) == offset;
                    }))
                    continue;
                related.insert(key(i, j));
                auto left = reference(a), right = reference(b);
                if (width == 1 || offset == 0) {
                    const auto op = offset ? Binary::NotEqual : Binary::Equal;
                    add(guard, binary(op, left, right),
                        a.name + (offset ? " != " : " == ") + b.name);
                    continue;
                }
                add(guard,
                    binary(Binary::Equal, left,
                           binary(Binary::Add, right, number(width, offset), width)),
                    a.name + " == " + b.name + " + " + text(width, offset));
            }
    }

    void sums(const Guard &all, const std::vector<bool> &constant) {
        for (std::size_t i = 0; i < columns.size(); ++i)
            for (std::size_t j = i + 1; j < columns.size() && found.size() < most; ++j) {
                const auto &a = columns[i], &b = columns[j];
                const auto width = a.type.width;
                if (width != b.type.width || width == 1 || constant[i] || constant[j]) continue;
                const auto mask = maskOf(width);
                const auto s0 = all.samples.front();
                const auto total = (a.values[s0] + b.values[s0]) & mask;
                if (!std::ranges::all_of(all.samples, [&](auto s) {
                        return ((a.values[s] + b.values[s]) & mask) == total;
                    }))
                    continue;
                add(all,
                    binary(Binary::Equal,
                           binary(Binary::Add, reference(a), reference(b), width),
                           number(width, total)),
                    a.name + " + " + b.name + " == " + text(width, total));
            }
    }

    void bounds(const Guard &all, const std::vector<bool> &constant) {
        for (std::size_t i = 0; i < columns.size(); ++i) {
            const auto &[name, type, values] = columns[i];
            std::uint64_t top = 0;
            for (auto s : all.samples)
                top = std::max(top, values[s]);
            if (type.width == 1 || constant[i] || top == maskOf(type.width)) continue;
            add(all, binary(Binary::LessEqual, reference(columns[i]), number(type.width, top)),
                name + " <= " + text(type.width, top));
        }
    }

    // A counter that equals the distance of two pointers, and entries in between.
    void distances(const std::vector<Guard> &guards, const std::vector<bool> &constant,
                   const Pairs &related) {
        const auto &all = guards.front();
        for (std::size_t i = 0; i < columns.size(); ++i)
            for (std::size_t j = 0; j < columns.size(); ++j) {
                const auto &a = columns[i], &b = columns[j];
                const auto width = a.type.width;
                if (i == j || width != b.type.width || width == 1 || constant[i] || constant[j] ||
                    a.isWord() || b.isWord() ||
                    related.contains(key(std::min(i, j), std::max(i, j))))
                    continue;
                const auto mask = maskOf(width);
                for (std::size_t n = 0; n < columns.size() && found.size() < most; ++n) {
                    const auto &count = columns[n];
                    if (n == i || n == j || constant[n] || count.isWord() ||
                        count.type.width < width || count.type.width > width + 1 ||
                        !std::ranges::all_of(all.samples, [&](auto s) {
                            return ((a.values[s] - b.values[s] - count.values[s]) & mask) == 0;
                        }))
                        continue;
                    auto [value, name] = low(count, width);
                    add(all,
                        binary(Binary::Equal, value,
                               binary(Binary::Subtract, reference(a), reference(b), width)),
                        name + " == " + a.name + " - " + b.name);
                    if (!count.type.isSigned) between(guards, j, n, constant);
                }
            }
    }

    void between(const std::vector<Guard> &guards, std::size_t base, std::size_t n,
                 const std::vector<bool> &constant) {
        const auto &b = columns[base], &count = columns[n];
        const auto width = b.type.width;
        const auto mask = maskOf(width);
        for (std::size_t i = 0; i < columns.size(); ++i) {
            const auto &entry = columns[i];
            if (i == base || i == n || entry.type.width != width || constant[i] || entry.isWord())
                continue;
            for (const auto &guard : guards) {
                if (!std::ranges::all_of(guard.samples, [&](auto s) {
                        return ((entry.values[s] - b.values[s]) & mask) < count.values[s];
                    }))
                    continue;
                auto distance = binary(Binary::Subtract, reference(entry), reference(b), width);
                if (count.type.width != width)
                    distance = model.add({count.type.width, false},
                                         Unary{Unary::Convert, distance});
                add(guard, binary(Binary::Less, distance, reference(count)),
                    std::to_string(width) + "'(" + entry.name + " - " + b.name + ") < " +
                        count.name);
            }
        }
    }

    // The word that one register selects equals another register.
    void contents(const std::vector<Guard> &guards) {
        for (const auto &memory : memories)
            for (const auto &index : columns)
                for (const auto &value : columns) {
                    const auto &word = columns[memory.words.begin()->second];
                    // The text reads a negative index as an address outside the memory.
                    if (value.type.width != word.type.width || index.type.isSigned ||
                        value.isWord() || index.isWord() || &index == &value)
                        continue;
                    const auto top = maskOf(index.type.width);
                    if (memory.isWhole()) {
                        const auto last = memory.words.rbegin()->first;
                        if (top < last) continue;
                        const auto outside =
                            last < top ? index.name + " > " + text(index.type.width, last) + " || "
                                       : "";
                        contents(guards, memory.words, index, value,
                                 outside + memory.name + "[" + index.name + "] == " + value.name);
                        continue;
                    }
                    // The search covers only some words. Relate each of them alone.
                    for (const auto &[i, column] : memory.words)
                        if (i <= top && std::ranges::contains(index.values, i))
                            contents(guards, {{i, column}}, index, value,
                                     index.name + " != " + text(index.type.width, i) + " || " +
                                         columns[column].name + " == " + value.name);
                }
    }

    void contents(const std::vector<Guard> &guards, const Words &words, const Column &index,
                  const Column &value, const std::string &statement) {
        for (const auto &guard : guards)
            if (found.size() < most && std::ranges::all_of(guard.samples, [&](auto s) {
                    auto it = words.find(index.values[s]);
                    return it == words.end() || columns[it->second].values[s] == value.values[s];
                }))
                add(guard, selected(words, index, value), statement);
    }

    ExprId selected(const Words &words, const Column &index, const Column &value) {
        auto all = model.add(boolean, true);
        for (const auto &[i, column] : words) {
            auto other = binary(Binary::NotEqual, reference(index), number(index.type.width, i));
            auto same = binary(Binary::Equal, reference(columns[column]), reference(value));
            all = binary(Binary::And, all, binary(Binary::Or, other, same));
        }
        return all;
    }

    // Names that end in an index. Not all of them are memories, but a relation about one
    // of them is then still valid.
    void findMemories() {
        std::map<std::string, Memory> byName;
        for (std::size_t i = 0; i < columns.size(); ++i) {
            const auto &name = columns[i].name;
            const auto open = name.rfind('[');
            if (!columns[i].isWord() || open == std::string::npos || name[open + 1] == '-')
                continue;
            auto &memory = byName[name.substr(0, open)];
            memory.name = name.substr(0, open);
            memory.words.emplace(std::stoull(name.substr(open + 1)), i);
        }
        for (auto &[name, memory] : byName)
            memories.push_back(std::move(memory));
    }

  public:
    std::vector<Relation> found;
    // One-bit registers that differ only in the first sample of a path.
    std::vector<Relation> starting;

    Guesses(Model &model, const std::vector<Column> &columns, const std::vector<bool> &first)
        : model(model), columns(columns) {
        for (const auto &column : columns) {
            if (column.type.width != 1) continue;
            const bool start = column.values.front();
            bool only = true;
            for (std::size_t s = 0; s < first.size() && only; ++s)
                only = (column.values[s] == start) == first[s];
            if (!only) continue;
            auto test = reference(column);
            if (!start) test = model.add(boolean, Unary{Unary::Not, test});
            starting.push_back({test, (start ? "" : "!") + column.name});
        }
        // Registers without an initial value can have any value in the first sample.
        std::vector<Guard> guards(1);
        const bool skip = !starting.empty() && std::ranges::count(first, false) > 0;
        for (std::size_t s = 0; s < first.size(); ++s)
            if (!skip || !first[s]) guards.front().samples.push_back(s);
        const auto total = guards.front().samples.size();
        for (std::size_t i = 0; i < columns.size(); ++i) {
            if (columns[i].type.width != 1) continue;
            for (bool value : {true, false}) {
                Guard guard{i, value, {}};
                for (auto s : guards.front().samples)
                    if (columns[i].values[s] == value) guard.samples.push_back(s);
                if (guard.samples.size() >= support && guard.samples.size() < total)
                    guards.push_back(std::move(guard));
            }
        }
        findMemories();

        std::vector<bool> constant(columns.size());
        Pairs related;
        constants(guards.front(), constant);
        differences(guards.front(), constant, related);
        const auto always = constant;
        const auto together = related;
        sums(guards.front(), always);
        bounds(guards.front(), always);
        distances(guards, always, related);
        contents(guards);
        for (const auto &guard : guards | std::views::drop(1)) {
            constant = always;
            related = together;
            constants(guard, constant);
            differences(guard, constant, related);
        }
    }

    // Allow anything in the first sample as well.
    Relation later(const Relation &start, const Relation &relation) {
        return {binary(Binary::Or, start.test, relation.test), start.text + " || " + relation.text};
    }
};

// Drop relations until the rest holds initially and after every legal step.
std::vector<Relation> inductive(Steps &steps, Guesses &guesses) {
    auto &ctx = steps.context();
    const auto &encoder = steps.encode();
    auto selector = [&](const char *kind, std::size_t i) {
        return ctx.bool_const((kind + ("!" + std::to_string(i))).c_str());
    };
    auto initial = steps.solver();
    initial.add(formula(ctx, [&](auto &s) { encoder.initialize(s); }));
    std::vector<Relation> alive;
    auto starts = [&](const Relation &relation) {
        initial.push();
        initial.add(!encoder.eval(relation.test, 0));
        const bool violated = steps.satisfiable(initial, z3::expr_vector(ctx));
        initial.pop();
        return !violated;
    };
    for (const auto &relation : guesses.found) {
        if (starts(relation)) {
            alive.push_back(relation);
            continue;
        }
        for (const auto &start : guesses.starting)
            if (auto weaker = guesses.later(start, relation); starts(weaker)) {
                alive.push_back(weaker);
                break;
            }
    }

    auto closure = steps.solver();
    closure.add(formula(ctx, [&](auto &s) {
        encoder.startAnywhere(s);
        encoder.assume(s, 0);
        encoder.transition(s, 0);
    }));
    std::vector<std::size_t> kept;
    std::vector<z3::expr> after;
    for (std::size_t i = 0; i < alive.size(); ++i) {
        kept.push_back(i);
        after.push_back(encoder.eval(alive[i].test, 1));
        closure.add(z3::implies(selector("holds", i), encoder.eval(alive[i].test, 0)));
        closure.add(z3::implies(selector("fails", i), !after[i]));
    }
    for (std::size_t round = 0; !kept.empty(); ++round) {
        z3::expr_vector assumptions(ctx), failures(ctx);
        for (auto i : kept) {
            assumptions.push_back(selector("holds", i));
            failures.push_back(selector("fails", i));
        }
        const auto any = selector("round", round);
        closure.add(z3::implies(any, z3::mk_or(failures)));
        assumptions.push_back(any);
        if (!steps.satisfiable(closure, assumptions)) break;
        auto model = closure.get_model();
        std::erase_if(kept, [&](auto i) { return !model.eval(after[i], true).is_true(); });
        closure.add(!any);
    }
    std::vector<Relation> result;
    for (auto i : kept)
        result.push_back(std::move(alive[i]));
    return result;
}
} // namespace

std::vector<std::vector<Relation>> findRelations(Model &model, const std::vector<GoalGroup> &groups,
                                                 const Budget &budget) {
    std::vector<std::vector<Relation>> found(groups.size());
    Cone all;
    for (const auto &group : groups) {
        all.signals.insert(group.cone.signals.begin(), group.cone.signals.end());
        all.assumptions.insert(group.cone.assumptions.begin(), group.cone.assumptions.end());
    }
    std::vector<Column> columns;
    for (const auto &[name, type] : model.states)
        // Nothing that holds only while a value can be X helps a proof.
        if (type.width <= 64 && all.signals.contains(name) && !model.flagsOfX.contains(name))
            columns.push_back({name, type, {}});
    std::size_t bits = 0;
    for (const auto &[name, type] : model.states)
        if (all.signals.contains(name)) bits += type.width;
    if (columns.empty() || bits > Walks::mostBits) return found;
    Budget share = budget;
    share.started = Budget::Clock::now();
    share.totalSeconds = 10;
    if (budget.totalSeconds) {
        // Leave most of the remaining time to the search.
        const std::chrono::duration<double> used = share.started - budget.started;
        const double quarter = (*budget.totalSeconds - used.count()) / 4;
        share.totalSeconds = static_cast<unsigned>(std::clamp(quarter, 1.0, 10.0));
    }
    // Paths through all groups cost little more than those through one of them.
    std::vector<bool> first;
    auto attempt = [&](const Cone &cone, auto work) {
        Steps steps(model, cone, share);
        try {
            work(steps);
        } catch (const Interrupted &) {
            return false;
        } catch (const z3::exception &) {
            if (!steps.stopped()) throw;
            return false;
        }
        return true;
    };
    if (!attempt(all, [&](Steps &steps) { first = Walks(model, steps, columns).first; }) ||
        first.empty())
        return found;
    for (std::size_t i = 0; i < groups.size(); ++i) {
        std::vector<Column> inside;
        for (const auto &column : columns)
            if (groups[i].cone.signals.contains(column.name)) inside.push_back(column);
        if (!inside.empty() && !attempt(groups[i].cone, [&](Steps &steps) {
                Guesses guesses(model, inside, first);
                found[i] = inductive(steps, guesses);
            }))
            break;
    }
    return found;
}
} // namespace native
