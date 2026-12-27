// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <cstddef>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace native {
// Where the parts of concatenations begin. Some have thousands of them.
class ConcatParts {
    std::unordered_map<ExprId, std::vector<unsigned>> known;

  public:
    // The part with this bit and the place of the bit in it.
    std::pair<ExprId, unsigned> find(const Model &model, ExprId id, unsigned bit);
};

// For each of these signals, which are names in expressions, whether some bit of it can matter
// for one of the roots. As for Cycles, a bit does not matter only if this also holds with an X.
std::vector<bool> bitsReadBy(const Model &model, const std::vector<ExprId> &roots,
                             const std::vector<ExprId> &signals);

// Combinational signals can depend on each other through different bits only, as y does in
// assign y = {y[2:0] & b, a}. Such a cycle settles in simulation, because each bit has its value
// once the bits before it have theirs. This finds groups of neighboring bits that do not depend
// on themselves and gives each group a definition that reads just the bits it needs.
//
// A bit of a result counts as known only when simulation knows it. So the sum of two vectors
// needs every bit of both, because one X there makes all bits of the sum X.
class Cycles {
  public:
    struct Part {
        unsigned offset, width;
    };

  private:
    Model &model;
    // The expressions on a cycle through whole signals, or between two of these.
    std::vector<bool> open;
    std::vector<bool> constant;
    // The branch of a "? :" with a constant condition.
    std::unordered_map<ExprId, std::optional<bool>> chosen;
    // The first place of each expression in "levels". It has one for each bit and one for the
    // whole. The level is the largest number of definitions in a row that a value depends on.
    std::unordered_map<ExprId, std::size_t> places;
    std::vector<int> levels;
    std::map<std::string, std::vector<Part>, std::less<>> parts;

    struct Bit {
        ExprId id;
        unsigned offset;
    };
    unsigned widthOf(ExprId id) const { return model.expressions.at(id).type.width; }
    int &levelOf(const Bit &bit) { return levels[places.at(bit.id) + bit.offset]; }
    std::optional<bool> choice(ExprId id);
    ConcatParts concats;
    template <typename Visit> void needs(const Bit &bit, Visit visit);
    void follow(const Bit &root);

    // The names of the groups, and what the expressions become once everything is built.
    std::map<std::string, std::vector<std::pair<Part, ExprId>>, std::less<>> names;
    std::map<std::tuple<ExprId, unsigned, unsigned>, ExprId> slices;
    std::map<ExprId, Expr> edits;
    ExprId select(ExprId id, unsigned offset, unsigned width);
    ExprId slice(ExprId id, unsigned offset, unsigned width);
    void settle(ExprId id);

  public:
    // Throws CombinationalCycle if a bit depends on itself, or if the signals are too large.
    explicit Cycles(Model &model);
    // The signals on cycles and their groups, from the lowest bit.
    const std::map<std::string, std::vector<Part>, std::less<>> &signals() const { return parts; }
    // Replace the definition of each of these signals by one for each group. The function gives
    // the names of the groups, which all have to be new unless a signal has only one.
    void split(const std::function<std::string(const std::string &, const Part &)> &nameOf);
};
} // namespace native
