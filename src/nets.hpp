// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <map>
#include <optional>
#include <set>
#include <slang/numeric/SVInt.h>
#include <vector>

namespace slang::ast {
class Expression;
class InstanceSymbol;
class Scope;
class Symbol;
} // namespace slang::ast

namespace native::frontend {
// Finds the signals that can be Z and those that can have several drivers for this reason. A
// driver is off while its value is Z. This looks at whole signals and at the form of the
// expressions, so it can find too many, but none is missing.
class Nets {
    using Symbol = slang::ast::Symbol;
    using Expression = slang::ast::Expression;

    // A driver of some bits of a signal: an expression or a port of a child.
    struct Driver {
        const Expression *value = nullptr;
        const Symbol *port = nullptr;
    };
    std::map<const Symbol *, std::vector<Driver>> drivers;
    // What an inout port of a child is connected to, and the same for outputs that are nets.
    std::map<const Symbol *, const Expression *> connected, outputs;
    std::set<const Symbol *> inouts, driven, open, several;

    struct Finder;
    bool canBeOff(const Expression &value) const;
    bool canBeOff(const Driver &driver) const;
    // Whether something is behind a driver. An inout port of a child can be without one.
    bool drives(const Driver &driver) const;
    // Whether simulation joins an output of a child with a net that it is connected to.
    bool joins(const Symbol *output, const Symbol &net) const;
    // Work out the other sets from the drivers and the inout ports.
    void settle(const slang::ast::Scope &top);

  public:
    void read(const slang::ast::Scope &top,
              const std::vector<const slang::ast::InstanceSymbol *> &interfaces);
    // Whether the module of a port shares a net with what is outside. This is also so for an
    // output if the net has other drivers. Simulation then has their value in the module too.
    bool isInout(const Symbol &port) const { return inouts.contains(&port); }
    // Whether something in the module of an inout port, or in a child of it, drives the port.
    bool isDriven(const Symbol &port) const { return driven.contains(&port); }
    // Whether some bit of a signal can be Z. Reading it gives an X.
    bool canFloat(const Symbol &signal) const { return open.contains(&signal); }
    // Whether the value of a signal depends on which of its drivers are on.
    bool isShared(const Symbol &signal) const { return several.contains(&signal); }
    // The signals for which one of these holds. None of them can pass on a clock.
    std::set<const Symbol *> all() const;
    // The value of a literal or of a constant with a name, and whether it has a Z in it.
    static std::optional<slang::SVInt> wordOf(const Expression &value);
    static bool hasZ(const Expression &value);
    // A net that takes the value of its driver as it is.
    static bool isWire(const Symbol &symbol);
};
} // namespace native::frontend
