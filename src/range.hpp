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

// The place of a selection with an index that is not constant, as in q[i] or q[i +: 4]. It
// counts elements, which are single bits or, with several dimensions, wider.
struct Moving {
    BitIndex index;
    unsigned width;
    // Where the lowest selected element can lie in a value of "size" elements, also before and
    // after it.
    Range places;
    unsigned size;

    Moving(const Model &model, ExprId selector, int right, bool ascending, unsigned width,
           unsigned size);

    // Whether every value of the index selects only elements that exist.
    bool inside() const;
    // The places with at least one element in the value, and those of them with only some.
    std::vector<int> touching() const;
    std::vector<int> partial() const;
    // The place for each bit pattern of the index if all of them select an element.
    std::vector<int> all(const Model &model) const;
    // Whether the index selects this place, and whether it selects one with all elements in
    // the value.
    ExprId at(Model &model, int place) const;
    ExprId wholly(Model &model) const;

  private:
    bool covers(int place) const;
    // The value of the index for a place.
    int value(int place) const;
};

} // namespace native::frontend
