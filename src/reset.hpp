// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native {
// An asynchronous reset that needs several levels at once, such as a multiplexer for a scan
// mode. It is active if every level of some product is present.
class ResetFunction {
    Products products;
    // The bits that it reads.
    std::vector<std::pair<std::string, unsigned>> bits;
    std::set<std::pair<std::string, unsigned>> registers;

    bool isActive(const Products &products, unsigned values) const;
    bool isPossible(const std::set<BitLevel> &product, unsigned values) const;

  public:
    // Throws if the reset could be active for a moment that the model does not show. While
    // registers change at an edge the inputs stay the same. With any fixed inputs the reset must
    // therefore be an OR of levels of registers. The inputs can change at any time, and each gate
    // sees that at a time of its own. What both levels of an input together could cause must
    // therefore also be possible with some inputs.
    ResetFunction(const Model &model, std::optional<Products> found);

    // Whether it is active with the initial values of the registers, whatever the inputs are.
    bool startsActive(const Model &model) const;
    // Products that give the same function, each with at most one register and no input twice.
    Products possible() const;
    // Each level that the function reads.
    std::vector<BitLevel> levels() const;
    // Whether both have the same value for all levels.
    bool equals(const Products &other) const;
};
} // namespace native
