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
class InterfacePortSymbol;
class PortSymbol;
class ProceduralBlockSymbol;
class Scope;
class Statement;
class Symbol;
class ValueSymbol;
} // namespace slang::ast

namespace native::frontend {
void require(bool ok, const std::string &message);
std::string ident(std::string_view name);

// One bit of a signal. The places count from the right, and in an unpacked array from its
// leftmost element.
struct Bit {
    const slang::ast::Symbol *symbol;
    std::uint64_t place = 0;
    auto operator<=>(const Bit &) const = default;
};

// One bit of an expression that has to have a certain value.
struct Term {
    const slang::ast::Expression *expr;
    std::uint64_t place;
    bool value;
};

// The parts of a block such as "if (!clk) q = d;". It is open while the bit has the value.
struct Latch {
    Bit signal;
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
    // The clocks and every bit that only passes one on, with the position of the clock. If both
    // edges are in use, it is that of the first entry.
    std::map<Bit, std::size_t> ticks;
    const Symbol *root = nullptr;
    // The outputs that get a first value where the port is declared.
    std::map<const Symbol *, const slang::ast::PortSymbol *> outputsWithValue;

    void checkPort(const slang::ast::PortSymbol &port);
    void findClock(const Scope &top);
    void connect(const slang::ast::InstanceSymbol &child);
    void fromOutside(const slang::ast::InstanceSymbol &interface, std::string_view modport);
    void collect(const Scope &scope, const std::string &path);

  public:
    // The signal that an entry of a modport stands for, and any other symbol itself.
    static const Symbol &signal(const Symbol &symbol);
    // Whether a signal belongs to an interface. Every module that has the interface may
    // assign it.
    static bool shared(const Symbol &symbol);

    // The inputs of the top that are clocks, or bits of them, and then the gated clocks, each
    // after the one that it comes from.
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

    std::vector<const Symbol *> members;
    std::set<const Symbol *> inputs;
    // The ports of the top with interfaces, which slang makes.
    std::map<std::string, const slang::ast::InterfacePortSymbol *> interfaces;
    std::set<const Symbol *> childOutputs;
    std::map<const Symbol *, const slang::ast::Expression *> childInputs;
    // Outputs that do not share one value with a whole signal of the parent. The connection
    // is a continuous assignment from the port.
    std::vector<std::pair<const Symbol *, const slang::ast::AssignmentExpression *>> connections;

    void read(const Scope &top);
    std::optional<std::size_t> clockOf(const Bit &bit) const;
    std::optional<std::size_t> clockOf(const slang::ast::Expression &expr) const;
    // The entry for one edge of the clock at this position, if anything uses this edge.
    std::optional<std::size_t> edgeOf(std::size_t clock, bool rising) const;
    // Whether some bit of a signal is a clock. No bit of it has a value in the model then.
    bool isClock(const Symbol &symbol) const;
    // Whether an assignment to the expression writes only signals with clocks.
    bool drivesClocks(const slang::ast::Expression &left) const;
    bool contains(const Scope *scope) const { return paths.contains(scope); }
    std::string name(const Symbol &symbol) const;
    // The first value of a variable, or null.
    const slang::ast::Expression *firstValueOf(const slang::ast::ValueSymbol &variable) const;
    std::string label(const Symbol &symbol) const;
    std::string path(const Symbol &symbol) const;
    // The name of the instance or generate block around it, or nothing in the top module.
    std::string scopeOf(const Symbol &symbol) const;
};
} // namespace native::frontend
