// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "cycles.hpp"
#include <algorithm>
#include <ranges>
#include <stdexcept>
#include <tuple>

namespace native {
namespace {
struct Uses {
    bool unknown = false, early = false;
    std::size_t reads = 0;
    std::set<std::string> inputs, states, wires;
};

Uses walk(const Model &model, ExprId root) {
    const auto &definitions = model.definitions;
    const auto &expressions = model.expressions;
    Uses uses;
    std::vector<bool> seen(expressions.size());
    // The value at an earlier sample can depend on itself.
    std::vector<ExprId> earlier;
    auto visit = [&](auto &self, ExprId id) -> void {
        // While the design is read, wires can still depend on themselves.
        if (seen.at(id)) return;
        seen[id] = true;
        const auto &value = expressions.at(id).value;
        if (auto name = std::get_if<std::string>(&value)) {
            ++uses.reads;
            if (auto it = definitions.find(*name); it != definitions.end()) {
                uses.wires.insert(*name);
                self(self, it->second);
            } else if (model.inputs.contains(*name))
                uses.inputs.insert(*name);
            else
                uses.states.insert(*name);
        } else if (std::holds_alternative<Unknown>(value)) {
            ++uses.reads;
            uses.unknown = true;
        } else if (auto access = std::get_if<Access>(&value)) {
            ++uses.reads;
            uses.states.insert(access->memory);
        }
        if (std::holds_alternative<Early>(value)) {
            // It is not a constant, even if both of its values are.
            ++uses.reads;
            uses.early = true;
        }
        if (auto since = std::get_if<Since>(&value); since && since->back)
            earlier.push_back(since->operand);
        else
            eachOperand(expressions.at(id), [&](ExprId operand) { self(self, operand); });
    };
    visit(visit, root);
    while (!earlier.empty()) {
        const auto id = earlier.back();
        earlier.pop_back();
        visit(visit, id);
    }
    return uses;
}
} // namespace

namespace {
std::vector<Property> checksOf(const Model &model) {
    auto checks = model.properties;
    for (const auto &ending : model.endings)
        if (ending.reached) checks.push_back(*ending.reached);
    return checks;
}
} // namespace

std::vector<bool> Model::needed() const { return needed(checksOf(*this), true); }

std::vector<ExprId> Model::neededBits(const std::vector<ExprId> &signals) const {
    return neededBits(roots(checksOf(*this), true), signals);
}

std::string Model::onlyNeededBy(ExprId id) const {
    if (needed({}, true).at(id)) return {};
    for (const auto &p : properties)
        if (needed({&p, 1}, false).at(id)) return p.id;
    return {};
}

std::string Model::onlyNeededBits(const std::vector<ExprId> &signals) const {
    if (!neededBits(roots({}, true), signals).empty()) return {};
    for (const auto &p : properties)
        if (!neededBits(roots({&p, 1}, false), signals).empty()) return p.id;
    return {};
}

std::vector<bool> Model::needed(std::span<const Property> checks, bool design) const {
    auto [all, moments] = roots(checks, design);
    all.insert(all.end(), moments.begin(), moments.end());
    return readBy(std::move(all));
}

std::vector<ExprId> Model::neededBits(const Roots &roots,
                                      const std::vector<ExprId> &signals) const {
    const auto always = readBy(roots.moments);
    const auto sampled = bitsReadBy(*this, roots.values, signals);
    std::vector<ExprId> result;
    for (std::size_t i = 0; i < signals.size(); ++i)
        if (always.at(signals[i]) || sampled[i]) result.push_back(signals[i]);
    return result;
}

Model::Roots Model::roots(std::span<const Property> checks, bool design) const {
    Roots result;
    auto need = [&](ExprId id) { result.values.push_back(id); };
    auto needAlways = [&](ExprId id) { result.moments.push_back(id); };
    auto written = [&](const Update &update) {
        need(update.guard);
        need(update.rhs);
        if (update.index) need(update.index->selector);
        for (const auto &index : update.word)
            if (auto id = std::get_if<ExprId>(&index)) need(*id);
    };
    if (design) {
        std::ranges::for_each(updates, written);
        std::set<std::string> signals;
        for (const auto &reset : resets) {
            std::ranges::for_each(reset.updates, written);
            needAlways(reset.signal);
            for (const auto &source : reset.sources)
                signals.insert(source.signal);
        }
        for (ExprId id = 0; id < expressions.size(); ++id)
            if (auto name = std::get_if<std::string>(&expressions[id].value))
                if (signals.contains(*name)) needAlways(id);
        for (const auto &[name, id] : initial)
            need(id);
        for (const auto &clock : clocks)
            if (clock.gate) needAlways(clock.gate->enable);
    }
    for (const auto &p : checks) {
        if (p.disable) needAlways(*p.disable);
        for (auto attempt : p.attempts())
            for (const auto *sequence : {&attempt->lhs, &attempt->rhs})
                for (const auto &step : *sequence)
                    need(step.test);
    }
    // If any of this reads an inout port, the report shows which bits the design drives.
    std::set<std::string> ports;
    for (const auto &[name, port] : inouts)
        if (port.driven) ports.insert(port.outside);
    if (ports.empty()) return result;
    auto all = result.values;
    all.insert(all.end(), result.moments.begin(), result.moments.end());
    const auto read = readBy(std::move(all));
    std::set<std::string> known;
    for (ExprId id = 0; id < expressions.size(); ++id)
        if (auto name = std::get_if<std::string>(&expressions[id].value);
            name && read[id] && ports.contains(*name))
            known.insert(*name);
    for (const auto &[name, port] : inouts)
        if (port.driven && known.contains(port.outside)) need(*port.driven);
    return result;
}

std::vector<bool> Model::readBy(std::vector<ExprId> open) const {
    std::vector<bool> result(expressions.size());
    for (auto id : open)
        result.at(id) = true;
    auto need = [&](ExprId id) {
        if (!result.at(id)) open.push_back(id);
        result[id] = true;
    };
    while (!open.empty()) {
        const auto &expr = expressions[open.back()];
        open.pop_back();
        if (auto name = std::get_if<std::string>(&expr.value))
            if (auto it = definitions.find(*name); it != definitions.end()) need(it->second);
        eachOperand(expr, need);
    }
    return result;
}

std::optional<Access> Model::largeWord(std::string_view name) const {
    Access result;
    while (name.ends_with(']')) {
        const auto open = name.rfind('[');
        result.indices.insert(result.indices.begin(),
                              std::stoi(std::string(name.substr(open + 1))));
        name = name.substr(0, open);
        result.memory = name;
        if (auto it = large.find(result.memory);
            it != large.end() && it->second.ranges.size() == result.indices.size())
            return result;
    }
    return std::nullopt;
}

// The registers without a first value start as X, and so does what an index outside the range or
// an X literal gives. Follow them forward to everything that reads them.
Uncertain::Uncertain(const Model &m, const std::vector<Comparison> &comparisons) : model(m) {
    for (const auto &one : comparisons)
        known.emplace(one.result, nullptr);
    std::vector<std::vector<ExprId>> readers(model.expressions.size());
    std::map<std::string, std::vector<ExprId>, std::less<>> named;
    for (ExprId id = 0; id < model.expressions.size(); ++id) {
        const auto &expr = model.expressions[id];
        eachOperand(expr, [&](ExprId operand) { readers[operand].push_back(id); });
        if (auto name = std::get_if<std::string>(&expr.value)) named[*name].push_back(id);
        if (auto access = std::get_if<Access>(&expr.value)) named[access->memory].push_back(id);
    }
    // What each expression gives a value to.
    std::map<ExprId, std::vector<std::string>> wires, states;
    for (const auto &[name, id] : model.definitions)
        wires[id].push_back(name);
    auto writes = [&](const Update &update) {
        states[update.guard].push_back(update.state);
        states[update.rhs].push_back(update.state);
        if (update.index) states[update.index->selector].push_back(update.state);
        for (const auto &index : update.word)
            if (auto id = std::get_if<ExprId>(&index)) states[*id].push_back(update.state);
    };
    std::ranges::for_each(model.updates, writes);
    // A reset can be X as well as its values.
    std::multimap<std::string, std::string> resets;
    for (const auto &reset : model.resets) {
        std::ranges::for_each(reset.updates, writes);
        for (const auto &source : reset.sources)
            for (const auto &update : reset.updates)
                resets.emplace(source.signal, update.state);
    }

    std::vector<ExprId> open;
    auto mark = [&](ExprId id, const std::string *why) {
        if (known.try_emplace(id, why).second) open.push_back(id);
    };
    std::vector<std::string> changed;
    auto lose = [&](const std::string &name, const std::string &why) {
        if (registers.try_emplace(name, why).second) changed.push_back(name);
    };
    for (const auto &[name, type] : model.states)
        if (!model.startsKnown(name) && !model.definitions.contains(name) &&
            name != model.balanced && !model.stable.contains(name) &&
            !model.levelsOfClocks.contains(name) && !model.openGates.contains(name))
            lose(name, name + " has no first value");
    for (const auto &[name, memory] : model.large)
        if (!memory.initial) lose(name, name + " has no first value");
    for (ExprId id = 0; id < model.expressions.size(); ++id)
        if (auto unknown = std::get_if<Unknown>(&model.expressions[id].value))
            if (const auto why = cause(unknown->read)) mark(id, why);
    while (!open.empty() || !changed.empty()) {
        if (!changed.empty()) {
            const auto name = std::move(changed.back());
            changed.pop_back();
            const auto &why = registers.at(name);
            for (auto id : named[name])
                mark(id, &why);
            const auto [first, last] = resets.equal_range(name);
            for (const auto &reset : std::ranges::subrange(first, last))
                lose(reset.second, why);
            continue;
        }
        const auto id = open.back();
        open.pop_back();
        const auto why = known.at(id);
        for (auto reader : readers[id])
            mark(reader, why);
        if (auto it = wires.find(id); it != wires.end())
            for (const auto &name : it->second)
                for (auto reader : named[name])
                    mark(reader, why);
        if (auto it = states.find(id); it != states.end())
            for (const auto &name : it->second)
                lose(name, *why);
    }
    // Everything else that the design reads has a value.
    for (ExprId id = 0; id < model.expressions.size(); ++id)
        known.try_emplace(id, nullptr);
}

const std::string *Uncertain::cause(std::size_t read) {
    while (reads.size() <= read) {
        const auto &one = model.outsideReads.at(reads.size());
        // The order of two processes, of a process and a wire or of two clocks is open, but each
        // gives a value, and so does a C function.
        const bool isKnown = !one.processes.empty() || !one.late.empty() || !one.glitch.empty() ||
                             (!one.call.empty() && !one.canBeX);
        reads.push_back(isKnown                ? ""
                        : !one.call.empty()    ? one.function + " can return an X at " + one.call
                        : !one.holding.empty() ? "a latch can hold an X in " + one.holding
                        : !one.floating.empty() ? "nothing may drive the net " + one.floating
                        : !one.conflict.empty()
                            ? "two drivers can have different values on the net " + one.conflict
                        : one.memory.empty()   ? "there is an X at " + one.literal + one.start + one.comparison
                                               : "an index can lie outside " + one.memory);
    }
    return reads[read].empty() ? nullptr : &reads[read];
}

const std::string *Uncertain::reason(ExprId id) {
    if (auto it = known.find(id); it != known.end()) return it->second;
    const auto &expr = model.expressions.at(id);
    const std::string *result = nullptr;
    auto look = [&](const std::string &name) {
        if (auto it = registers.find(name); it != registers.end()) result = &it->second;
    };
    if (auto name = std::get_if<std::string>(&expr.value)) {
        auto wire = model.definitions.find(*name);
        if (wire != model.definitions.end()) result = reason(wire->second);
        else look(*name);
    }
    if (auto access = std::get_if<Access>(&expr.value)) look(access->memory);
    if (auto unknown = std::get_if<Unknown>(&expr.value)) result = cause(unknown->read);
    eachOperand(expr, [&](ExprId operand) {
        if (!result) result = reason(operand);
    });
    known.emplace(id, result);
    return result;
}

int Model::history(ExprId root) const {
    std::map<ExprId, int> known;
    auto visit = [&](auto &self, ExprId id) -> int {
        // Only a property has $past, so a cycle of wires adds nothing. Cycles looks at them later.
        const auto [entry, isNew] = known.try_emplace(id);
        if (!isNew) return entry->second;
        const auto &value = expressions.at(id).value;
        int result = 0;
        if (auto name = std::get_if<std::string>(&value))
            if (auto it = definitions.find(*name); it != definitions.end())
                result = self(self, it->second);
        eachOperand(expressions.at(id),
                    [&](ExprId operand) { result = std::max(result, self(self, operand)); });
        if (auto u = std::get_if<Unary>(&value)) result += u->op == Unary::Past;
        if (auto early = std::get_if<Early>(&value)) result = std::max(0, result - early->first);
        entry->second = result;
        return result;
    };
    return visit(visit, root);
}

bool Model::readsState(ExprId id) const {
    const auto uses = walk(*this, id);
    return uses.unknown || !uses.states.empty();
}
bool Model::readsBefore(ExprId id) const { return walk(*this, id).early; }
bool Model::readsUnknown(ExprId id) const { return walk(*this, id).unknown; }
std::set<std::string> Model::statesOf(ExprId id) const { return walk(*this, id).states; }

bool Model::isConstant(ExprId id) const { return walk(*this, id).reads == 0; }

std::optional<std::uint64_t> Model::valueAtStart(ExprId root) const {
    using Value = std::optional<std::uint64_t>;
    std::map<ExprId, Value> known;
    auto visit = [&](auto &self, ExprId id) -> Value {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto &[type, value] = expressions.at(id);
        auto compute = [&]() -> Value {
            if (type.width > 64) return std::nullopt;
            const auto mask = ~std::uint64_t{0} >> (64 - type.width);
            if (auto bit = std::get_if<bool>(&value)) return *bit;
            if (auto word = std::get_if<Literal>(&value)) return std::stoull(word->decimal);
            if (auto name = std::get_if<std::string>(&value)) {
                if (auto it = definitions.find(*name); it != definitions.end())
                    return self(self, it->second);
                auto it = initial.find(*name);
                if (it == initial.end()) return std::nullopt;
                auto start = self(self, it->second);
                // An active reset replaces the initial value before sample 0.
                for (const auto &reset : resets)
                    for (const auto &update : reset.updates)
                        if (update.state == *name &&
                            (update.index || expressions.at(update.rhs).type.width != type.width ||
                             self(self, update.rhs) != start))
                            return std::nullopt;
                return start;
            }
            if (auto u = std::get_if<Unary>(&value)) {
                if (u->op == Unary::Past) return std::nullopt;
                auto arg = self(self, u->operand);
                if (!arg) return std::nullopt;
                auto width = expressions.at(u->operand).type.width;
                switch (u->op) {
                    case Unary::Not:
                        return *arg == 0;
                    case Unary::SignExtend:
                        if (width < 64 && (*arg >> (width - 1))) *arg |= ~std::uint64_t{0} << width;
                        return *arg & mask;
                    case Unary::Convert:
                        return *arg & mask;
                    case Unary::ReduceOr:
                        return *arg != 0;
                    default:
                        return std::nullopt;
                }
            }
            if (auto b = std::get_if<Binary>(&value)) {
                auto left = self(self, b->left), right = self(self, b->right);
                bool conjunction = b->op == Binary::And;
                if (conjunction || b->op == Binary::Or) {
                    // One operand can decide the result while the other is unknown.
                    for (auto side : {left, right})
                        if (side && (*side != 0) != conjunction) return !conjunction;
                    return left && right ? Value(conjunction) : std::nullopt;
                }
                if (!left || !right) return std::nullopt;
                if (b->op == Binary::Equal) return *left == *right;
                if (b->op == Binary::NotEqual) return *left != *right;
                return std::nullopt;
            }
            if (auto m = std::get_if<Mux>(&value)) {
                auto condition = self(self, m->condition);
                return condition ? self(self, *condition ? m->yes : m->no) : std::nullopt;
            }
            return std::nullopt;
        };
        auto result = compute();
        known.emplace(id, result);
        return result;
    };
    return visit(visit, root);
}

std::optional<std::vector<bool>> Model::constantBits(ExprId id) const {
    using Bits = std::optional<std::vector<bool>>;
    const auto &[type, value] = expressions.at(id);
    if (auto bit = std::get_if<bool>(&value)) return std::vector{*bit};
    if (auto word = std::get_if<Literal>(&value)) {
        std::vector<bool> bits;
        for (auto digits = word->decimal; bits.size() < type.width;) {
            // Halve the decimal number. The remainder is the next bit.
            int rest = 0;
            for (auto &digit : digits) {
                const int part = rest * 10 + (digit - '0');
                digit = static_cast<char>('0' + part / 2);
                rest = part % 2;
            }
            bits.push_back(rest != 0);
        }
        return bits;
    }
    if (auto u = std::get_if<Unary>(&value)) {
        const bool sign = u->op == Unary::SignExtend, invert = u->op == Unary::Invert;
        if (u->op == Unary::Past || u->op == Unary::Negate) return std::nullopt;
        auto bits = constantBits(u->operand);
        if (!bits) return std::nullopt;
        const auto ones = std::ranges::count(*bits, true);
        if (u->op == Unary::Not) return std::vector{ones == 0};
        if (u->op == Unary::ReduceAnd) return std::vector{ones == std::ssize(*bits)};
        if (u->op == Unary::ReduceOr) return std::vector{ones != 0};
        if (u->op == Unary::ReduceXor) return std::vector{ones % 2 != 0};
        bits->resize(type.width, sign && bits->back());
        if (invert) bits->flip();
        return bits;
    }
    if (auto b = std::get_if<Binary>(&value);
        b && (b->op == Binary::Equal || b->op == Binary::NotEqual || b->op == Binary::And ||
              b->op == Binary::Or)) {
        const auto left = constantBits(b->left), right = constantBits(b->right);
        if (!left || !right) return std::nullopt;
        if (b->op == Binary::Equal || b->op == Binary::NotEqual)
            return std::vector{(*left == *right) == (b->op == Binary::Equal)};
        const bool one = std::ranges::contains(*left, true);
        const bool other = std::ranges::contains(*right, true);
        return std::vector{b->op == Binary::And ? one && other : one || other};
    }
    if (auto s = std::get_if<Select>(&value); s && !s->index) {
        auto bits = constantBits(s->operand);
        if (!bits) return std::nullopt;
        const auto first = bits->begin() + s->offset;
        return Bits(std::in_place, first, first + type.width);
    }
    if (auto c = std::get_if<Concat>(&value)) {
        std::vector<bool> word, bits;
        for (auto part : c->parts) {
            auto low = constantBits(part);
            if (!low) return std::nullopt;
            word.insert(word.begin(), low->begin(), low->end());
        }
        for (unsigned i = 0; i < c->repeat; ++i)
            bits.insert(bits.end(), word.begin(), word.end());
        return bits;
    }
    return std::nullopt;
}

std::optional<BitOf> Model::source(ExprId id, unsigned offset, bool throughBlocks) const {
    while (true) {
        const auto &[type, value] = expressions.at(id);
        if (auto name = std::get_if<std::string>(&value)) {
            auto it = definitions.find(*name);
            if (it == definitions.end() || (!throughBlocks && blocks.contains(*name)))
                return BitOf{id, offset};
            id = it->second;
        } else if (auto s = std::get_if<Select>(&value); s && !s->index) {
            offset += s->offset;
            id = s->operand;
        } else if (auto c = std::get_if<Concat>(&value)) {
            offset %= type.width / c->repeat;
            for (auto part : c->parts | std::views::reverse) {
                const auto width = expressions.at(part).type.width;
                if (offset < width) {
                    id = part;
                    break;
                }
                offset -= width;
            }
        } else if (auto u = std::get_if<Unary>(&value);
                   u && (u->op == Unary::Convert || u->op == Unary::SignExtend)) {
            const auto width = expressions.at(u->operand).type.width;
            if (offset >= width) {
                if (u->op == Unary::Convert) return std::nullopt;
                offset = width - 1;
            }
            id = u->operand;
        } else {
            return BitOf{id, offset};
        }
    }
}

namespace {
// The value of a bit if it is constant.
std::optional<bool> digitOf(const Model &model, const std::optional<BitOf> &bit) {
    if (!bit) return false;
    const auto &value = model.expressions.at(bit->id).value;
    if (!std::holds_alternative<bool>(value) && !std::holds_alternative<Literal>(value))
        return std::nullopt;
    return model.constantBits(bit->id).value().at(bit->offset);
}

// A bit that has to have this value.
struct Term {
    BitOf bit;
    bool value;
};
// All of these terms must hold, or at least one of them.
struct Terms {
    bool all;
    std::vector<Term> list;
};

// An operand with more bits than this is data and no control signal.
constexpr unsigned maxBits = 64;

// Bits of which one is true exactly if the whole operand counts as true. At least one.
std::vector<BitOf> truthOf(const Model &model, ExprId id) {
    std::vector<BitOf> result;
    for (unsigned i = 0; i < model.expressions.at(id).type.width; ++i) {
        const auto digit = digitOf(model, model.source(id, i));
        if (digit == true) return {{id, i}};
        if (!digit) result.push_back({id, i});
    }
    return result.empty() ? std::vector{BitOf{id, 0}} : result;
}

// What the operands must be for the value of a bit. Nothing unless each condition is about a
// single bit.
std::optional<Terms> termsOf(const Model &model, const BitOf &bit, bool value) {
    const auto &expr = model.expressions.at(bit.id);
    auto width = [&](ExprId id) { return model.expressions.at(id).type.width; };
    // One of the bits must be true, or none of them.
    auto any = [](const std::vector<BitOf> &bits, bool wanted) {
        Terms terms{!wanted, {}};
        for (const auto &one : bits)
            terms.list.push_back({one, wanted});
        return terms;
    };
    if (auto u = std::get_if<Unary>(&expr.value)) {
        if (u->op == Unary::Invert) return Terms{true, {{{u->operand, bit.offset}, !value}}};
        if (width(u->operand) > maxBits) return std::nullopt;
        if (u->op == Unary::Not) return any(truthOf(model, u->operand), !value);
        if (u->op == Unary::ReduceOr) return any(truthOf(model, u->operand), value);
        if (u->op != Unary::ReduceAnd) return std::nullopt;
        Terms terms{value, {}};
        for (unsigned i = 0; i < width(u->operand); ++i)
            terms.list.push_back({{u->operand, i}, value});
        return terms;
    }
    auto b = std::get_if<Binary>(&expr.value);
    if (!b) return std::nullopt;
    if (b->op == Binary::BitAnd || b->op == Binary::BitOr)
        return Terms{(b->op == Binary::BitAnd) == value,
                     {{{b->left, bit.offset}, value}, {{b->right, bit.offset}, value}}};
    if (b->op == Binary::And || b->op == Binary::Or) {
        if (width(b->left) > maxBits || width(b->right) > maxBits) return std::nullopt;
        auto bits = truthOf(model, b->left);
        const auto right = truthOf(model, b->right);
        if (b->op == Binary::And) {
            auto digit = [&](const std::vector<BitOf> &list) {
                return digitOf(model, model.source(list.front().id, list.front().offset));
            };
            if (digit(right) == true || digit(bits) == false) return any(bits, value);
            if (digit(bits) == true || digit(right) == false) return any(right, value);
            // A vector would need an OR inside the AND.
            if (bits.size() > 1 || right.size() > 1) return std::nullopt;
        }
        bits.insert(bits.end(), right.begin(), right.end());
        auto terms = any(bits, value);
        if (b->op == Binary::And) terms.all = value;
        return terms;
    }
    if ((b->op != Binary::Equal && b->op != Binary::NotEqual) || width(b->left) > maxBits)
        return std::nullopt;
    auto digits = model.constantBits(b->right);
    const auto operand = digits ? b->left : b->right;
    if (!digits) digits = model.constantBits(b->left);
    if (!digits) return std::nullopt;
    const bool same = (b->op == Binary::Equal) == value;
    Terms terms{same, {}};
    for (unsigned i = 0; i < digits->size(); ++i)
        terms.list.push_back({{operand, i}, digits->at(i) == same});
    return terms;
}

// One bit of a register or an input with one bit. Only such an input can change for a moment
// between two samples.
std::optional<BitLevel> levelOf(const Model &model, const BitOf &bit, bool value) {
    auto name = std::get_if<std::string>(&model.expressions.at(bit.id).value);
    if (!name) return std::nullopt;
    auto input = model.inputs.find(*name);
    if (input != model.inputs.end() && input->second.width != 1) return std::nullopt;
    return BitLevel{*name, bit.offset, value};
}

std::optional<std::vector<BitLevel>> levelsOf(const Model &model, const Term &root) {
    using Levels = std::optional<std::vector<BitLevel>>;
    std::map<std::tuple<ExprId, unsigned, bool>, Levels> known;
    auto visit = [&](auto &self, const Term &term) -> Levels {
        const auto bit = model.source(term.bit.id, term.bit.offset);
        const bool value = term.value;
        if (auto constant = digitOf(model, bit))
            return *constant == value ? Levels{} : std::vector<BitLevel>{};
        const std::tuple key{bit->id, bit->offset, value};
        if (auto it = known.find(key); it != known.end()) return it->second;
        auto compute = [&]() -> Levels {
            if (auto level = levelOf(model, *bit, value)) return std::vector{*level};
            const auto terms = termsOf(model, *bit, value);
            if (!terms) return std::nullopt;
            std::vector<BitLevel> result;
            if (!terms->all) {
                for (const auto &one : terms->list) {
                    const auto list = self(self, one);
                    if (!list) return std::nullopt;
                    result.insert(result.end(), list->begin(), list->end());
                }
                std::ranges::sort(result);
                result.erase(std::ranges::unique(result).begin(), result.end());
                return result;
            }
            // All but one of the terms must be constant.
            auto never = [](const Levels &list) { return list && list->empty(); };
            std::vector<Term> open;
            for (const auto &one : terms->list) {
                if (never(self(self, one))) return result;
                if (!never(self(self, {one.bit, !one.value}))) open.push_back(one);
            }
            return open.size() == 1 ? self(self, open.front()) : std::nullopt;
        };
        auto result = compute();
        known.emplace(key, result);
        return result;
    };
    return visit(visit, root);
}
} // namespace

std::optional<std::vector<BitLevel>> Model::levels(ExprId id, bool value) const {
    if (expressions.at(id).type.width != 1) return std::nullopt;
    return levelsOf(*this, {{id, 0}, value});
}

std::optional<Products> Model::products(ExprId id, bool wanted) const {
    using Result = std::optional<Products>;
    constexpr std::size_t limit = 256;
    auto both = [](const Result &left, const Result &right) -> Result {
        if (!left || !right || left->size() * right->size() > limit) return std::nullopt;
        Products result;
        for (const auto &a : *left)
            for (auto b : *right) {
                b.insert(a.begin(), a.end());
                result.insert(std::move(b));
            }
        return result;
    };
    auto either = [](Result left, Result right) -> Result {
        if (!left || !right || left->size() + right->size() > limit) return std::nullopt;
        left->merge(*right);
        return left;
    };
    auto visit = [&](auto &self, const Term &term) -> Result {
        const auto bit = source(term.bit.id, term.bit.offset);
        const bool value = term.value;
        if (auto constant = digitOf(*this, bit))
            return *constant == value ? Products{{}} : Products{};
        if (auto level = levelOf(*this, *bit, value)) return Products{{*level}};
        if (auto mux = std::get_if<Mux>(&expressions.at(bit->id).value)) {
            if (expressions.at(mux->condition).type.width > maxBits) return std::nullopt;
            const auto condition = truthOf(*this, mux->condition);
            if (condition.size() > 1) return std::nullopt;
            return either(both(self(self, {condition.front(), true}),
                               self(self, {{mux->yes, bit->offset}, value})),
                          both(self(self, {condition.front(), false}),
                               self(self, {{mux->no, bit->offset}, value})));
        }
        const auto terms = termsOf(*this, *bit, value);
        if (!terms) return std::nullopt;
        Result result = terms->all ? Products{{}} : Products{};
        for (const auto &one : terms->list)
            result = terms->all ? both(result, self(self, one))
                                : either(std::move(result), self(self, one));
        return result;
    };
    if (expressions.at(id).type.width != 1) return std::nullopt;
    return visit(visit, Term{{id, 0}, wanted});
}

int Model::pulseMoments() const {
    // Between two samples a reset gives its registers their final values once. So does any
    // number of changes of the inputs that brings no reset to act for the first time. This
    // leaves at most one useful moment for each function and each other level that matters.
    std::set<Products> functions;
    std::set<std::string> read, feeding;
    for (const auto &reset : resets) {
        if (reset.products.empty()) continue;
        functions.insert(reset.products);
        for (const auto &source : reset.sources)
            (inputs.contains(source.signal) ? read : feeding).insert(source.signal);
    }
    if (functions.empty()) return 1;
    std::set<BitLevel> alone;
    // The resets are in order, so go back from the functions to what changes their registers.
    for (const auto &reset : resets | std::views::reverse) {
        const bool feeds = std::ranges::any_of(
            reset.updates, [&](const Update &update) { return feeding.contains(update.state); });
        for (const auto &source : reset.sources)
            if (!inputs.contains(source.signal)) {
                if (feeds) feeding.insert(source.signal);
            } else if (reset.products.empty() && (feeds || read.contains(source.signal))) {
                alone.insert(source);
            }
    }
    // A pulse can also cancel what the search assumes.
    for (const auto &p : properties)
        for (auto attempt : p.attempts())
            if (attempt->disable && p.kind != Property::Cover)
                for (const auto &input : inputsOf(*attempt->disable))
                    if (read.contains(input))
                        for (const bool level : {false, true})
                            alone.insert({input, 0, level});
    return static_cast<int>(functions.size() + alone.size());
}

std::string Model::bitName(const std::string &signal, unsigned offset) const {
    // An assertion with this text fails exactly in the states in which the flag is true.
    if (signal.ends_with("!x")) return "$isunknown(" + signal.substr(0, signal.size() - 2) + ")";
    const auto &type = this->signal(signal);
    if (type.width == 1 && !shapes.contains(signal)) return signal;
    const auto shape = shapes.find(signal);
    auto dimensions = shape != shapes.end() ? shape->second
                                            : std::vector{Dimension{type.left, type.right, 1}};
    std::string text = signal;
    // Bits without a driver can have a name such as w[3:2].
    if (const auto open = text.rfind('['); text.ends_with(']') && text.find(':', open) < text.size())
        text.resize(open);
    for (const auto &[left, right, width] : dimensions) {
        const auto place = static_cast<int>(offset / width);
        offset %= width;
        text += "[" + std::to_string(left < right ? right - place : right + place) + "]";
    }
    return text;
}

std::set<std::string> Model::wiresOf(ExprId id) const { return walk(*this, id).wires; }

std::set<std::string> Model::inputsOf(ExprId id) const { return walk(*this, id).inputs; }

std::set<std::string> Model::pulsingInputs() const {
    std::set<std::string> result;
    for (const auto &reset : resets)
        for (const auto &source : reset.sources)
            if (inputs.contains(source.signal)) result.insert(source.signal);
    for (const auto &p : properties)
        if (p.kind == Property::Assume && p.disable && p.isDelayed())
            result.merge(inputsOfTerms(*p.disable));
    return result;
}

bool Model::writtenOnce(const std::string &state, std::optional<BitLevel> level) const {
    struct Write {
        ExprId guard;
        // The value that this assignment gives to the bit, if it is constant.
        std::optional<bool> value;
        std::size_t clock;
        std::set<std::pair<ExprId, bool>> conditions = {};
    };
    std::vector<Write> writes;
    for (const auto &update : updates) {
        if (update.state != state || (isConstant(update.guard) && valueAtStart(update.guard) == 0))
            continue;
        const auto width = expressions.at(update.rhs).type.width;
        if (level && !update.index &&
            (level->bit < update.offset || level->bit >= update.offset + width))
            continue;
        auto &write = writes.emplace_back(update.guard, std::nullopt, update.clock);
        if (level)
            if (auto bits = constantBits(update.rhs)) {
                const auto bit = update.index ? 0 : level->bit - update.offset;
                // Any bit of the value may go to the one at the level.
                if (!update.index || std::ranges::count(*bits, bits->front()) ==
                                         static_cast<std::ptrdiff_t>(bits->size()))
                    write.value = bits->at(bit);
            }
        // The branches of one statement share the condition and its negation.
        auto collect = [&](auto &self, ExprId id) -> void {
            const auto &value = expressions.at(id).value;
            auto negated = std::get_if<Unary>(&value);
            if (negated && negated->op == Unary::Not)
                write.conditions.emplace(negated->operand, false);
            if (!write.conditions.emplace(id, true).second) return;
            if (auto b = std::get_if<Binary>(&value); b && b->op == Binary::And) {
                self(self, b->left);
                self(self, b->right);
            }
        };
        collect(collect, update.guard);
    }
    for (std::size_t j = 0; j < writes.size(); ++j)
        for (std::size_t i = 0; i < j; ++i) {
            const auto &before = writes[i], &after = writes[j];
            // The two edges of a clock are never at the same sample.
            if (!clocks.empty() && clocks[before.clock].other == after.clock) continue;
            if (std::ranges::any_of(before.conditions, [&](const auto &condition) {
                    return after.conditions.contains({condition.first, !condition.second});
                }))
                continue;
            if (!level || (before.value.value_or(level->level) == level->level &&
                           after.value.value_or(!level->level) != level->level))
                return false;
        }
    return true;
}

namespace {
// Take a condition apart into terms of which at least one is true if it is. Stop as soon as the
// function returns false for one. A wire that a block assigns stays whole, because it can take
// other values on the way.
template <typename Leaf> bool eachTerm(const Model &model, ExprId id, Leaf leaf) {
    std::set<std::tuple<ExprId, unsigned, bool>> seen;
    auto visit = [&](auto &self, const Term &term) -> bool {
        const auto bit = model.source(term.bit.id, term.bit.offset, false);
        if (digitOf(model, bit) || !seen.emplace(bit->id, bit->offset, term.value).second)
            return true;
        // By De Morgan, a negated conjunction is a disjunction of negated terms.
        auto terms = termsOf(model, *bit, term.value);
        if (terms && terms->all) {
            auto digit = [&](const Term &one) {
                return digitOf(model, model.source(one.bit.id, one.bit.offset, false));
            };
            if (std::ranges::any_of(terms->list,
                                    [&](auto &one) { return digit(one) == !one.value; }))
                return true;
            std::erase_if(terms->list, [&](auto &one) { return digit(one) == one.value; });
        }
        if (terms && (!terms->all || terms->list.size() == 1))
            return std::ranges::all_of(terms->list, [&](auto &one) { return self(self, one); });
        return leaf(Term{*bit, term.value});
    };
    return visit(visit, Term{{id, 0}, true});
}
} // namespace

std::set<std::size_t> Model::blocksBefore(std::size_t block) const {
    std::set<std::size_t> result;
    std::vector<ExprId> open;
    std::set<ExprId> seen;
    auto read = [&](const std::string &name) {
        if (auto one = blocks.find(name); one != blocks.end())
            result.insert(one->second);
        else if (auto wire = definitions.find(name); wire != definitions.end())
            open.push_back(wire->second);
    };
    std::ranges::for_each(triggers.at(block), read);
    while (!open.empty()) {
        const auto id = open.back();
        open.pop_back();
        if (!seen.insert(id).second) continue;
        if (auto name = std::get_if<std::string>(&expressions.at(id).value)) read(*name);
        eachOperand(expressions.at(id), [&](ExprId operand) { open.push_back(operand); });
    }
    return result;
}

std::set<std::string> Model::startsOf(ExprId id) const {
    std::set<std::string> result;
    std::set<std::size_t> found;
    std::vector<std::size_t> todo;
    auto add = [&](std::size_t block) {
        if (found.insert(block).second) todo.push_back(block);
    };
    for (const auto &name : walk(*this, id).wires)
        if (auto it = blocks.find(name); it != blocks.end()) add(it->second);
    while (!todo.empty()) {
        const auto block = todo.back();
        todo.pop_back();
        result.insert(triggers.at(block).begin(), triggers.at(block).end());
        std::ranges::for_each(blocksBefore(block), add);
    }
    return result;
}

std::vector<ExprId> Model::mixedTerms(ExprId id) const {
    std::vector<ExprId> result;
    auto followsOne = [&](const Term &term) {
        // Wires update one after another. With n = !rst, rst && n is briefly
        // true when rst rises, so each name may be read only once.
        const auto uses = walk(*this, term.bit.id);
        const auto signals = uses.inputs.size() + uses.states.size();
        if (signals > 1 || (!uses.wires.empty() && uses.reads > uses.wires.size() + signals) ||
            std::ranges::any_of(uses.wires, [&](auto &name) { return blocks.contains(name); }))
            return false;
        if (uses.states.empty()) return true;
        const auto level = levelsOf(*this, term);
        return writtenOnce(*uses.states.begin(), level && level->size() == 1
                                                     ? std::optional(level->front())
                                                     : std::nullopt);
    };
    eachTerm(*this, id, [&](const Term &term) {
        if (!followsOne(term) && !std::ranges::contains(result, term.bit.id))
            result.push_back(term.bit.id);
        return true;
    });
    return result;
}

std::set<std::string> Model::inputsOfTerms(ExprId id) const {
    std::set<std::string> result;
    eachTerm(*this, id, [&](const Term &term) {
        result.merge(inputsOf(term.bit.id));
        return true;
    });
    return result;
}
} // namespace native
