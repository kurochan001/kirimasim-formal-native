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

// One index of a memory word.
struct Subscript {
    int lower, upper; // The declared range.
    std::variant<int, ExprId> value;
};

// The words that the indices of an access can select. One word if all of them are constant.
class Words {
  public:
    // The words in the order of the variable indices, the last of which changes first.
    std::vector<std::string> names;
    Access access;

    static std::string name(const std::string &base, int index);
    static Words indexed(const Model &model, const std::string &base,
                         const std::vector<Subscript> &subscripts);
    ExprId read(Model &model) const;
    ExprId enable(Model &model, ExprId guard, unsigned position) const;

  private:
    struct Choice {
        ExprId address;
        // The indices that the address can select, perhaps none. Not set if every bit pattern
        // of the address, including the sign bit, selects a word. The words then follow the
        // bit patterns.
        std::optional<std::vector<int>> indices;
        unsigned count;
        // Set if some addresses select no word. Such a write has no effect and such a read
        // returns an unknown value.
        bool incomplete;
        // How many words follow each other with the same index.
        std::size_t stride = 1;
    };
    BitType type;
    std::vector<Choice> choices;

    ExprId selects(Model &model, const Choice &choice, unsigned position) const;
    ExprId pick(Model &model, std::size_t dimension, std::size_t first,
                std::optional<ExprId> unknown) const;
};

// An access to a memory of Model::large, with the condition for indices that select a word if
// others are possible.
struct LargeAccess {
    Access access;
    std::optional<ExprId> inside;

    static LargeAccess indexed(Model &model, const std::string &base,
                               const std::vector<Subscript> &subscripts);
    ExprId read(Model &model) const;
};

} // namespace native::frontend
