// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace native {

// Expressions own their data. No slang AST or solver object survives in the model.
struct BitType {
    unsigned width;
    bool isSigned;
    int left = 0, right = 0;
};

using ExprId = std::size_t;
struct Literal {
    // Raw bit pattern in unsigned decimal, including for signed constants.
    std::string decimal;
};
struct Unary {
    enum Op { Not, Convert, SignExtend, Past, Negate, Invert, ReduceAnd, ReduceOr, ReduceXor } op;
    ExprId operand;
};
struct Binary {
    enum Op {
        And,
        Or,
        Equal,
        NotEqual,
        Add,
        Subtract,
        BitAnd,
        BitOr,
        BitXor,
        Less,
        LessEqual,
        Greater,
        GreaterEqual
    } op;
    ExprId left, right;
};
// The rightmost declared index always denotes the least significant bit.
struct BitIndex {
    ExprId selector;
    int right;
    bool ascending;
};
struct Select {
    ExprId operand;
    unsigned offset;
    std::optional<BitIndex> index = std::nullopt;
};
struct Concat {
    std::vector<ExprId> parts;
    unsigned repeat = 1;
};
struct Mux {
    ExprId condition, yes, no;
};
// Any value at each sample, for the read at this position in Model::outsideReads.
struct Unknown {
    std::size_t read;
};
struct Expr {
    BitType type;
    std::variant<bool, std::string, Literal, Unary, Binary, Select, Concat, Mux, Unknown> value;
};

struct Update {
    std::string state;
    ExprId guard, rhs;
    unsigned offset;
    std::optional<BitIndex> index = std::nullopt;
};

// Constant assignments made while an input has its active level, with or without
// a clock edge.
struct AsyncReset {
    std::string input;
    bool level;
    std::vector<Update> updates;
};

// A memory read whose address can select no word. Simulation then returns X.
struct OutsideRead {
    std::string memory;
    ExprId value, condition;
    // 1 if the address contains $past, which has no sample to read at 0.
    int firstSample;
};

struct TimedTest {
    int offset;
    ExprId test;
};
using Sequence = std::vector<TimedTest>;

struct Property {
    enum Kind { Assert, Assume, Cover } kind;
    std::string id;
    Sequence lhs, rhs;
    // Current input values cancel an attempt from its first sample through its
    // last. Between edges only pulses on asynchronous resets are modeled. A pulse
    // on another input could cancel more attempts, never expose a failure or a hit.
    std::optional<ExprId> disable = std::nullopt;

    bool hasAntecedent() const { return kind == Assert && !lhs.empty(); }
    int triggerOffset() const { return lhs.empty() ? 0 : lhs.back().offset; }
    int duration() const { return triggerOffset() + rhs.back().offset; }
    int firstCheck() const {
        return kind == Cover ? duration() : triggerOffset() + rhs.front().offset;
    }
};

struct Model {
    std::string top;
    std::map<std::string, BitType> inputs, states;
    std::vector<Expr> expressions;
    std::map<std::string, ExprId> initial;
    // Output ports can expose a child's register under a different name.
    std::map<std::string, std::string> storage;
    // Derived signals have no free initial value and never appear in state traces.
    std::map<std::string, ExprId> definitions;
    void checkDependencies() const;
    bool usesPast(ExprId id) const;
    bool readsState(ExprId id) const;
    bool isConstant(ExprId id) const;
    // Reads that can leave a memory: all of them, or only those inside $past.
    std::set<std::size_t> outsideReadsOf(ExprId id, bool previous) const;
    // The value at sample 0 if the initial values alone determine it, up to 64 bits.
    std::optional<std::uint64_t> valueAtStart(ExprId id) const;
    std::set<std::string> wiresOf(ExprId id) const;
    // The scalar input an expression copies (true) or inverts (false).
    std::optional<std::pair<std::string, bool>> inputLevel(ExprId id) const;
    // True for an OR of terms that each follow one input along one path. Such a
    // term takes no value other than its old and new ones while inputs settle.
    bool hasSingleInputTerms(ExprId id) const;
    // All operands refer to the old frame. Apply enabled writes in source order.
    std::vector<Update> updates;
    std::vector<AsyncReset> resets;
    std::vector<OutsideRead> outsideReads;
    std::vector<Property> properties;

    template <typename T> ExprId add(BitType type, T value) {
        expressions.emplace_back(type, std::move(value));
        return expressions.size() - 1;
    }
    const BitType &signal(const std::string &name) const {
        auto it = inputs.find(name);
        return it == inputs.end() ? states.at(name) : it->second;
    }
    bool hasDelayedAssumptions() const {
        for (const auto &p : properties)
            if (p.kind == Property::Assume && p.duration() > 0) return true;
        return false;
    }
    bool hasDisable() const {
        for (const auto &p : properties)
            if (p.disable) return true;
        return false;
    }
    bool hasVectors() const {
        for (const auto *group : {&inputs, &states})
            for (const auto &[name, type] : *group)
                if (type.width > 1) return true;
        return false;
    }
};

// Binary digits in declaration order. Preserve width and all leading zeros.
using Frame = std::vector<std::pair<std::string, std::string>>;
using Trace = std::vector<Frame>;
// The input leaves its level and returns to it before this sample's clock edge.
struct Pulse {
    std::string input;
    int sample;
};
// An index in Model::outsideReads and the value that the solver chose for it.
struct UnknownRead {
    std::size_t read;
    int sample;
    std::string digits;
};
struct Finding {
    Trace trace;
    std::vector<Pulse> pulses;
    // The witness needs these values. It holds for any value of the other reads.
    std::vector<UnknownRead> unknownReads;
    int checkedSamples = 0;
    std::optional<Stop> stop;
};
struct Result {
    int firstIllegal = -1;
    std::optional<Stop> pathStop;
    std::vector<Finding> findings;
};

Model readDesign(const std::string &top, const std::string &source);
enum class SearchMode { Properties, Antecedents };
Result search(const Model &model, int depth, const Budget &budget,
              SearchMode mode = SearchMode::Properties);
int report(const Model &model, int depth, const Result &result, const Options &options,
           const std::filesystem::path &dir, const Result *antecedents);

} // namespace native
