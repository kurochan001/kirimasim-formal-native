// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "reset.hpp"
#include <algorithm>
#include <iterator>
#include <ranges>
#include <stdexcept>

namespace native {
namespace {
void require(bool condition, const std::string &message) {
    if (!condition) throw std::invalid_argument(message);
}

std::pair<std::string, unsigned> bitOf(const BitLevel &level) { return {level.signal, level.bit}; }
} // namespace

bool ResetFunction::isActive(const Products &products, unsigned values) const {
    return std::ranges::any_of(products, [&](const auto &product) {
        return std::ranges::all_of(product, [&](const BitLevel &level) {
            const auto place = std::ranges::find(bits, bitOf(level)) - bits.begin();
            return (values >> place & 1) == level.level;
        });
    });
}

bool ResetFunction::isPossible(const std::set<BitLevel> &product, unsigned values) const {
    // While a register changes, both of its levels can be present.
    return std::ranges::all_of(product, [&](const BitLevel &level) {
        const auto place = std::ranges::find(bits, bitOf(level)) - bits.begin();
        return product.contains({level.signal, level.bit, !level.level}) ||
               (values >> place & 1) == level.level;
    });
}

ResetFunction::ResetFunction(const Model &model, std::optional<Products> found) {
    require(found.has_value(), "asynchronous reset must combine bits of inputs and registers with "
                               "and, or, not and ?:");
    products = std::move(*found);
    // An input that never changes cannot have both levels, not even for a moment.
    std::erase_if(products, [&](const auto &product) {
        return std::ranges::any_of(product, [&](const BitLevel &level) {
            return model.stable.contains(level.signal) &&
                   product.contains({level.signal, level.bit, !level.level});
        });
    });
    // The registers come first, so that the values of the inputs are the high bits.
    std::set<std::pair<std::string, unsigned>> inputs;
    for (const auto &product : products)
        for (const auto &level : product)
            (model.inputs.contains(level.signal) || model.stable.contains(level.signal)
                 ? inputs : registers).insert(bitOf(level));
    bits.assign(registers.begin(), registers.end());
    bits.insert(bits.end(), inputs.begin(), inputs.end());
    require(bits.size() <= 12, "an asynchronous reset can read at most 12 signals");
    const auto all = std::views::iota(0u, 1u << bits.size());
    require(std::ranges::adjacent_find(all, [&](unsigned a, unsigned b) {
                return isActive(products, a) != isActive(products, b);
            }) != all.end(),
            "an asynchronous reset must be able to change");

    const auto isRegister = [&](const BitLevel &level) {
        return registers.contains(bitOf(level));
    };
    const auto states = 1u << registers.size(), choices = 1u << inputs.size();
    std::vector<bool> reachable(states);
    for (unsigned state = 0; state < states; ++state)
        for (unsigned choice = 0; choice < choices && !reachable[state]; ++choice)
            reachable[state] = isActive(products, choice << registers.size() | state);
    for (const auto &product : products) {
        std::set<BitLevel> needed, given;
        std::ranges::partition_copy(product, std::inserter(needed, needed.end()),
                                    std::inserter(given, given.end()), isRegister);
        const auto changing = std::ranges::adjacent_find(given, {}, bitOf);
        if (changing != given.end()) {
            // The two levels of an input are both present only while it changes.
            for (unsigned state = 0; state < states; ++state)
                require(reachable[state] || !isPossible(needed, state),
                        "an asynchronous reset could be active for a moment while an input "
                        "changes: " + changing->signal);
            continue;
        }
        if (needed.size() < 2) continue;
        for (unsigned choice = 0; choice < choices; ++choice) {
            const auto values = choice << registers.size();
            if (!isActive({given}, values)) continue;
            // One of these levels must be enough with the same inputs.
            const bool covered = std::ranges::any_of(products, [&](const auto &other) {
                std::set<BitLevel> rest, wanted;
                std::ranges::partition_copy(other, std::inserter(rest, rest.end()),
                                            std::inserter(wanted, wanted.end()), isRegister);
                return rest.size() < 2 && std::ranges::includes(needed, rest) &&
                       isActive({wanted}, values);
            });
            const auto &first = *needed.begin(), &second = *std::next(needed.begin());
            require(covered, "an asynchronous reset cannot need two levels of registers at once: " +
                                 model.bitName(first.signal, first.bit) + ", " +
                                 model.bitName(second.signal, second.bit));
        }
    }
}

bool ResetFunction::startsActive(const Model &model) const {
    return std::ranges::all_of(std::views::iota(0u, 1u << bits.size()), [&](unsigned values) {
        for (std::size_t i = 0; i < bits.size(); ++i) {
            const auto initial = model.initial.find(bits[i].first);
            if (initial == model.initial.end()) continue;
            const bool start = model.constantBits(initial->second).value().at(bits[i].second);
            if (start != ((values >> i & 1) != 0)) return true;
        }
        return isActive(products, values);
    });
}

Products ResetFunction::possible() const {
    auto result = products;
    // The constructor has checked that others cover those with several registers.
    std::erase_if(result, [&](const auto &product) {
        return std::ranges::adjacent_find(product, {}, bitOf) != product.end() ||
               std::ranges::count_if(product, [&](const BitLevel &level) {
                   return registers.contains(bitOf(level));
               }) > 1;
    });
    return result;
}

std::vector<BitLevel> ResetFunction::levels() const {
    std::set<BitLevel> all;
    for (const auto &product : products)
        all.insert(product.begin(), product.end());
    return {all.begin(), all.end()};
}

bool ResetFunction::equals(const Products &other) const {
    for (const auto &product : other) {
        // With both levels of a bit this one never holds, and the constructor may have left it out.
        if (std::ranges::adjacent_find(product, {}, bitOf) != product.end()) continue;
        for (const auto &level : product)
            if (!std::ranges::contains(bits, bitOf(level))) return false;
    }
    for (unsigned values = 0; values < 1u << bits.size(); ++values)
        if (isActive(products, values) != isActive(other, values)) return false;
    return true;
}
} // namespace native
