// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "nets.hpp"
#include "hierarchy.hpp"
#include <algorithm>
#include <slang/ast/ASTVisitor.h>
#include <slang/ast/expressions/AssignmentExpressions.h>
#include <slang/ast/expressions/ConversionExpression.h>
#include <slang/ast/expressions/LiteralExpressions.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/expressions/OperatorExpressions.h>
#include <slang/ast/expressions/SelectExpressions.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/ast/symbols/InstanceSymbols.h>
#include <slang/ast/symbols/MemberSymbols.h>
#include <slang/ast/symbols/ParameterSymbols.h>
#include <slang/ast/symbols/PortSymbols.h>
#include <slang/ast/types/NetType.h>
#include <utility>

namespace native::frontend {
using namespace slang::ast;

// Collects the drivers of all signals.
struct Nets::Finder : ASTVisitor<Finder, VisitFlags::AllGood> {
    Nets &nets;
    explicit Finder(Nets &nets) : nets(nets) {}

    void drive(const Expression &left, const Driver &driver) {
        left.visit(makeVisitor([&](auto &, const ValueExpressionBase &e) {
            nets.drivers[&Hierarchy::signal(e.symbol)].push_back(driver);
        }));
    }
    void handle(const ContinuousAssignSymbol &symbol) {
        if (auto assign = symbol.getAssignment().as_if<AssignmentExpression>())
            drive(assign->left(), {&assign->right()});
    }
    void handle(const NetSymbol &net) {
        if (auto value = net.getInitializer()) nets.drivers[&net].push_back({value});
    }
    // A generate block that is not taken stays in the tree.
    void handle(const GenerateBlockSymbol &block) {
        if (!block.isUninstantiated) visitDefault(block);
    }
    void handle(const InstanceSymbol &child) {
        ports(child.body);
        for (auto symbol : child.body.getPortList()) {
            auto port = symbol->as_if<PortSymbol>();
            auto connection = port ? child.getPortConnection(*port) : nullptr;
            auto e = connection ? connection->getExpression() : nullptr;
            if (!e || !port->internalSymbol) continue;
            const auto &inside = Hierarchy::signal(*port->internalSymbol);
            if (port->direction == ArgumentDirection::In)
                nets.drivers[&inside].push_back({e});
            else if (auto assign = e->as_if<AssignmentExpression>()) {
                drive(assign->left(), {nullptr, &inside});
                if (port->direction == ArgumentDirection::InOut)
                    nets.connected[&inside] = &assign->left();
                else if (isWire(inside))
                    nets.outputs[&inside] = &assign->left();
            }
        }
        child.body.visit(*this);
    }
    void ports(const InstanceBodySymbol &body) {
        for (auto symbol : body.getPortList())
            if (auto port = symbol->as_if<PortSymbol>();
                port && port->direction == ArgumentDirection::InOut && port->internalSymbol)
                nets.inouts.insert(port->internalSymbol);
    }
};

std::optional<slang::SVInt> Nets::wordOf(const Expression &value) {
    if (auto n = value.as_if<IntegerLiteral>()) return n->getValue();
    if (auto n = value.as_if<UnbasedUnsizedIntegerLiteral>()) return n->getValue();
    auto ref = value.as_if<ValueExpressionBase>();
    if (!ref) return std::nullopt;
    const slang::ConstantValue *constant = nullptr;
    if (auto parameter = ref->symbol.as_if<ParameterSymbol>()) constant = &parameter->getValue();
    if (auto item = ref->symbol.as_if<EnumValueSymbol>()) constant = &item->getValue();
    return constant && constant->isInteger() ? std::optional(constant->integer()) : std::nullopt;
}

bool Nets::hasZ(const Expression &value) {
    const auto word = wordOf(value);
    if (!word || !word->hasUnknown()) return false;
    for (slang::bitwidth_t i = 0; i < word->getBitWidth(); ++i)
        if ((*word)[static_cast<int>(i)].value == slang::logic_t::Z_VALUE) return true;
    return false;
}

bool Nets::canBeOff(const Expression &value) const {
    if (hasZ(value)) return true;
    if (auto ref = value.as_if<ValueExpressionBase>())
        return open.contains(&Hierarchy::signal(ref->symbol));
    if (auto c = value.as_if<ConditionalExpression>())
        return canBeOff(c->left()) || canBeOff(c->right());
    if (auto c = value.as_if<ConcatenationExpression>())
        return std::ranges::any_of(c->operands(), [&](auto part) { return canBeOff(*part); });
    if (auto r = value.as_if<ReplicationExpression>()) return canBeOff(r->concat());
    if (auto c = value.as_if<ConversionExpression>()) return canBeOff(c->operand());
    if (auto s = value.as_if<ElementSelectExpression>()) return canBeOff(s->value());
    if (auto s = value.as_if<RangeSelectExpression>()) return canBeOff(s->value());
    if (auto s = value.as_if<MemberAccessExpression>()) return canBeOff(s->value());
    return false;
}

bool Nets::canBeOff(const Driver &driver) const {
    if (driver.value) return canBeOff(*driver.value);
    return inouts.contains(driver.port) ? driven.contains(driver.port) : open.contains(driver.port);
}

bool Nets::drives(const Driver &driver) const {
    return driver.value || !inouts.contains(driver.port) || driven.contains(driver.port);
}

bool Nets::joins(const Symbol *output, const Symbol &net) const {
    if (several.contains(&net)) return true;
    // Without a driver in the child only the others count.
    const auto inside = drivers.find(output);
    if (inside != drivers.end() &&
        std::ranges::any_of(inside->second, [&](const auto &one) { return drives(one); }))
        return false;
    return std::ranges::any_of(drivers.at(&net), [&](const auto &one) {
        return one.port != output && drives(one);
    });
}

void Nets::read(const Scope &top, const std::vector<const InstanceSymbol *> &interfaces) {
    Finder finder(*this);
    if (auto body = top.asSymbol().as_if<InstanceBodySymbol>()) finder.ports(*body);
    top.asSymbol().visit(finder);
    for (auto one : interfaces)
        one->visit(finder);
    settle(top);
    for (bool more = true; std::exchange(more, false);) {
        std::erase_if(outputs, [&](const auto &output) {
            bool result = false;
            output.second->visit(makeVisitor([&](auto &, const ValueExpressionBase &e) {
                result = result || joins(output.first, Hierarchy::signal(e.symbol));
            }));
            if (result) {
                inouts.insert(output.first);
                connected.insert(output);
                more = true;
            }
            return result;
        });
        if (more) settle(top);
    }
}

void Nets::settle(const Scope &top) {
    // An output that is joined with a net may no longer count as a driver.
    driven.clear();
    open.clear();
    auto isDriver = [&](const Driver &driver) { return drives(driver); };
    for (bool more = true; std::exchange(more, false);)
        for (auto port : inouts)
            if (auto found = drivers.find(port);
                !driven.contains(port) && found != drivers.end() &&
                std::ranges::any_of(found->second, isDriver))
                more = driven.insert(port).second;
    // Something outside the design drives a port of the top whenever the design does not.
    auto isOutside = [&](const Symbol *signal) {
        return signal->getParentScope() == &top && inouts.contains(signal);
    };
    for (bool more = true; std::exchange(more, false);) {
        for (const auto &[signal, all] : drivers)
            if (!open.contains(signal) && !isOutside(signal) &&
                std::ranges::any_of(all, [&](const auto &one) { return canBeOff(one); }))
                more = open.insert(signal).second;
        for (const auto &[port, outer] : connected)
            if (!open.contains(port) && canBeOff(*outer)) more = open.insert(port).second;
    }
    several = driven;
    for (const auto &[signal, all] : drivers)
        if (open.contains(signal) && std::ranges::count_if(all, isDriver) > 1)
            several.insert(signal);
}

std::set<const Symbol *> Nets::all() const {
    auto result = open;
    result.insert(several.begin(), several.end());
    return result;
}

bool Nets::isWire(const Symbol &symbol) {
    auto net = symbol.as_if<NetSymbol>();
    return net && (net->netType.netKind == NetType::Wire || net->netType.netKind == NetType::Tri) &&
           !net->getDriveStrength().first && !net->getDriveStrength().second;
}
} // namespace native::frontend
