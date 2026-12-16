// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <cstddef>
#include <filesystem>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace native {

// Expressions own their data. No slang AST or solver object survives in the model.
struct BitType {
    unsigned width;
    bool isSigned;
};

using ExprId = std::size_t;
struct Unary {
    enum Op { Not, Convert, Past } op;
    ExprId operand;
};
struct Binary {
    enum Op { And, Or, Equal, NotEqual } op;
    ExprId left, right;
};
struct Expr {
    BitType type;
    std::variant<bool, std::string, Unary, Binary> value;
};

struct Update {
    std::string state;
    ExprId guard, rhs;
};

struct Property {
    enum Kind { Assert, Assume, Cover } kind;
    std::string id;
    std::optional<ExprId> lhs;
    ExprId rhs;
    bool delayed;
};

struct Model {
    std::string top;
    std::map<std::string, BitType> inputs, states;
    std::vector<Expr> expressions;
    std::map<std::string, ExprId> initial;
    // All operands refer to the old frame. Apply enabled writes in source order.
    std::vector<Update> updates;
    std::vector<Property> properties;

    template <typename T> ExprId add(BitType type, T value) {
        expressions.emplace_back(type, std::move(value));
        return expressions.size() - 1;
    }
};

using Frame = std::vector<std::pair<std::string, bool>>;
using Trace = std::vector<Frame>;
struct Finding {
    Trace trace;
    int checkedSamples = 0;
    std::optional<Stop> stop;
};
struct Result {
    int firstIllegal = -1;
    std::optional<Stop> pathStop;
    std::vector<Finding> findings;
};

Model readDesign(const std::string &top, const std::string &source);
Result search(const Model &model, int depth, const Budget &budget);
int report(const Model &model, int depth, const Result &result, const Options &options,
           const std::filesystem::path &dir);

} // namespace native
