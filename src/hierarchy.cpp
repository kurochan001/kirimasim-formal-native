// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "hierarchy.hpp"
#include "place.hpp"
#include <slang/ast/expressions/AssignmentExpressions.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/ast/symbols/CompilationUnitSymbols.h>
#include <slang/ast/symbols/InstanceSymbols.h>
#include <slang/ast/symbols/MemberSymbols.h>
#include <slang/ast/symbols/PortSymbols.h>
#include <slang/ast/types/Type.h>
#include <stdexcept>

namespace native::frontend {
using namespace slang::ast;
using std::string;

void require(bool ok, const string &message) {
    if (!ok) throw std::invalid_argument(message);
}
string ident(std::string_view s) {
    require(!s.empty() && !(s.front() >= '0' && s.front() <= '9') &&
                s.find_first_not_of(
                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") ==
                    std::string_view::npos,
            "expected a simple identifier");
    return string(s);
}

const Symbol &Hierarchy::signal(const Symbol &symbol) {
    auto entry = symbol.as_if<ModportPortSymbol>();
    if (!entry) return symbol;
    require(entry->internalSymbol,
            "expected a modport that lists signals by name: " + string(symbol.name));
    return *entry->internalSymbol;
}

bool Hierarchy::shared(const Symbol &symbol) {
    auto scope = signal(symbol).getParentScope();
    while (scope && (scope->asSymbol().kind == SymbolKind::GenerateBlock ||
                     scope->asSymbol().kind == SymbolKind::GenerateBlockArray))
        scope = scope->asSymbol().getParentScope();
    auto body = scope ? scope->asSymbol().as_if<InstanceBodySymbol>() : nullptr;
    return body && body->getDefinition().definitionKind == DefinitionKind::Interface;
}

string Hierarchy::name(const Symbol &symbol) const {
    const auto &found = signal(symbol);
    if (auto it = aliases.find(&found); it != aliases.end()) return it->second;
    return path(found);
}

string Hierarchy::path(const Symbol &symbol) const {
    auto path = paths.find(symbol.getParentScope());
    require(path != paths.end(),
            "expected a signal in the top module or its instances: " + string(symbol.name));
    return path->second + ident(symbol.name);
}

string Hierarchy::label(const Symbol &symbol) const {
    auto id = ident(symbol.name);
    auto scope = symbol.getParentScope();
    while (scope && scope->asSymbol().kind == SymbolKind::StatementBlock) {
        const auto &parent = scope->asSymbol();
        if (!parent.name.empty()) id = ident(parent.name) + "." + id;
        scope = parent.getParentScope();
    }
    auto it = paths.find(scope);
    require(it != paths.end(), "expected a label inside an elaborated instance");
    return it->second + id;
}

bool Hierarchy::isClock(const Symbol &symbol) const {
    const auto &found = signal(symbol);
    auto it = aliases.find(&found);
    return it != aliases.end() ? it->second == "clk"
                               : found.name == "clk" && inputs.contains(&found);
}

static void checkPort(const PortSymbol &p) {
    Place place(p.location);
    require(p.isAnsiPort && !p.hasInitializer() && p.internalSymbol &&
                p.internalSymbol->name == p.name &&
                (p.direction == ArgumentDirection::In || p.direction == ArgumentDirection::Out),
            "only simple ANSI ports");
    ident(p.name);
}

// Whether both types number their bits in the same way, also with several dimensions.
static bool sameBits(const Type &a, const Type &b) {
    const auto range = a.getFixedRange();
    return a.isSigned() == b.isSigned() && a.getBitWidth() == b.getBitWidth() &&
           range == b.getFixedRange() && (range.fullWidth() == a.getBitWidth() || a.isMatching(b));
}

void Hierarchy::connect(const InstanceSymbol &child) {
    Place place(child.location);
    require(child.isModule() || child.isInterface(), "expected an instance of a module or an "
                                                     "interface");
    for (auto symbol : child.body.getPortList()) {
        // slang resolves each name that goes through such a port, such as "bus.valid".
        if (symbol->kind == SymbolKind::InterfacePort) continue;
        auto p = symbol->as_if<PortSymbol>();
        require(p, "expected a simple module port");
        checkPort(*p);
        auto connection = child.getPortConnection(*p);
        auto e = connection ? connection->getExpression() : nullptr;
        if (!e) {
            // Nothing reads an output that is left open.
            require(p->direction == ArgumentDirection::Out,
                    "unconnected input: " + string(p->name));
            continue;
        }
        Place connected(e->sourceRange);
        if (p->direction == ArgumentDirection::In) {
            auto n = e->as_if<ValueExpressionBase>();
            const bool clock = n && isClock(n->symbol);
            if (clock || p->name == "clk") {
                require(clock && p->getType().getBitWidth() == 1,
                        "child clock must be connected to clk");
                aliases.emplace(p->internalSymbol, "clk");
                inputs.insert(p->internalSymbol);
            } else {
                childInputs.emplace(p->internalSymbol, e);
            }
            continue;
        }
        // Keep one state value, with the parent's visible name, if both sides agree.
        auto a = e->as_if<AssignmentExpression>();
        require(a, "expected a signal for the output " + string(p->name));
        auto dest = a->left().as_if<NamedValueExpression>();
        if (!dest ||
            (dest->symbol.kind != SymbolKind::Net && dest->symbol.kind != SymbolKind::Variable) ||
            !sameBits(*dest->type, p->getType())) {
            connections.emplace_back(p->internalSymbol, a);
            continue;
        }
        require(!inputs.contains(&dest->symbol) && !childInputs.contains(&dest->symbol) &&
                    childOutputs.insert(&dest->symbol).second,
                "conflicting child output drivers");
        aliases.emplace(p->internalSymbol, name(dest->symbol));
    }
}

void Hierarchy::instances(const Symbol &symbol, const string &path) {
    if (auto child = symbol.as_if<InstanceSymbol>()) {
        connect(*child);
        collect(child->body, path + ".");
        return;
    }
    // slang lists the elements from the lowest index on, whatever the declaration says.
    const auto &array = symbol.as<InstanceArraySymbol>();
    auto index = array.range.lower();
    for (auto element : array.elements)
        instances(*element, path + "[" + std::to_string(index++) + "]");
}

void Hierarchy::collect(const Scope &scope, const string &path) {
    require(paths.emplace(&scope, path).second, "repeated elaborated scope");
    for (const auto &s : scope.members()) {
        if (s.kind == SymbolKind::Port || s.kind == SymbolKind::InterfacePort ||
            s.kind == SymbolKind::Modport || s.kind == SymbolKind::StatementBlock ||
            s.kind == SymbolKind::Genvar)
            continue;
        if (s.kind == SymbolKind::Instance || s.kind == SymbolKind::InstanceArray) {
            instances(s, path + ident(s.name));
        } else if (auto block = s.as_if<GenerateBlockSymbol>()) {
            if (!block->isUninstantiated)
                collect(*block, path + ident(block->getExternalName()) + ".");
        } else if (auto array = s.as_if<GenerateBlockArraySymbol>()) {
            auto base = path + ident(array->getExternalName());
            for (auto entry : array->entries) {
                if (entry->isUninstantiated) continue;
                auto index = entry->getArrayIndex();
                require(index && index->as<int>().has_value(), "invalid generate index");
                collect(*entry, base + "[" + std::to_string(*index->as<int>()) + "].");
            }
        } else {
            members.push_back(&s);
        }
    }
}

void Hierarchy::read(const Scope &top) {
    bool clock = false;
    for (const auto &s : top.members()) {
        Place place(s.location);
        require(s.kind != SymbolKind::InterfacePort,
                "expected no interface as a port of the top module");
        if (auto p = s.as_if<PortSymbol>()) {
            checkPort(*p);
            if (p->direction == ArgumentDirection::In) {
                inputs.insert(p->internalSymbol);
                if (p->name == "clk") clock = true;
            }
        }
    }
    require(clock, "missing input clk");
    collect(top, "");
}
} // namespace native::frontend
