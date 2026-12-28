// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native::frontend {

// The value of a combinational signal, kept for each bit as one bit of an expression.
// A bit without a value stays empty. It never gets a placeholder that could reach a
// verdict. Offset 0 is the least significant bit.
class Bits {
    struct Source {
        ExprId expr;
        unsigned bit;
        // Where this does not hold, the bit has no value. Only a block that can hold a value
        // has such bits.
        std::optional<ExprId> only = std::nullopt;
        bool operator==(const Source &) const = default;
    };
    std::vector<std::optional<Source>> bits;

    // The end of the bits from "first" on that come from consecutive bits of one expression, or
    // that have no value.
    unsigned runEnd(unsigned first) const;
    void limit(unsigned offset, unsigned width, ExprId condition);

  public:
    explicit Bits(unsigned width) : bits(width) {}
    bool known(unsigned offset, unsigned width) const;
    bool empty(unsigned offset, unsigned width) const;
    void assign(unsigned offset, unsigned width, ExprId value);
    // Assign the bits only where the condition holds. Those without a value stay without one,
    // since an index may select others, or keep the condition if the block can hold a value.
    void assign(Model &model, unsigned offset, unsigned width, ExprId condition, ExprId value,
                bool holds = false);
    // Take the values of "yes" where the condition holds. A bit needs a value on both paths,
    // unless the block can hold one. Only an X leads to a path that is "idle". What has no value
    // there gets that of the other path, but still depends on the condition.
    struct Idle {
        bool yes = false, no = false;
    };
    void merge(Model &model, BitType type, ExprId condition, const Bits &yes, bool holds,
               Idle idle);
    ExprId read(Model &model, BitType type, unsigned offset) const;
    // Bits that have a value only where a condition holds, or never.
    struct Gap {
        unsigned offset, width;
        std::optional<ExprId> only;
    };
    std::vector<Gap> gaps(unsigned offset, unsigned width) const;
};

} // namespace native::frontend
