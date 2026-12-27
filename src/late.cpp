// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "late.hpp"
#include <algorithm>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace native {
void LateReads::add(std::optional<int> step) {
    // A large design has thousands of processes, so look only at what this one has added.
    std::set<std::string> written;
    for (; seenUpdates < model.updates.size(); ++seenUpdates) {
        const auto &update = model.updates[seenUpdates];
        if (step && update.process == steps.size() && writers[update.state].insert(*step).second)
            written.insert(update.state);
    }
    steps.push_back(step.value_or(std::numeric_limits<int>::max()));
    auto pass = [&](const AsyncReset &reset, const std::string &source) {
        if (const auto writer = writers.find(source); writer != writers.end())
            for (const auto &update : reset.updates)
                resets[update.state].insert(*writer->second.begin() + 1);
    };
    for (; seenResets < model.resets.size(); ++seenResets)
        for (const auto &source : model.resets[seenResets].sources) {
            resetsFrom[source.signal].push_back(seenResets);
            pass(model.resets[seenResets], source.signal);
        }
    for (const auto &name : written)
        if (const auto found = resetsFrom.find(name); found != resetsFrom.end())
            for (auto reset : found->second)
                pass(model.resets[reset], name);
}

ExprId LateReads::typed(ExprId id, const BitType &type) {
    const auto &own = model.expressions.at(id).type;
    if (own.width == type.width && own.isSigned == type.isSigned) return id;
    return model.add(type, Unary{Unary::Convert, id});
}

ExprId LateReads::part(ExprId id, unsigned offset, unsigned width) {
    if (!offset && width == model.expressions.at(id).type.width) return id;
    return model.add({width, false, static_cast<int>(width) - 1, 0}, Select{id, offset});
}

// The register after one write whose guard is true.
ExprId LateReads::written(ExprId word, const Update &update, const BitType &type) {
    const auto width = model.expressions.at(update.rhs).type.width;
    if (width == type.width) return typed(update.rhs, type);
    if (!update.index) {
        Concat parts;
        const auto end = update.offset + width;
        if (end < type.width) parts.parts.push_back(part(word, end, type.width - end));
        parts.parts.push_back(update.rhs);
        if (update.offset) parts.parts.push_back(part(word, 0, update.offset));
        return model.add(type, std::move(parts));
    }
    // The guard is true only if the index selects bits of the register.
    const auto selector = model.expressions.at(update.index->selector).type;
    const unsigned size = std::max(selector.width, 32u) + 1;
    const BitType place{size, true, static_cast<int>(size) - 1, 0};
    const auto index = model.add(place, Unary{selector.isSigned ? Unary::SignExtend
                                                                : Unary::Convert,
                                              update.index->selector});
    const auto right = model.add(
        place, Unary{Unary::SignExtend,
                     model.add({32, true, 31, 0},
                               Literal{std::to_string(static_cast<std::uint32_t>(
                                   update.index->right))})});
    const auto distance = update.index->ascending ? Binary{Binary::Subtract, right, index}
                                                  : Binary{Binary::Subtract, index, right};
    const auto offset = typed(model.add(place, distance), {size, false, place.left, 0});
    const BitType plain{type.width, false, static_cast<int>(type.width) - 1, 0};
    auto moved = [&](ExprId bits) {
        const auto wide = model.add(plain, Unary{Unary::Convert, bits});
        return model.add(plain, Binary{Binary::ShiftLeft, wide, offset});
    };
    const auto ones = width == 1
                          ? add(true)
                          : model.add({width, false, static_cast<int>(width) - 1, 0},
                                      Unary{Unary::Invert,
                                            model.add({width, false, static_cast<int>(width) - 1,
                                                       0}, Literal{"0"})});
    const auto rest = model.add(plain, Unary{Unary::Invert, moved(ones)});
    const auto kept = model.add(plain, Binary{Binary::BitAnd, typed(word, plain), rest});
    return typed(model.add(plain, Binary{Binary::BitOr, kept, moved(update.rhs)}), type);
}

ExprId LateReads::after(const std::string &name, int step) {
    const std::pair key{name, step};
    if (auto it = values.find(key); it != values.end()) return it->second;
    const auto type = model.states.at(name);
    auto result = model.add(type, name);
    // Adding expressions leaves the updates in place.
    for (const auto &update : model.updates) {
        // The process that is being read has no step here yet, and its own writes come later.
        if (update.state != name || update.process >= steps.size() ||
            steps[update.process] >= step)
            continue;
        const auto now = model.clocks.at(update.clock).now.value();
        const auto guard = add(Binary{Binary::And, now, update.guard});
        result = model.add(type, Mux{guard, written(result, update, type), result});
    }
    model.sharesTerms = true;
    values.emplace(key, result);
    return result;
}

// The result of a call can start the same call again, so this visits each expression once.
const std::set<std::string> &LateReads::startsOf(std::size_t read) {
    const auto [entry, isNew] = calls.try_emplace(read);
    if (!isNew) return entry->second;
    std::vector<ExprId> open;
    std::set<ExprId> seen;
    auto look = [&](const std::string &name) {
        if (auto it = model.definitions.find(name); it != model.definitions.end())
            open.push_back(it->second);
        else
            entry->second.insert(name);
    };
    std::ranges::for_each(model.outsideReads.at(read).starts, look);
    while (!open.empty()) {
        const auto id = open.back();
        open.pop_back();
        if (!seen.insert(id).second) continue;
        const auto &expr = model.expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value)) look(*name);
        if (auto access = std::get_if<Access>(&expr.value)) look(access->memory);
        if (auto unknown = std::get_if<Unknown>(&expr.value))
            std::ranges::for_each(model.outsideReads.at(unknown->read).starts, look);
        eachOperand(expr, [&](ExprId operand) { open.push_back(operand); });
    }
    return entry->second;
}

bool LateReads::dependsOn(ExprId id, int step, bool exactly) {
    const std::pair key{id, exactly ? step : -1 - step};
    if (auto it = known.find(key); it != known.end()) return it->second;
    const auto &expr = model.expressions.at(id);
    bool result = false;
    auto look = [&](const std::string &name) {
        for (const auto *changes : {&writers, &resets})
            if (auto it = changes->find(name); it != changes->end())
                result = result ||
                         (exactly ? it->second.contains(step) : *it->second.begin() <= step);
    };
    if (auto name = std::get_if<std::string>(&expr.value)) {
        auto definition = model.definitions.find(*name);
        if (definition == model.definitions.end()) {
            look(*name);
        } else {
            // Once a latch is closed, what comes later does not reach its output.
            const auto closed = latches.find(*name);
            const auto last =
                closed == latches.end() ? step : std::min(step, closed->second.step - 1);
            result = last >= 0 && (!exactly || last == step) &&
                     dependsOn(definition->second, last, exactly);
        }
    } else if (auto unknown = std::get_if<Unknown>(&expr.value)) {
        for (const auto &name : startsOf(unknown->read)) {
            result = result || name.empty();
            look(name);
        }
    } else if (auto access = std::get_if<Access>(&expr.value)) {
        look(access->memory);
    }
    eachOperand(expr, [&](ExprId operand) {
        result = result || dependsOn(operand, step, exactly);
    });
    known.emplace(key, result);
    return result;
}

ExprId LateReads::balanced() {
    if (model.balanced.empty()) {
        model.balanced = "balanced_clocks";
        while (model.states.contains(model.balanced) || model.inputs.contains(model.balanced) ||
               model.definitions.contains(model.balanced) ||
               model.splitInputs.contains(model.balanced) || model.large.contains(model.balanced))
            model.balanced += '_';
        model.states.emplace(model.balanced, BitType{1, false});
    }
    return add(model.balanced);
}

ExprId LateReads::changed(const std::string &name, int step) {
    const auto reset = resets.find(name);
    if (reset != resets.end() && *reset->second.begin() < step)
        throw std::invalid_argument("a process at a clock behind several registers reads a "
                                    "register that another one resets: " + name);
    return after(name, step);
}

// The value once everything before the step is over.
ExprId LateReads::all(int step, ExprId id) {
    if (!isEarly(id, step)) return id;
    return simulated(settled.try_emplace(step, step, true).first->second, id);
}

ExprId LateReads::wire(Reader &reader, const std::string &name, ExprId id) {
    const auto type = model.expressions.at(id).type;
    const auto definition = model.definitions.at(name);
    const auto latch = latches.find(name);
    const bool closed = latch != latches.end() && latch->second.step <= reader.step;
    const int step = closed ? latch->second.step : reader.step;
    if (!isEarly(definition, step)) return id;
    // This can take longer than any number of registers between two clocks.
    if (later.contains(name) && latch == latches.end())
        throw std::invalid_argument("a process at a clock from a register reads a signal that "
                                    "combinational logic assigns without blocking: " + name);
    if (!closed && reader.settled) return typed(simulated(reader, definition), type);
    // Such a latch is closed before anything behind the registers can follow.
    if (closed && latch->second.atOnce) return typed(all(step - 1, definition), type);
    // What changed before the last step has reached every wire since then.
    if (!dependsOn(definition, step - 1, true)) return typed(all(step, definition), type);
    // One value from before and one from after are too few if a block runs again because of what
    // it did before.
    if (recomputed.contains(name))
        throw std::invalid_argument("a process at a clock from a register reads a signal on a "
                                    "combinational cycle: " + name);
    if (shared.contains(name))
        throw std::invalid_argument("a process at a clock from a register reads a net that several "
                                    "drivers share: " + name);
    // The outputs of one block change together.
    const auto block = model.blocks.find(name);
    const auto key = block == model.blocks.end() ? name : "!" + std::to_string(block->second);
    auto &own = logic.try_emplace({key, step}, step).first->second;
    const auto next = typed(simulated(own, definition), type);
    const auto before = typed(all(step - 1, definition), type);
    auto &orders = closed ? closings : reader.orders;
    auto order = orders.find(key);
    if (order == orders.end()) {
        const auto open = add(Unknown{model.outsideReads.size()});
        order = orders.emplace(key, open).first;
        OutsideRead read{};
        read.value = open;
        read.condition = add(Unary{Unary::Not, balanced()});
        read.late = name;
        model.outsideReads.push_back(std::move(read));
    }
    return model.add(type, Mux{order->second, before, next});
}

ExprId LateReads::simulated(Reader &reader, ExprId id) {
    if (auto it = reader.simulated.find(id); it != reader.simulated.end()) return it->second;
    auto expr = model.expressions.at(id);
    auto result = id;
    if (auto name = std::get_if<std::string>(&expr.value)) {
        if (model.definitions.contains(*name))
            result = wire(reader, *name, id);
        else if (isEarly(id, reader.step))
            result = changed(*name, reader.step);
    } else if (auto unknown = std::get_if<Unknown>(&expr.value)) {
        auto read = model.outsideReads.at(unknown->read);
        if (!read.call.empty()) {
            // Several processes could each read the result of another call.
            if (isEarly(id, reader.step))
                throw std::invalid_argument("a process at a clock from a register reads a result "
                                            "after another call of the C function: " +
                                            read.function);
        } else if (read.late.empty()) {
            // The value was open before as well, but this one need not be the same.
            read.condition = simulated(reader, read.condition);
            result = read.value = model.add(expr.type, Unknown{model.outsideReads.size()});
            model.outsideReads.push_back(std::move(read));
        }
    } else {
        if (auto access = std::get_if<Access>(&expr.value); access && isEarly(id, reader.step))
            throw std::invalid_argument("a process at a clock from a register reads a memory with "
                                        "more than 16384 words: " + access->memory);
        bool changed = false;
        eachOperand(expr, [&](ExprId &operand) {
            const auto next = simulated(reader, operand);
            changed = changed || next != operand;
            operand = next;
        });
        if (changed) {
            result = model.add(expr.type, std::move(expr.value));
            copies.emplace_back(id, result);
        }
    }
    reader.simulated.emplace(id, result);
    return result;
}

// Keep the form of a condition, so that two branches still exclude each other.
ExprId LateReads::value(Reader &reader, ExprId id) {
    if (!isEarly(id, reader.step)) return id;
    if (auto it = reader.known.find(id); it != reader.known.end()) return it->second;
    auto expr = model.expressions.at(id);
    const auto binary = std::get_if<Binary>(&expr.value);
    const auto unary = std::get_if<Unary>(&expr.value);
    auto result = id;
    if ((binary && binary->op == Binary::And) || (unary && unary->op == Unary::Not)) {
        eachOperand(expr, [&](ExprId &operand) { operand = value(reader, operand); });
        result = model.add(expr.type, std::move(expr.value));
    } else {
        const auto now = typed(simulated(reader, id), expr.type);
        result = model.add(expr.type, Mux{balanced(), id, now});
    }
    reader.known.emplace(id, result);
    return result;
}
} // namespace native
