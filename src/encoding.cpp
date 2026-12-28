// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "encoding.hpp"
#include <algorithm>
#include <bit>
#include <memory>
#include <ranges>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>

namespace native {
namespace {
// Scalar values live in Bool, including at signal and predicate boundaries. Arithmetic,
// concatenation and selection operate on bit vectors even when the width is one.
z3::expr bits(const z3::expr &v) {
    if (!v.is_bool()) return v;
    return z3::ite(v, v.ctx().bv_val(1, 1), v.ctx().bv_val(0, 1));
}

z3::expr truth(const z3::expr &v) { return v.is_bool() ? v : v != 0; }

z3::expr nativeValue(const z3::expr &v) {
    return v.is_bool() || v.get_sort().bv_size() != 1 ? v : truth(v);
}

z3::expr resize(const z3::expr &value, unsigned width, bool sign) {
    auto size = value.is_bool() ? 1u : value.get_sort().bv_size();
    if (size == width) return value;
    if (size > width) return nativeValue(value.extract(width - 1, 0));
    return sign ? z3::sext(bits(value), width - size) : z3::zext(bits(value), width - size);
}

z3::expr shift(Binary::Op op, const z3::expr &a, const z3::expr &b) {
    // Extend both, so that an amount beyond the width of the value moves out every bit.
    const auto value = bits(a), amount = bits(b);
    const auto size = value.get_sort().bv_size();
    const auto wide = std::max(size, amount.get_sort().bv_size());
    const auto word = resize(value, wide, op == Binary::ShiftRightSigned);
    const auto count = resize(amount, wide, false);
    const auto result = op == Binary::ShiftLeft    ? z3::shl(bits(word), bits(count))
                        : op == Binary::ShiftRight ? z3::lshr(bits(word), bits(count))
                                                   : z3::ashr(bits(word), bits(count));
    return nativeValue(result.extract(size - 1, 0));
}

z3::expr binary(Binary::Op op, const z3::expr &a, const z3::expr &b, bool isSigned) {
    switch (op) {
        case Binary::And:
            return truth(a) && truth(b);
        case Binary::Or:
            return truth(a) || truth(b);
        case Binary::Equal:
            return a == b;
        case Binary::NotEqual:
            return a != b;
        case Binary::Add:
            return nativeValue(bits(a) + bits(b));
        case Binary::Subtract:
            return nativeValue(bits(a) - bits(b));
        case Binary::BitAnd:
            return a & b;
        case Binary::BitOr:
            return a | b;
        case Binary::BitXor:
            return a ^ b;
        case Binary::Less:
            return isSigned ? bits(a) < bits(b) : z3::ult(bits(a), bits(b));
        case Binary::LessEqual:
            return isSigned ? bits(a) <= bits(b) : z3::ule(bits(a), bits(b));
        case Binary::Greater:
            return isSigned ? bits(a) > bits(b) : z3::ugt(bits(a), bits(b));
        case Binary::GreaterEqual:
            return isSigned ? bits(a) >= bits(b) : z3::uge(bits(a), bits(b));
        case Binary::Multiply:
            return nativeValue(bits(a) * bits(b));
        case Binary::Divide:
            return nativeValue(isSigned ? bits(a) / bits(b) : z3::udiv(bits(a), bits(b)));
        case Binary::Remainder:
            return nativeValue(isSigned ? z3::srem(bits(a), bits(b)) : z3::urem(bits(a), bits(b)));
        case Binary::ShiftLeft:
        case Binary::ShiftRight:
        case Binary::ShiftRightSigned:
            return shift(op, a, b);
    }
    throw std::logic_error("unknown binary operator");
}

z3::expr replace(const z3::expr &prior, const z3::expr &rhs, unsigned offset, unsigned width,
                 unsigned size) {
    if (width == size) return rhs;
    auto result = bits(rhs);
    if (offset) result = z3::concat(result, prior.extract(offset - 1, 0));
    if (offset + width < size) result = z3::concat(prior.extract(size - 1, offset + width), result);
    return result;
}

z3::expr hasLevel(const z3::expr &word, const BitLevel &source) {
    auto bit = word.is_bool() ? word : truth(word.extract(source.bit, source.bit));
    return source.level ? bit : !bit;
}
} // namespace

Encoder::Encoder(const Model &model, z3::context &ctx, const Cone *cone, bool follow)
    : model(model), ctx(ctx), inputs(model.inputs), registers(model.states), updates(model.updates),
      resets(model.resets), moments(model.pulseMoments()),
      hasFunctions(std::ranges::any_of(
          model.resets, [](const auto &reset) { return !reset.products.empty(); })) {
    for (std::size_t i = 0; i < model.properties.size(); ++i)
        if (const auto &p = model.properties[i];
            p.kind == Property::Assume && (!cone || cone->assumptions.contains(i)))
            assumptions.push_back(&p);
    if (cone) {
        auto outside = [&](const auto &item) { return !cone->signals.contains(item.first); };
        std::erase_if(inputs, outside);
        std::erase_if(registers, outside);
    }
    findLargeMemories();
    for (std::size_t i = 0; i < model.outsideReads.size(); ++i)
        if (!model.outsideReads[i].comparison.empty()) comparisons.push_back(i);
    for (const auto &name : model.pulsingInputs())
        if (inputs.contains(name)) pulsing.insert(name);
    if (follow) findMemories();
    findPieces();
    if (!cone && !follow) return;
    auto foreign = [&](const Update &update) { return !registers.contains(update.state); };
    std::erase_if(updates, foreign);
    for (auto &reset : resets)
        std::erase_if(reset.updates, foreign);
    std::erase_if(resets, [](const AsyncReset &reset) { return reset.updates.empty(); });
}

void Encoder::follow(const std::string &name, const Memory &memory, BitType type,
                     std::optional<ExprId> initial, bool large) {
    unsigned width = 0;
    for (const auto &[low, high] : memory.ranges)
        width += std::max(std::bit_width(static_cast<unsigned>(high - low)), 1);
    const auto word = type.width == 1 ? ctx.bool_sort() : ctx.bv_sort(type.width);
    memories.emplace(name, Accesses{&memory, large, type, initial,
                                    ctx.function((name + "!first").c_str(), ctx.bv_sort(width),
                                                 word)});
}

void Encoder::findLargeMemories() {
    if (model.large.empty()) return;
    for (const auto &update : updates)
        if (!update.word.empty())
            large[update.state].writes.push_back({{update.state, update.word}, update});
    std::erase_if(updates, [](const Update &update) { return !update.word.empty(); });
    for (const auto &[name, memory] : model.large) {
        auto &accesses = large[name];
        accesses.ranges = memory.ranges;
        follow(name, accesses, memory.type, memory.initial, true);
    }
}

void Encoder::findMemories() {
    for (const auto &[name, memory] : model.memories) {
        // A read compares its address with those of all earlier writes. With many writes, such
        // as one to each word in a reset, the words are cheaper.
        if (memory.writes.size() > 8) continue;
        // The design may use only some of the words.
        const auto used = std::ranges::find_if(
            memory.words, [&](const auto &word) { return registers.contains(word); });
        if (used == memory.words.end()) continue;
        const auto initial = model.initial.find(*used);
        follow(name, memory, registers.at(*used),
               initial == model.initial.end() ? std::nullopt : std::optional(initial->second),
               false);
        const auto &accesses = memories.at(name);
        for (std::size_t i = 0; i < memory.words.size(); ++i)
            if (registers.erase(memory.words[i]))
                wordPlaces.emplace(memory.words[i], std::pair{&accesses, i});
    }
}

Encoder::Port Encoder::portOf(const Memory &memory, const Access &access, int t) const {
    auto enabled = ctx.bool_val(true);
    z3::expr_vector parts(ctx);
    for (std::size_t i = 0; i < memory.ranges.size(); ++i) {
        const auto [low, high] = memory.ranges[i];
        const auto last = static_cast<unsigned>(high - low);
        const auto bitsHere = static_cast<unsigned>(std::max(std::bit_width(last), 1));
        if (auto index = std::get_if<int>(&access.indices[i])) {
            parts.push_back(ctx.bv_val(static_cast<unsigned>(*index - low), bitsHere));
            continue;
        }
        const auto id = std::get<ExprId>(access.indices[i]);
        const auto type = model.expressions.at(id).type;
        // Wide enough for the distance from the lowest index, also if that is negative.
        const auto wide = std::max(type.width + 1, 34u);
        const auto distance = resize(bits(eval(id, t)), wide, type.isSigned) -
                              ctx.bv_val(static_cast<std::int64_t>(low), wide);
        parts.push_back(distance.extract(bitsHere - 1, 0));
        const bool fits = !type.isSigned && low == 0 && type.width < 32 &&
                          (1u << type.width) - 1 <= last;
        if (!fits) enabled = enabled && z3::ule(distance, ctx.bv_val(last, wide));
    }
    return {enabled, parts.size() == 1 ? parts[0] : z3::concat(parts)};
}

z3::expr Encoder::addressOf(const Memory &memory, std::size_t place) const {
    Access access;
    for (const auto &[low, high] : memory.ranges | std::views::reverse) {
        const auto count = static_cast<std::size_t>(high - low) + 1;
        access.indices.insert(access.indices.begin(), low + static_cast<int>(place % count));
        place /= count;
    }
    return portOf(memory, access, 0).address;
}

const Encoder::Port &Encoder::portOf(const MemoryWrite &write, const Memory &memory,
                                    int t) const {
    auto port = ports.find({&write, t});
    if (port == ports.end()) {
        auto here = portOf(memory, write, t);
        here.enabled = truth(eval(write.update.guard, t)) && here.enabled;
        port = ports.emplace(std::pair{&write, t}, here).first;
    }
    return port->second;
}

z3::expr Encoder::stored(const Accesses &accesses, const z3::expr &address, int t) const {
    const std::tuple key{&accesses, address.id(), t};
    if (auto it = reads.find(key); it != reads.end()) return it->second.second;
    auto word = accesses.initial ? eval(*accesses.initial, 0) : accesses.first(address);
    for (int s = 0; s < t; ++s)
        for (const auto &write : accesses.memory->writes) {
            const auto &[enabled, target] = portOf(write, *accesses.memory, s);
            const auto next = updated(word, write.update, eval(write.update.rhs, s),
                                      accesses.type.width, s);
            word = z3::ite(enabled && target == address, next, word);
        }
    reads.emplace(key, std::pair{address, word});
    return word;
}

z3::expr Encoder::value(const std::string &name, int t) const {
    if (t < 0) throw std::logic_error("signal read before sample zero");
    const auto symbol = name + "@" + std::to_string(t);
    auto width = model.signal(name).width;
    return width == 1 ? ctx.bool_const(symbol.c_str()) : ctx.bv_const(symbol.c_str(), width);
}

z3::expr Encoder::unknown(std::size_t read, int t, const std::string &moment) const {
    const auto symbol = "unknown!" + std::to_string(read) + (moment.empty() ? "" : "!") + moment +
                        "@" + std::to_string(t);
    auto width = model.expressions.at(model.outsideReads.at(read).value).type.width;
    return width == 1 ? ctx.bool_const(symbol.c_str()) : ctx.bv_const(symbol.c_str(), width);
}

z3::expr Encoder::eval(ExprId id, int t) const {
    if (!memories.empty()) {
        auto read = model.reads.find(id);
        auto memory = read == model.reads.end() ? memories.end()
                                                : memories.find(read->second.memory);
        if (memory != memories.end()) {
            const auto &accesses = memory->second;
            const auto [enabled, address] = portOf(*accesses.memory, read->second, t);
            auto word = stored(accesses, address, t);
            if (auto other = read->second.unknown)
                word = z3::ite(enabled, word, eval(*other, t));
            return word;
        }
    }
    if (model.definitions.empty() && model.outsideReads.empty() && !model.sharesTerms)
        return encode(id, t);
    if (t < 0) throw std::logic_error("expression before sample zero");
    // A shared expression graph can have exponentially many paths, so keep the terms of
    // some samples.
    auto &terms = termsAt(t);
    if (auto it = terms.known.find(id); it != terms.known.end()) return it->second;
    ++terms.users;
    auto result = encode(id, t);
    --terms.users;
    terms.known.emplace(id, result);
    return result;
}

// $past($past(x)) reads x two samples back while the terms of both later samples are still
// being built, so a set in use must keep its sample. Two sets are enough for $past(x).
Encoder::Terms &Encoder::termsAt(int t) const {
    Terms *free = nullptr;
    for (auto &terms : cache) {
        if (terms.sample == t) return terms;
        if (!terms.users && (!free || terms.sample < free->sample)) free = &terms;
    }
    if (!free) free = &cache.emplace_back();
    free->sample = t;
    free->known.clear();
    return *free;
}

z3::expr Encoder::bitOffset(const BitIndex &bit, unsigned size, int t) const {
    // Only values that select bits of the signal matter here. The guard or the condition
    // around the selection covers the others. Extend before subtracting so that a negative
    // index retains its sign.
    auto sign = model.expressions.at(bit.selector).type.isSigned;
    auto index = resize(eval(bit.selector, t), size, sign);
    auto right = ctx.bv_val(bit.right, size);
    return bit.ascending ? right - index : index - right;
}

z3::expr Encoder::encode(ExprId id, int t) const {
    const auto &expr = model.expressions.at(id);
    if (auto v = std::get_if<bool>(&expr.value)) return ctx.bool_val(*v);
    if (auto n = std::get_if<Literal>(&expr.value))
        return ctx.bv_val(n->decimal.c_str(), expr.type.width);
    if (auto name = std::get_if<std::string>(&expr.value)) {
        if (auto word = wordPlaces.find(*name); word != wordPlaces.end()) {
            const auto &[accesses, place] = word->second;
            return stored(*accesses, addressOf(*accesses->memory, place), t);
        }
        auto wire = model.definitions.find(*name);
        return wire == model.definitions.end() ? value(*name, t) : eval(wire->second, t);
    }
    if (auto u = std::get_if<Unknown>(&expr.value)) return unknown(u->read, t);
    if (auto access = std::get_if<Access>(&expr.value)) {
        const auto &accesses = memories.at(access->memory);
        const auto port = portOf(*accesses.memory, *access, t);
        loads.try_emplace({id, t}, port);
        return stored(accesses, port.address, t);
    }
    if (auto u = std::get_if<Unary>(&expr.value)) {
        auto arg = eval(u->operand, t - (u->op == Unary::Past));
        switch (u->op) {
            case Unary::Not:
                return !truth(arg);
            case Unary::Convert:
            case Unary::SignExtend:
                return resize(arg, expr.type.width, u->op == Unary::SignExtend);
            case Unary::Past:
                return arg;
            case Unary::Negate:
                return nativeValue(-bits(arg));
            case Unary::Invert:
                return arg.is_bool() ? !arg : ~arg;
            case Unary::ReduceAnd:
                return arg.is_bool() ? arg : arg == -1;
            case Unary::ReduceOr:
                return truth(arg);
            case Unary::ReduceXor: {
                if (arg.is_bool()) return arg;
                auto parity = arg.extract(0, 0);
                for (unsigned i = 1; i < arg.get_sort().bv_size(); ++i)
                    parity = parity ^ arg.extract(i, i);
                return truth(parity);
            }
        }
    }
    if (auto b = std::get_if<Binary>(&expr.value)) {
        auto left = eval(b->left, t);
        auto right = eval(b->right, t);
        bool sign = model.expressions.at(b->left).type.isSigned &&
                    model.expressions.at(b->right).type.isSigned;
        return binary(b->op, left, right, sign);
    }
    if (auto selection = std::get_if<Select>(&expr.value)) {
        auto arg = bits(eval(selection->operand, t));
        if (selection->index) {
            auto pos = bitOffset(*selection->index, arg.get_sort().bv_size(), t);
            return nativeValue(z3::lshr(arg, pos).extract(expr.type.width - 1, 0));
        }
        return nativeValue(arg.extract(selection->offset + expr.type.width - 1, selection->offset));
    }
    if (auto concat = std::get_if<Concat>(&expr.value)) {
        z3::expr_vector parts(ctx);
        for (auto part : concat->parts)
            parts.push_back(bits(eval(part, t)));
        auto word = parts.size() == 1 ? parts[0] : z3::concat(parts);
        return nativeValue(concat->repeat == 1 ? word : word.repeat(concat->repeat));
    }
    if (auto since = std::get_if<Since>(&expr.value))
        return t < since->first ? ctx.bool_val(false) : eval(since->operand, t - since->back);
    if (auto early = std::get_if<Early>(&expr.value))
        return eval(t < early->first ? early->before : early->after, t);
    if (auto calm = std::get_if<Calm>(&expr.value)) {
        auto result = ctx.bool_val(true);
        addCalm(result, *calm, t);
        return result;
    }
    const auto &mux = std::get<Mux>(expr.value);
    return z3::ite(truth(eval(mux.condition, t)), eval(mux.yes, t), eval(mux.no, t));
}

z3::expr Encoder::pulse(const std::string &input, int t, int moment) const {
    const auto number = moment ? std::to_string(moment) : "";
    return ctx.bool_const((input + "!pulse" + number + "@" + std::to_string(t)).c_str());
}

z3::expr Encoder::pulse(const std::string &input, int t) const {
    auto result = pulse(input, t, 0);
    for (int moment = 1; moment < moments; ++moment)
        result = result || pulse(input, t, moment);
    return result;
}

void Encoder::pulseOnly(z3::solver &solver, const std::vector<Pulse> &pulses, int last) const {
    for (const auto &name : resetInputs())
        for (int t = 0; t <= last; ++t)
            for (int moment = 0; moment < moments; ++moment) {
                const auto term = pulse(name, t, moment);
                solver.add(std::ranges::contains(pulses, Pulse{name, t, moment}) ? term : !term);
            }
}

z3::expr Encoder::updated(const z3::expr &word, const Update &update, const z3::expr &rhs,
                          unsigned size, int t) const {
    const auto width = model.expressions.at(update.rhs).type.width;
    if (!update.index) return replace(word, rhs, update.offset, width, size);
    // The index and RHS come from the old frame. Apply the mask to
    // the accumulated destination, including any earlier writes.
    const auto offset = bitOffset(*update.index, size, t);
    if (width == 1) {
        auto mask = z3::shl(ctx.bv_val(1, size), offset);
        return z3::ite(rhs, word | mask, word & ~mask);
    }
    auto mask = z3::shl(resize(ctx.bv_val(-1, width), size, false), offset);
    return (word & ~mask) | z3::shl(resize(rhs, size, false), offset);
}

void Encoder::write(States &states, const Update &update, const z3::expr &guard, int t) const {
    auto &dest = states.at(update.state);
    const auto next = updated(dest, update, eval(update.rhs, t),
                              model.states.at(update.state).width, t);
    dest = z3::ite(guard, next, dest);
}

// Writes to single elements of a large array would each copy the whole vector.
void Encoder::findPieces() {
    std::map<std::string, std::vector<const Update *>> writes;
    for (const auto &update : updates)
        writes[update.state].push_back(&update);
    for (const auto &[name, list] : writes) {
        const bool moves = std::ranges::any_of(list, [](auto u) { return u->index.has_value(); });
        if (list.size() <= 16 || moves) continue;
        std::set<unsigned> cuts{0, model.states.at(name).width};
        for (auto update : list) {
            cuts.insert(update->offset);
            cuts.insert(update->offset + model.expressions.at(update->rhs).type.width);
        }
        if (cuts.size() > 2) pieces.emplace(name, std::vector(cuts.begin(), cuts.end()));
    }
}

// The value of a register after its writes, computed for each piece.
z3::expr Encoder::written(const std::string &name, const std::vector<unsigned> &cuts,
                          int t) const {
    const auto before = value(name, t);
    std::vector<z3::expr> parts;
    for (std::size_t i = 0; i + 1 < cuts.size(); ++i)
        parts.push_back(before.extract(cuts[i + 1] - 1, cuts[i]));
    for (const auto &update : updates) {
        if (update.state != name) continue;
        const auto guard = eval(update.guard, t);
        const auto rhs = bits(eval(update.rhs, t));
        const auto end = update.offset + rhs.get_sort().bv_size();
        for (auto i = std::ranges::lower_bound(cuts, update.offset) - cuts.begin();
             cuts[i] < end; ++i)
            parts[i] = z3::ite(guard, rhs.extract(cuts[i + 1] - 1 - update.offset,
                                                  cuts[i] - update.offset), parts[i]);
    }
    z3::expr_vector word(ctx);
    for (const auto &part : parts | std::views::reverse)
        word.push_back(part);
    return z3::concat(word);
}

// The register at the source of a reset. An input that never changes is a register of the model,
// but it takes its level before any other signal, like an input.
Encoder::States::const_iterator Encoder::stateOf(const States &states,
                                                 const std::string &name) const {
    return model.stable.contains(name) ? states.end() : states.find(name);
}

// Inputs change once before sample t. A reset that is active there, or was
// briefly active in the gap, has already replaced the value from the last edge.
// The resets are in order, so a register that drives one has its final value.
void Encoder::settle(States &states, int t, bool starts) const {
    if (hasFunctions) return settleInSteps(states, t, starts);
    for (const auto &reset : resets) {
        auto active = ctx.bool_val(false);
        for (const auto &source : reset.sources) {
            auto state = stateOf(states, source.signal);
            auto present = state != states.end()
                               ? hasLevel(state->second, source)
                               : hasLevel(value(source.signal, t), source);
            if (pulsing.contains(source.signal)) present = present || pulse(source.signal, t);
            active = active.is_false() ? present : active || present;
        }
        for (const auto &update : reset.updates)
            // Without an edge at time zero the value stays arbitrary. Otherwise it
            // equals the reset value, as the reader has checked.
            if (t || !reset.startsActive || model.initial.contains(update.state))
                write(states, update, active, t);
    }
}

z3::expr Encoder::acts(const AsyncReset &reset, const States &states, int t,
                       std::optional<int> moment, const Known &known) const {
    auto input = [&](const BitLevel &level) {
        auto word = value(level.signal, t);
        return hasLevel(moment && pulsing.contains(level.signal)
                            ? word != pulse(level.signal, t, *moment)
                            : word,
                        level);
    };
    auto result = ctx.bool_val(false);
    if (reset.products.empty()) {
        for (const auto &source : reset.sources)
            if (auto state = stateOf(states, source.signal); state == states.end()) {
                result = result || input(source);
            } else {
                auto bit = known.find({source.signal, source.bit});
                auto present = hasLevel(state->second, source);
                result = result || (bit == known.end() ? present : present && bit->second);
            }
        return result;
    }
    // What the inputs have to be for each level of a bit that may be unknown.
    std::map<BitLevel, z3::expr> open;
    for (const auto &product : reset.products) {
        auto given = ctx.bool_val(true);
        const BitLevel *bit = nullptr;
        for (const auto &level : product)
            if (stateOf(states, level.signal) != states.end())
                bit = &level;
            else
                given = given && input(level);
        if (bit) {
            const auto present = given && hasLevel(states.at(bit->signal), *bit);
            if (auto it = known.find({bit->signal, bit->bit}); it != known.end()) {
                auto [other, isNew] = open.try_emplace(*bit, given);
                if (!isNew) other->second = other->second || given;
                given = present && it->second;
            } else {
                given = present;
            }
        }
        result = result || given;
    }
    for (const auto &[level, given] : open)
        if (auto other = open.find({level.signal, level.bit, !level.level});
            level.level && other != open.end())
            result = result || (given && other->second);
    return result;
}

// If a reset needs several levels at once, it matters which inputs change together and which
// registers earlier changes have already reset. Every moment has inputs of its own. The last
// one has those of the sample. A register can lose the level that a reset needs at the same
// time as the inputs bring the others, so each reset sees the registers before and after.
void Encoder::settleInSteps(States &states, int t, bool starts) const {
    States now;
    Known known;
    for (const auto &reset : resets)
        for (const auto &source : reset.sources)
            if (auto state = stateOf(states, source.signal); state != states.end()) {
                now.insert(*state);
                if (starts && !model.initial.contains(source.signal))
                    known.emplace(std::pair{source.signal, source.bit}, ctx.bool_val(false));
            }
    auto changes = [&](const AsyncReset &reset, const Update &update) {
        // See settle for the start.
        return t || !reset.startsActive || model.initial.contains(update.state);
    };
    std::vector<z3::expr> acted(resets.size(), ctx.bool_val(false));
    for (int moment = 0; moment <= moments; ++moment) {
        const auto before = now;
        const auto knownBefore = known;
        const bool last = moment == moments;
        const auto change = last ? std::nullopt : std::optional(moment);
        for (std::size_t i = 0; i < resets.size(); ++i) {
            const auto active = acts(resets[i], before, t, change, knownBefore) ||
                                acts(resets[i], now, t, change, last ? Known{} : known);
            acted[i] = acted[i] || active;
            for (const auto &update : resets[i].updates) {
                if (!now.contains(update.state) || !changes(resets[i], update)) continue;
                write(now, update, active, t);
                const auto width = model.expressions.at(update.rhs).type.width;
                for (auto &[bit, isKnown] : known)
                    if (bit.first == update.state &&
                        (update.index || (update.offset <= bit.second &&
                                          bit.second < update.offset + width)))
                        isKnown = isKnown || active;
            }
        }
    }
    for (std::size_t i = 0; i < resets.size(); ++i)
        for (const auto &update : resets[i].updates)
            if (changes(resets[i], update)) write(states, update, acted[i], t);
}

// Every register takes its new value at once. One that drives a reset then acts
// before the inputs change, even if its own reset takes the level back.
Encoder::Edge Encoder::edge(int t, bool helpers) const {
    Edge result;
    auto &next = result.settled;
    for (const auto &[name, type] : registers)
        if (!helpers && model.isHelper(name))
            continue;
        else if (auto cuts = pieces.find(name); cuts != pieces.end())
            next.emplace(name, written(name, cuts->second, t));
        else
            next.emplace(name, value(name, t));
    for (const auto &update : updates)
        if (!pieces.contains(update.state) && next.contains(update.state))
            write(next, update, eval(update.guard, t), t);
    for (const auto &reset : resets) {
        auto active = ctx.bool_val(false);
        for (const auto &source : reset.sources) {
            if (stateOf(next, source.signal) == next.end()) continue;
            if (!result.assigned) result.assigned = next;
            if (!reset.products.empty()) {
                active = acts(reset, *result.assigned, t) || acts(reset, next, t);
                break;
            }
            active = active || hasLevel(result.assigned->at(source.signal), source) ||
                     hasLevel(next.at(source.signal), source);
        }
        if (!active.is_false())
            for (const auto &update : reset.updates)
                if (next.contains(update.state)) write(next, update, active, t);
    }
    return result;
}

std::vector<std::string> Encoder::otherMoments(int t) const {
    std::vector<std::string> result{"settled"};
    if (edgeAt(t).assigned) result.push_back("assigned");
    if (hasFunctions) {
        for (int moment = 0; moment < moments; ++moment)
            result.push_back("moment" + std::to_string(moment));
    } else {
        for (const auto &name : resetInputs()) {
            result.push_back("before!" + name);
            result.push_back("after!" + name);
        }
    }
    return result;
}

void Encoder::atMoment(const std::string &moment, int t, z3::expr_vector &from,
                       z3::expr_vector &to) const {
    for (auto read : comparisons) {
        from.push_back(unknown(read, t));
        to.push_back(unknown(read, t, moment));
    }
}

z3::expr Encoder::with(const States &states, const z3::expr &term, int t,
                       const std::string &moment) const {
    z3::expr_vector from(ctx), to(ctx);
    for (const auto &[name, state] : states) {
        from.push_back(value(name, t));
        to.push_back(state);
    }
    atMoment(moment, t, from, to);
    auto result = term;
    return result.substitute(from, to);
}

z3::expr Encoder::afterEdge(const z3::expr &term, int t) const {
    return with(edgeAt(t).settled, term, t, "settled");
}

z3::expr Encoder::start(const std::string &name) const {
    const auto symbol = name + "!start";
    const auto width = model.states.at(name).width;
    return width == 1 ? ctx.bool_const(symbol.c_str()) : ctx.bv_const(symbol.c_str(), width);
}

Encoder::States Encoder::firstStates() const {
    States first;
    for (const auto &[name, type] : registers) {
        auto init = model.initial.find(name);
        if (init != model.initial.end()) {
            first.emplace(name, eval(init->second, 0));
        } else if (!resets.empty()) {
            first.emplace(name, start(name));
        }
    }
    settle(first, 0, true);
    return first;
}

void Encoder::initialize(z3::solver &solver) const {
    for (const auto &[name, expr] : firstStates())
        solver.add(value(name, 0) == expr);
}

Encoder::States Encoder::settledStates() const {
    if (!model.large.empty()) throw std::logic_error("large memory in a proof");
    States first;
    if (resets.empty()) return first;
    for (const auto &[name, type] : registers)
        first.emplace(name, value(name, 0));
    settle(first, 0);
    return first;
}

void Encoder::startAnywhere(z3::solver &solver) const {
    const auto states = settledStates();
    // A pulse before sample 0 would only select some of these states.
    if (!resets.empty()) pulseOnly(solver, {}, 0);
    for (const auto &[name, expr] : states)
        solver.add(value(name, 0) == expr);
}

Encoder::States Encoder::nextStates(int t) const {
    auto next = edge(t).settled;
    settle(next, t + 1);
    return next;
}

void Encoder::transition(z3::solver &solver, int t) const {
    for (const auto &[name, expr] : nextStates(t))
        solver.add(value(name, t + 1) == expr);
}

z3::expr Encoder::neededSteps(const z3::expr &formula, int first, int last) const {
    z3::expr_vector all(ctx);
    std::vector<z3::expr> read;
    std::unordered_set<unsigned> seen;
    auto add = [&](const z3::expr &part) {
        for (const auto &term : constantsOf(part))
            if (seen.insert(term.id()).second) read.push_back(term);
    };
    add(formula);
    for (int t = last - 1; t >= first; --t) {
        std::unordered_map<unsigned, z3::expr> after;
        for (const auto &[name, expr] : nextStates(t))
            after.emplace(value(name, t + 1).id(), expr);
        // One value can depend on another one of the same sample, such as that of a reset which
        // keeps its value. So the list grows on the way.
        for (std::size_t i = 0; i < read.size(); ++i)
            if (auto it = after.find(read[i].id()); it != after.end()) {
                all.push_back(read[i] == it->second);
                add(it->second);
            }
    }
    return z3::mk_and(all);
}

z3::expr Encoder::matches(const Sequence &sequence, int last) const {
    const int start = last - sequence.back().offset;
    auto match = truth(eval(sequence.front().test, start + sequence.front().offset));
    for (std::size_t i = 1; i < sequence.size(); ++i)
        match = match && truth(eval(sequence[i].test, start + sequence[i].offset));
    return match;
}

// Both ends count: a reset at the first or the last sample cancels the attempt.
// It starts after the edge at its first sample and ends after that at its last.
// The registers therefore count with their new values at both.
z3::expr Encoder::active(const Property &p, int start, int end, bool always) const {
    auto result = ctx.bool_val(true);
    if (!p.disable) return result;
    // The first condition of an open attempt has checked all samples up to its own.
    for (int t = p.open ? start + p.triggerOffset() + 1 : start; t <= end; ++t)
        addCalm(result, {*p.disable, p.disableReadsState, t == start}, t);
    return always && canFlicker(p) ? result && steady(p, start, end) : result;
}

const Encoder::Edge &Encoder::edgeAt(int t) const {
    auto known = edges.find(t);
    // The next value of a helper can depend on the condition of a disable iff itself.
    if (known == edges.end()) known = edges.emplace(t, edge(t, false)).first;
    return known->second;
}

z3::expr Encoder::throughout(const Calm &calm, int t, const z3::expr &term) const {
    auto result = term;
    if (calm.readsState) {
        const auto &[assigned, settled] = edgeAt(t);
        result = result && with(settled, term, t, "settled");
        if (assigned) result = result && with(*assigned, term, t, "assigned");
    }
    // With several changing inputs this rules out every pulse, which is more than necessary.
    const bool alone = !hasFunctions && mixedTerms(calm.condition).empty();
    for (const auto &name : resetInputs()) {
        z3::expr_vector from(ctx), to(ctx);
        from.push_back(value(name, t));
        to.push_back(!value(name, t));
        auto during = term;
        during = during.substitute(from, to);
        if (z3::eq(during, term)) continue;
        atMoment("after!" + name, t, from, to);
        during = term;
        during = during.substitute(from, to);
        result = result && (alone ? !pulse(name, t) || during : !pulse(name, t));
    }
    return result;
}

void Encoder::addCalm(z3::expr &result, const Calm &calm, int t) const {
    auto condition = truth(eval(calm.condition, t));
    if (!calm.start || !calm.readsState) result = result && !condition;
    if (calm.readsState) {
        const auto &[assigned, settled] = edgeAt(t);
        result = result && !with(settled, condition, t, "settled");
        if (!calm.start && assigned)
            result = result && !with(*assigned, condition, t, "assigned");
    }
    if (calm.start) return;
    if (!mixedTerms(calm.condition).empty()) {
        result = result && !canceledByPulse(condition, t);
        return;
    }
    // A reset pulse in the gap also cancels if the condition reads that input.
    for (const auto &name : resetInputs()) {
        z3::expr_vector from(ctx), to(ctx);
        from.push_back(value(name, t));
        to.push_back(!value(name, t));
        auto during = condition;
        during = during.substitute(from, to);
        if (z3::eq(during, condition)) continue;
        atMoment("after!" + name, t, from, to);
        during = condition;
        during = during.substitute(from, to);
        result = result && !(pulse(name, t) && during);
    }
}

z3::expr Encoder::antecedent(const Property &property, int t, bool always) const {
    std::optional<z3::expr> result;
    for (auto p : property.attempts()) {
        if (p->lhs.empty() || t < p->duration()) continue;
        auto match = matches(p->lhs, t - p->rhs.back().offset);
        if (p->disable) match = match && active(*p, t - p->duration(), t, always);
        result = result ? *result || match : match;
    }
    return result.value();
}

z3::expr Encoder::holds(const Property &property, int t, bool always) const {
    std::optional<z3::expr> result;
    auto join = [&](const z3::expr &one) {
        const bool any = property.kind == Property::Cover;
        result = !result ? one : any ? *result || one : *result && one;
    };
    for (auto p : property.attempts()) {
        if (t < p->firstCheck()) continue;
        // A cover needs a complete match. For assert and assume each clause
        // becomes due separately. A later pending clause cannot hide an early
        // failure, and overlapping attempts can have different start samples.
        if (p->kind == Property::Cover) {
            auto match = matches(p->rhs, t);
            join(p->disable ? match && active(*p, t - p->duration(), t, always) : match);
            continue;
        }
        for (const auto &step : p->rhs) {
            int trigger = t - step.offset;
            if (trigger < p->triggerOffset()) break;
            auto term = truth(eval(step.test, t));
            if (!p->lhs.empty()) term = z3::implies(matches(p->lhs, trigger), term);
            if (p->disable)
                term = z3::implies(active(*p, trigger - p->triggerOffset(), t, always), term);
            join(term);
        }
    }
    return result.value();
}

void Encoder::assume(z3::solver &solver, int t) const {
    for (auto p : assumptions)
        if (t >= p->firstDue()) solver.add(holds(*p, t));
}

z3::expr joined(const z3::expr_vector &parts) {
    auto join = [&](auto &self, unsigned from, unsigned to) -> z3::expr {
        if (to - from == 1) return parts[static_cast<int>(from)];
        const unsigned middle = from + (to - from) / 2;
        return z3::concat(self(self, from, middle), self(self, middle, to));
    };
    return join(join, 0, parts.size());
}

void Encoder::simplePath(z3::solver &solver, int last, const Cone &state) const {
    // On a shortest path to a failure, no state repeats up to the first frame
    // that the failing check reads: removing the loop gives a shorter failure.
    // A check that changes at the cut can only fail even earlier. Pulses on
    // asynchronous resets are free, so one of them restores the state at the cut.
    z3::expr_vector states(ctx);
    for (int t = 0; t <= last; ++t) {
        z3::expr_vector parts(ctx);
        for (const auto &name : state.signals)
            if (registers.contains(name)) parts.push_back(bits(value(name, t)));
        if (parts.empty())
            states.push_back(ctx.bool_val(true));
        else
            states.push_back(joined(parts));
    }
    solver.add(z3::distinct(states));
}

void Encoder::repeatInputs(z3::solver &solver, int t) const {
    for (const auto &[name, type] : inputs)
        solver.add(value(name, t + 1) == value(name, t));
}

void Encoder::quiet(z3::solver &solver, int last, const std::set<std::string> &others) const {
    auto clear = [&](const z3::expr &term) { solver.add(!truth(term)); };
    for (const auto &[name, type] : inputs)
        for (int t = 0; t <= last && !others.contains(name); ++t)
            clear(value(name, t));
    for (const auto &[name, type] : registers)
        if (!others.contains(name) && !model.initial.contains(name))
            clear(resets.empty() ? value(name, 0) : start(name));
}

z3::expr_vector constantsOf(const z3::expr &formula) {
    z3::expr_vector result(formula.ctx());
    std::unordered_set<unsigned> seen;
    auto visit = [&](auto &self, const z3::expr &term) -> void {
        if (!seen.insert(term.id()).second) return;
        if (term.is_const() && term.decl().decl_kind() == Z3_OP_UNINTERPRETED)
            result.push_back(term);
        for (unsigned i = 0; i < term.num_args(); ++i)
            self(self, term.arg(i));
    };
    visit(visit, formula);
    return result;
}

z3::expr Encoder::failsFrom(const Property &property) const {
    // Attempts and their checks can end at different samples.
    std::map<int, z3::expr> failures;
    for (auto p : property.attempts())
        for (const auto &step : p->rhs) {
            const int due = p->triggerOffset() + step.offset;
            auto one = *p;
            one.others.clear();
            one.rhs.assign(1, step);
            auto [entry, added] = failures.try_emplace(due, goal(one, due));
            if (!added) entry->second = entry->second || goal(one, due);
        }
    auto result = ctx.bool_val(false);
    auto legal = ctx.bool_val(true);
    int t = 0;
    for (const auto &[due, failure] : failures) {
        for (; t < due; ++t)
            legal = legal && formula(ctx, [&](auto &solver) { assume(solver, t + 1); });
        result = result || (legal && failure);
    }
    return result;
}

z3::expr Encoder::isBalanced(bool expected) const {
    return matches(Frame{{model.balanced, expected ? "1" : "0"}}, 0, false, true);
}

z3::expr Encoder::goal(const Property &p, int t, bool always) const {
    auto term = holds(p, t, always);
    return p.kind == Property::Assert ? !term : term;
}

namespace {
// Binary digits without a prefix, padded to the full width.
std::string digits(const z3::expr &term, unsigned width) {
    if (width == 1) return term.is_true() ? "1" : "0";
    std::string word;
    if (!term.as_binary(word) || word.empty() || word.size() > width ||
        word.find_first_not_of("01") != std::string::npos)
        throw std::logic_error("expected concrete bit vector");
    word.insert(0, width - word.size(), '0');
    return word;
}

z3::expr constant(z3::context &ctx, const std::string &digits) {
    auto size = static_cast<unsigned>(digits.size());
    auto bits = std::make_unique<bool[]>(size);
    for (unsigned i = 0; i < size; ++i)
        bits[i] = digits[size - 1 - i] == '1';
    return ctx.bv_val(size, bits.get());
}

z3::expr equals(const z3::expr &term, const std::string &digits) {
    if (term.is_bool()) return digits == "1" ? term : !term;
    return term == constant(term.ctx(), digits);
}
} // namespace

Trace Encoder::trace(const z3::model &solution, int end) const {
    Trace frames;
    for (int t = 0; t <= end; ++t) {
        auto &frame = frames.emplace_back();
        for (auto group : {&inputs, &registers}) {
            for (const auto &[name, type] : *group) {
                auto term = solution.eval(value(name, t), true);
                frame.emplace_back(name, digits(term, type.width));
            }
        }
        if (t) continue;
        for (const auto &[name, word] : wordPlaces) {
            const auto &[accesses, place] = word;
            const auto start = stored(*accesses, addressOf(*accesses->memory, place), 0);
            frame.emplace_back(name, digits(solution.eval(start, true), accesses->type.width));
        }
    }
    for (const auto &[name, accesses] : memories)
        if (accesses.large) addWords(frames, name, solution);
    return frames;
}

Trace Encoder::driven(const z3::model &solution, int end) const {
    Trace frames;
    for (int t = 0; t <= end && !model.inouts.empty(); ++t) {
        auto &frame = frames.emplace_back();
        for (const auto &[name, port] : model.inouts)
            if (port.driven)
                frame.emplace_back(name, digits(solution.eval(eval(*port.driven, t), true),
                                                port.type.width));
    }
    return frames;
}

// The words of a large memory that the path reads or writes. Following the writes with values
// is much faster than a term for each word and sample.
void Encoder::addWords(Trace &frames, const std::string &name, const z3::model &solution) const {
    const auto &accesses = memories.at(name);
    const auto &memory = *accesses.memory;
    const int end = static_cast<int>(frames.size()) - 1;
    const auto size = accesses.first.domain(0).bv_size();
    auto valueOf = [&](const z3::expr &term, unsigned width) {
        return digits(solution.eval(term, true), width);
    };
    std::map<std::string, std::string> words;
    auto use = [&](const Port &port) {
        if (solution.eval(port.enabled, true).is_true())
            words.try_emplace(valueOf(port.address, size));
    };
    for (const auto &[load, port] : loads)
        if (load.second <= end &&
            std::get<Access>(model.expressions.at(load.first).value).memory == name)
            use(port);
    for (int t = 0; t < end; ++t)
        for (const auto &write : memory.writes)
            use(portOf(write, memory, t));
    std::map<std::string, std::string> names;
    for (auto &[address, word] : words) {
        const auto first = accesses.first(constant(ctx, address));
        word = valueOf(accesses.initial ? eval(*accesses.initial, 0) : first, accesses.type.width);
        auto &text = names[address] = name;
        std::size_t place = 0;
        for (const auto &[low, high] : memory.ranges) {
            const auto count = std::max(std::bit_width(static_cast<unsigned>(high - low)), 1);
            const auto index = std::stoll(address.substr(place, count), nullptr, 2) + low;
            text += "[" + std::to_string(index) + "]";
            place += count;
        }
    }
    for (int t = 0; t <= end; ++t) {
        for (const auto &[address, word] : words)
            frames[static_cast<std::size_t>(t)].emplace_back(names.at(address), word);
        if (t == end) break;
        for (const auto &write : memory.writes) {
            const auto &port = portOf(write, memory, t);
            if (!solution.eval(port.enabled, true).is_true()) continue;
            auto &word = words.at(valueOf(port.address, size));
            auto before = constant(ctx, word);
            if (accesses.type.width == 1) before = truth(before);
            word = valueOf(updated(before, write.update, eval(write.update.rhs, t),
                                   accesses.type.width, t),
                           accesses.type.width);
        }
    }
}

std::vector<Pulse> Encoder::pulses(const z3::model &solution, int end) const {
    std::vector<Pulse> result;
    for (int t = 0; t <= end; ++t)
        for (int moment = 0; moment < moments; ++moment)
            for (const auto &name : resetInputs())
                if (solution.eval(pulse(name, t, moment), true).is_true())
                    result.push_back({name, t, moment});
    return result;
}

std::vector<UnknownRead> Encoder::unknownReads(const z3::model &solution, int end) const {
    std::vector<UnknownRead> result;
    if (model.outsideReads.empty()) return result;
    std::vector<ExprId> conditions;
    for (const auto &p : model.properties)
        for (auto attempt : p.attempts())
            if (attempt->disable) conditions.push_back(*attempt->disable);
    // The condition of any other read may depend on a signal without a driver.
    const auto needed = model.needed();
    const auto inDisable = model.readBy(std::move(conditions));
    for (int t = 0; t <= end; ++t)
        for (std::size_t i = 0; i < model.outsideReads.size(); ++i) {
            const auto &read = model.outsideReads[i];
            if (t < read.firstSample || !needed.at(read.value)) continue;
            auto width = model.expressions.at(read.value).type.width;
            auto add = [&](const std::string &moment) {
                const auto chosen = solution.eval(unknown(i, t, moment), true);
                result.push_back({i, t, digits(chosen, width), moment});
            };
            if (solution.eval(truth(eval(read.condition, t)), true).is_true()) add({});
            // Whether an X can reach these is not worth a question.
            if (!read.comparison.empty() && inDisable[read.value])
                std::ranges::for_each(otherMoments(t), add);
        }
    return result;
}

z3::expr Encoder::matches(const UnknownRead &read) const {
    return equals(unknown(read.read, read.sample, read.moment), read.digits);
}

z3::expr Encoder::matches(const Frame &frame, int t, bool inputs, bool states) const {
    auto result = ctx.bool_val(true);
    for (const auto &[name, digits] : frame) {
        if (!(model.inputs.contains(name) ? inputs : states)) continue;
        const auto word = model.largeWord(name);
        if (!word) {
            result = result && equals(value(name, t), digits);
            continue;
        }
        const auto &accesses = memories.at(word->memory);
        const auto address = portOf(*accesses.memory, *word, t).address;
        result = result && equals(stored(accesses, address, t), digits);
    }
    return result;
}
} // namespace native
