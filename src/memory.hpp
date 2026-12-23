// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native::frontend {

// Inclusive bounds of all values representable by a variable subscript.
// A packed bit select must fit its declaration for every value.
std::pair<int, int> indexRange(BitType type, int lower, int upper);

// True exactly if the address has this value, which its type must be able to represent.
ExprId selects(Model &model, ExprId address, std::int64_t index);

// A constant selection contains a single word. Dynamic selections are indexed
// by the raw address bits, including the sign bit for signed addresses.
struct Words {
    std::vector<std::string> names;
    std::optional<ExprId> address;
    // Set if some addresses select no word. Such a write has no effect and such
    // a read returns an unknown value. Holds the index of each name in "names".
    std::vector<int> indices = {};
    std::string memory = {};

    static std::string name(const std::string &base, int index);
    static Words indexed(const std::string &base, int lower, int upper, ExprId address,
                         BitType type);
    ExprId read(Model &model) const;
    ExprId enable(Model &model, ExprId guard, unsigned position) const;

  private:
    ExprId selects(Model &model, unsigned position) const;
};

} // namespace native::frontend
