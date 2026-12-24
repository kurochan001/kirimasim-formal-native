// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native::frontend {

// Inclusive bounds of all values representable by a variable subscript.
// A packed bit select must fit its declaration for every value.
ExprId indexLiteral(Model &model, BitType type, std::int64_t index);

// True exactly if the address has this value, which its type must be able to represent.
ExprId selects(Model &model, ExprId address, std::int64_t index);

// The word for each bit pattern of the address, as a balanced tree of multiplexers.
ExprId choose(Model &model, ExprId address, std::vector<ExprId> words);

// A constant selection contains a single word. Dynamic selections are indexed
// by the raw address bits, including the sign bit for signed addresses.
struct Words {
    std::vector<std::string> names;
    std::optional<ExprId> address;
    // The index of each name in "names". Empty if they follow the bit patterns of the address.
    std::vector<int> indices = {};
    // Set if some addresses select no word. Such a write has no effect and such a read
    // returns an unknown value.
    bool incomplete = false;
    std::string memory = {};
    BitType type = {1, false};

    static std::string name(const std::string &base, int index);
    static Words indexed(const Model &model, const std::string &base, int lower, int upper,
                         ExprId address);
    ExprId read(Model &model) const;
    ExprId enable(Model &model, ExprId guard, unsigned position) const;

  private:
    ExprId selects(Model &model, unsigned position) const;
};

} // namespace native::frontend
