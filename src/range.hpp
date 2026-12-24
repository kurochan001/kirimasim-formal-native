// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <cstdint>
#include <vector>

namespace native::frontend {

// The values that an index can take, as far as its expression shows. Each is "low" plus a
// multiple of "step", which is 0 for a single value. Beyond 62 bits the bounds stop at
// 2^62 and only say that no bound is known. No declared range comes near them.
struct Range {
    std::int64_t low, high, step;

    // The values from "first" to "last", in ascending order.
    std::vector<int> within(int first, int last) const;
};

Range rangeOf(BitType type);
Range rangeOf(const Model &model, ExprId id);

// The place of a part select with an index that is not constant, as in q[i] or q[i +: 4].
struct Moving {
    BitIndex index;
    unsigned width;
    // Where the lowest selected bit can lie in a signal of "size" bits, before and after it too.
    Range places;
    unsigned size;

    Moving(const Model &model, ExprId selector, int right, bool ascending, unsigned width,
           unsigned size);

    // Whether every value of the index selects only bits that exist.
    bool inside() const;
    // The places with at least one bit in the signal, and those of them with only some.
    std::vector<int> touching() const;
    std::vector<int> partial() const;
    // Whether the index selects this place, and whether it selects one with all bits in the
    // signal.
    ExprId at(Model &model, int place) const;
    ExprId wholly(Model &model) const;

  private:
    bool covers(int place) const;
    // The value of the index for a place.
    int value(int place) const;
};

} // namespace native::frontend
