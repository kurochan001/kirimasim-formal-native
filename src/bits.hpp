// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "range.hpp"

namespace native::frontend {

// The value of a combinational signal, kept for each bit as one bit of an expression.
// A bit without a value stays empty. It never gets a placeholder that could reach a
// verdict. Offset 0 is the least significant bit.
class Bits {
    struct Source {
        ExprId expr;
        unsigned bit;
        bool operator==(const Source &) const = default;
    };
    std::vector<std::optional<Source>> bits;

    // The end of the bits from "first" on that come from consecutive bits of one expression.
    unsigned runEnd(unsigned first) const;

  public:
    explicit Bits(unsigned width) : bits(width) {}
    bool known(unsigned offset, unsigned width) const;
    void assign(unsigned offset, unsigned width, ExprId value);
    // Assign the bits that an index selects. Those outside the signal are dropped.
    void assign(Model &model, const Moving &part, ExprId value);
    // Take the values of "yes" where the condition holds. A bit needs a value on both paths.
    void merge(Model &model, BitType type, ExprId condition, const Bits &yes);
    ExprId read(Model &model, BitType type, unsigned offset) const;
};

} // namespace native::frontend
