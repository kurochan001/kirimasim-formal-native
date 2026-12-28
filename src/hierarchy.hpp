// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include "nets.hpp"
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
    bool operator==(const Term &) const = default;
};

// The parts of a block such as "if (!clk) q = d;". It is open while the bit has the value.
struct Latch {
    Bit signal;
    bool value;
    const slang::ast::Statement *body;
};
std::string needsLatch(const std::string &clock, const std::string &hint = "");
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
    // The bit that each clock is, by its position.
    std::vector<Bit> bits;
    const Symbol *root = nullptr;
    // The outputs that get a first value where the port is declared.
    std::map<const Symbol *, const slang::ast::PortSymbol *> outputsWithValue;

    void checkPort(const slang::ast::PortSymbol &port);
    void findClock(const Scope &top);
    const Symbol *find(const std::string &name) const;
    bool chainHasValue(std::size_t clock) const;
    void connect(const slang::ast::InstanceSymbol &child);
    void fromOutside(const slang::ast::InstanceSymbol &interface, std::string_view modport);
    void collect(const Scope &scope, const std::string &path);

  public:
    // The signal that an entry of a modport stands for, and any other symbol itself.
    static const Symbol &signal(const Symbol &symbol);
    // Whether a signal belongs to an interface. Every module that has the interface may
    // assign it.
    static bool shared(const Symbol &symbol);

    // The names of the signals that keep one value for the whole run, and these signals.
    std::set<std::string> held;
    std::set<const Symbol *> stable;
    // Those that are no inputs of the top. Whatever reads such a signal finds a value with its
    // path as the name. What drives it has another name, and nothing reads that one.
    std::set<const Symbol *> fixed;
    bool isFixed(const Symbol &symbol) const { return fixed.contains(&signal(symbol)); }
    static constexpr std::string_view driver = "!driver";
    // The bits of them that select the clocks. The first bit is the highest one of a choice, and
    // each choice belongs to one mode. In a mode every clock has at most one source.
    std::vector<Bit> selects;
    std::vector<std::size_t> modes;
    std::size_t modeCount = 1;

    // The inputs of the top that are clocks, or bits of them, and then the gated clocks and
    // those that a register makes, each after the one that it comes from. A clock has an entry
    // for each of its sources, and behind a register one for each mode.
    std::vector<Clock> clocks;
    // A gated clock has an edge at those of its source at which all enables have their value.
    struct Gate {
        std::size_t source;
        std::vector<Term> enables;
        const slang::ast::Expression *logic;
        // Or the bit of a register that is the clock. It has an edge where the source makes it
        // change.
        std::optional<Bit> state;
        // The modes in which this is the source of the clock.
        std::set<std::size_t> modes;
        // Whether something can take the clock from a wire, which gets its first value only
        // after the start.
        bool passes = false;
        // Whether the clock keeps its level in these modes. The source is any input then.
        bool never = false;
        // Whether logic joins several clocks here, as in (a & on_a) | (b & on_b). The clock has
        // one entry for each of them in one mode, and it is high if any of them is.
        bool joins = false;
        // The entry for the other edge if that one starts the pulses of a gate and this one ends
        // them. The source has the edge that goes back, and there is an edge only after the other.
        std::optional<std::size_t> pulse = std::nullopt;
        // How a message ends if --stable could make this a clock with one source.
        std::string hint = "";
    };
    std::map<std::size_t, Gate> gates;
    // All entries for the same edge of the same clock.
    std::vector<std::size_t> variantsOf(std::size_t clock) const;
    // Those that count in a mode. There are several only behind logic that joins clocks, and none
    // if the clock has no edge there.
    std::vector<std::size_t> inMode(std::size_t clock, std::size_t mode) const;
    // The modes in which an entry counts.
    std::set<std::size_t> modesOf(std::size_t clock) const;
    // The input behind a clock.
    std::size_t inputOf(std::size_t clock) const;
    // The last register, joined clock or input behind a clock, or the clock itself.
    std::size_t baseOf(std::size_t clock) const;
    // The gates from a clock to the register or the input that gives it its edges.
    std::vector<std::size_t> gatesOf(std::size_t clock) const;
    // How many registers lie between the input and a clock.
    int stepsOf(std::size_t clock) const;
    // Whether the clock keeps its level in the modes of this entry.
    bool isNever(std::size_t clock) const;
    // Whether each edge of the first clock is also one of the second.
    bool comesFrom(std::size_t clock, std::size_t source) const;
    // Whether some register is a clock.
    bool hasStates() const;
    // Whether the clock is a register or copies one, so that the model has its value.
    bool hasValue(std::size_t clock) const;

    std::vector<const Symbol *> members;
    std::set<const Symbol *> inputs;
    // The ports of the top with interfaces, which slang makes.
    std::map<std::string, const slang::ast::InterfacePortSymbol *> interfaces;
    std::set<const Symbol *> childOutputs;
    std::map<const Symbol *, const slang::ast::Expression *> childInputs;
    // Outputs that do not share one value with a whole signal of the parent. The connection
    // is a continuous assignment from the port.
    std::vector<std::pair<const Symbol *, const slang::ast::AssignmentExpression *>> connections;
    Nets nets;
    // The inout ports of the top.
    std::set<const Symbol *> outside;
    // The inout ports of children that something inside drives. They pass this on to the
    // expression in the parent. Its value is in childInputs.
    std::map<const Symbol *, const slang::ast::AssignmentExpression *> inouts;

    void read(const Scope &top);
    std::optional<std::size_t> clockOf(const Bit &bit) const;
    std::optional<std::size_t> clockOf(const slang::ast::Expression &expr) const;
    // The bit that an expression selects, if it is a constant place in a signal.
    std::optional<Bit> bitOf(const slang::ast::Expression &expr) const;
    // The first entry for one edge of the clock at this position, if anything uses this edge.
    std::optional<std::size_t> edgeOf(std::size_t clock, bool rising) const;
    // Whether some bit of a signal is a clock without a value. No bit of it has one then.
    bool isClock(const Symbol &symbol) const;
    // Whether an assignment to the expression writes only signals with clocks.
    bool drivesClocks(const slang::ast::Expression &left) const;
    bool contains(const Scope *scope) const { return paths.contains(scope); }
    std::string name(const Symbol &symbol) const;
    std::string readAs(const Symbol &symbol) const {
        return isFixed(symbol) ? path(signal(symbol)) : name(symbol);
    }
    // The first value of a variable, or null.
    const slang::ast::Expression *firstValueOf(const slang::ast::ValueSymbol &variable) const;
    std::string label(const Symbol &symbol) const;
    std::string path(const Symbol &symbol) const;
    // The name of the instance or generate block around it, or nothing in the top module.
    std::string scopeOf(const Symbol &symbol) const;
};
} // namespace native::frontend
