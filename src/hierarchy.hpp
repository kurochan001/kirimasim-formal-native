// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <map>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <vector>

namespace slang::ast {
class AssignmentExpression;
class Expression;
class InstanceSymbol;
class ProceduralBlockSymbol;
class Scope;
class Statement;
class Symbol;
} // namespace slang::ast

namespace native::frontend {
void require(bool ok, const std::string &message);
std::string ident(std::string_view name);

// An operand that has to have a certain value.
struct Term {
    const slang::ast::Expression *expr;
    bool value;
};

// The parts of a block such as "if (!clk) q = d;". It is open while the signal has the value.
struct Latch {
    const slang::ast::Symbol *signal;
    bool value;
    const slang::ast::Statement *body;
};
std::string needsLatch(const std::string &clock);
std::optional<Latch> latchOf(const slang::ast::ProceduralBlockSymbol &block);

// Symbol identity matters: repeated instances share syntax and local names.
// Only this frontend table contains pointers into the elaborated design.
class Hierarchy {
    using Symbol = slang::ast::Symbol;
    using Scope = slang::ast::Scope;
    std::map<const Scope *, std::string> paths;
    std::map<const Symbol *, std::string> aliases;
    // The clocks and every signal that only passes one on, with the position of the clock.
    std::map<const Symbol *, std::size_t> ticks;

    void findClock(const Scope &top);
    void connect(const slang::ast::InstanceSymbol &child);
    void instances(const Symbol &symbol, const std::string &path);
    void collect(const Scope &scope, const std::string &path);

  public:
    // The signal that an entry of a modport stands for, and any other symbol itself.
    static const Symbol &signal(const Symbol &symbol);
    // Whether a signal belongs to an interface. Every module that has the interface may
    // assign it.
    static bool shared(const Symbol &symbol);

    // The inputs of the top that are clocks, and then the gated clocks, each after the one that
    // it comes from. Every port of a child that connects to one has its name here.
    std::vector<Clock> clocks;
    // A gated clock has an edge at those of its source at which all enables have their value.
    struct Gate {
        std::size_t source;
        std::vector<Term> enables;
        const slang::ast::Expression *logic;
    };
    std::map<std::size_t, Gate> gates;
    // The input behind a clock.
    std::size_t inputOf(std::size_t clock) const;
    bool isLogicOfClock(const slang::ast::Expression &expr) const;

    std::vector<const Symbol *> members;
    std::set<const Symbol *> inputs;
    std::set<const Symbol *> childOutputs;
    std::map<const Symbol *, const slang::ast::Expression *> childInputs;
    // Outputs that do not share one value with a whole signal of the parent. The connection
    // is a continuous assignment from the port.
    std::vector<std::pair<const Symbol *, const slang::ast::AssignmentExpression *>> connections;

    void read(const Scope &top);
    std::optional<std::size_t> clockOf(const Symbol &symbol) const;
    bool isClock(const Symbol &symbol) const { return clockOf(symbol).has_value(); }
    bool contains(const Scope *scope) const { return paths.contains(scope); }
    std::string name(const Symbol &symbol) const;
    std::string label(const Symbol &symbol) const;
    std::string path(const Symbol &symbol) const;
};
} // namespace native::frontend
