// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// Scalar, single-clock BMC. All unsupported AST shapes must stop before solving.
#include "model.hpp"
#include <slang/ast/Compilation.h>
#include <slang/ast/types/Type.h>
#include <slang/diagnostics/DiagnosticEngine.h>
#include <slang/diagnostics/TextDiagnosticClient.h>
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/AssignmentExpressions.h>
#include <slang/ast/expressions/CallExpression.h>
#include <slang/ast/expressions/ConversionExpression.h>
#include <slang/ast/expressions/LiteralExpressions.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/expressions/OperatorExpressions.h>
#include <slang/ast/statements/ConditionalStatements.h>
#include <slang/ast/statements/MiscStatements.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/ast/symbols/CompilationUnitSymbols.h>
#include <slang/ast/symbols/InstanceSymbols.h>
#include <slang/ast/symbols/PortSymbols.h>
#include <slang/ast/symbols/VariableSymbols.h>
#include <slang/syntax/SyntaxTree.h>
#include <iostream>
#include <memory>
#include <set>
#include <stdexcept>
#include <string_view>

namespace native {
namespace {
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
const Expression &atom(const AssertionExpr &a) {
    // isNullExpr only says that the expression is constant false, which we handle as a literal.
    auto simple = a.as_if<SimpleAssertionExpr>();
    require(simple && !simple->repetition, "unsupported property expression");
    return simple->expr;
}

struct Reader {
    Model model;
    const Scope *top = nullptr;
    std::set<string> labels;
    std::map<string, const Statement *> driver;

    ExprId add(Expr expr) {
        model.expressions.push_back(std::move(expr));
        return model.expressions.size() - 1;
    }

    // Signals are keyed by name, which is unique only among the top body's own members:
    // pk::g or $unit::g may share a name with a local signal.
    string nameOf(const Expression &e) const {
        auto n = e.as_if<NamedValueExpression>();
        require(n != nullptr, "expected a scalar signal");
        require(n->symbol.getParentScope() == top,
                "only signals declared in the top module: " + string(n->symbol.name));
        return ident(n->symbol.name);
    }
    void clockOf(const TimingControl &tc) const {
        auto c = tc.as_if<SignalEventControl>();
        require(c && !c->iffCondition && c->edge == EdgeKind::PosEdge && nameOf(c->expr) == "clk",
                "only @(posedge clk) is supported");
    }

    ExprId expression(const Expression &e, bool past = false) {
        require(e.type->isIntegral() && e.type->getBitWidth() == 1, "only one-bit expressions");
        BitType type{1, e.type->isSigned()};
        if (auto n = e.as_if<IntegerLiteral>()) {
            auto v = n->getValue();
            require(!v.hasUnknown() && v.getBitWidth() == 1, "X/Z or non-scalar literal");
            return add({type, v.as<unsigned>().value() == 1});
        }
        if (e.as_if<NamedValueExpression>()) {
            auto name = nameOf(e);
            require(name != "clk" && (model.inputs.contains(name) || model.states.contains(name)),
                    "unknown signal or clock used as data: " + name);
            return add({type, name});
        }
        if (auto c = e.as_if<ConversionExpression>())
            return add({type, Unary{Unary::Convert, expression(c->operand(), past)}});
        if (auto u = e.as_if<UnaryExpression>()) {
            require(u->op == UnaryOperator::LogicalNot || u->op == UnaryOperator::BitwiseNot,
                    "unsupported unary operation");
            return add({type, Unary{Unary::Not, expression(u->operand(), past)}});
        }
        if (auto b = e.as_if<BinaryExpression>()) {
            auto left = expression(b->left(), past);
            auto right = expression(b->right(), past);
            switch (b->op) {
                case BinaryOperator::LogicalAnd:
                case BinaryOperator::BinaryAnd:
                    return add({type, Binary{Binary::And, left, right}});
                case BinaryOperator::LogicalOr:
                case BinaryOperator::BinaryOr:
                    return add({type, Binary{Binary::Or, left, right}});
                case BinaryOperator::Equality:
                    return add({type, Binary{Binary::Equal, left, right}});
                case BinaryOperator::Inequality:
                case BinaryOperator::BinaryXor:
                    return add({type, Binary{Binary::NotEqual, left, right}});
                default:
                    break;
            }
        }
        if (auto call = e.as_if<CallExpression>()) {
            require(past && call->isSystemCall() && call->getSubroutineName() == "$past" &&
                        call->arguments().size() == 1,
                    "only $past(x) in a next-cycle consequent");
            return add({type, Unary{Unary::Past, expression(*call->arguments()[0])}});
        }
        throw std::invalid_argument("unsupported RTL expression");
    }

    // Every RHS sees the pre-edge frame. Later NBAs override only under their guard.
    void lower(const Statement &s, const Statement *process, ExprId guard) {
        if (auto block = s.as_if<BlockStatement>()) {
            require(block->blockKind == StatementBlockKind::Sequential, "parallel block");
            lower(block->body, process, guard);
        } else if (auto list = s.as_if<StatementList>()) {
            for (auto child : list->list)
                lower(*child, process, guard);
        } else if (auto branch = s.as_if<ConditionalStatement>()) {
            require(branch->conditions.size() == 1 && !branch->conditions[0].pattern,
                    "unsupported conditional");
            auto cond = expression(*branch->conditions[0].expr);
            lower(branch->ifTrue, process, add({{1, false}, Binary{Binary::And, guard, cond}}));
            if (branch->ifFalse) {
                auto neg = add({{1, false}, Unary{Unary::Not, cond}});
                lower(*branch->ifFalse, process,
                      add({{1, false}, Binary{Binary::And, guard, neg}}));
            }
        } else if (auto st = s.as_if<ExpressionStatement>()) {
            auto a = st->expr.as_if<AssignmentExpression>();
            require(a && a->isNonBlocking() && !a->timingControl && !a->isCompound(),
                    "expected nonblocking assignment without delay");
            auto key = nameOf(a->left());
            require(model.states.contains(key), "assignment to non-state signal");
            auto [it, added] = driver.emplace(key, process);
            require(added || it->second == process, "multiple drivers for " + key);
            model.updates.push_back({key, guard, expression(a->right())});
        } else
            throw std::invalid_argument("unsupported sequential statement");
    }
    void property(const BlockStatement &block) {
        auto a = block.body.as_if<ConcurrentAssertionStatement>();
        require(a && block.blockSymbol && (!a->ifTrue || a->ifTrue->kind == StatementKind::Empty) &&
                    !a->ifFalse,
                "expected a labelled assertion without actions");
        auto id = ident(block.blockSymbol->name);
        require(!id.starts_with("_assert_") && !id.starts_with("_cover_") &&
                    !id.starts_with("_assume_"),
                "reserved property label");
        require(labels.insert(id).second, "duplicate property label");
        auto c = a->propertySpec.as_if<ClockingAssertionExpr>();
        require(c != nullptr, "explicit property clock required");
        clockOf(c->clocking);
        Property::Kind kind;
        switch (a->assertionKind) {
            case AssertionKind::Assert:
                kind = Property::Assert;
                break;
            case AssertionKind::Assume:
                kind = Property::Assume;
                break;
            case AssertionKind::CoverProperty:
                kind = Property::Cover;
                break;
            default:
                throw std::invalid_argument("unsupported property kind");
        }
        if (auto b = c->expr.as_if<BinaryAssertionExpr>()) {
            bool next = b->op == BinaryAssertionOperator::NonOverlappedImplication;
            require((next && kind == Property::Assert) ||
                        (b->op == BinaryAssertionOperator::OverlappedImplication &&
                         kind != Property::Cover),
                    "unsupported temporal operator");
            model.properties.push_back(
                {kind, id, expression(atom(b->left)), expression(atom(b->right), next), next});
        } else
            model.properties.push_back({kind, id, std::nullopt, expression(atom(c->expr)), false});
    }
    void read(const InstanceBodySymbol &body) {
        top = &body;
        std::set<string> inputs;
        std::vector<const Statement *> blocks;
        std::vector<const BlockStatement *> properties;
        // slang records this declaration in the compilation, not as a member of the body.
        require(body.getCompilation().getDefaultDisable(body) == nullptr,
                "default disable iff is not supported");
        for (auto &s : body.members()) {
            if (auto p = s.as_if<PortSymbol>()) {
                require(p->isAnsiPort && !p->hasInitializer() && p->internalSymbol &&
                            p->internalSymbol->name == p->name &&
                            (p->direction == ArgumentDirection::In ||
                             p->direction == ArgumentDirection::Out),
                        "only simple ANSI ports");
                if (p->direction == ArgumentDirection::In) inputs.insert(ident(p->name));
            }
        }
        require(inputs.contains("clk"), "missing input clk");
        for (auto &s : body.members()) {
            if (s.kind == SymbolKind::Port || s.kind == SymbolKind::StatementBlock) continue;
            if (s.kind == SymbolKind::Net || s.kind == SymbolKind::Variable) {
                auto &v = s.as<ValueSymbol>();
                require(v.getType().isIntegral() && v.getType().getBitWidth() == 1,
                        "expected scalar: " + string(s.name));
                auto n = ident(s.name);
                if (inputs.contains(n)) {
                    require(!v.getInitializer(), "input initializer");
                    if (n != "clk") model.inputs.emplace(n, BitType{1, v.getType().isSigned()});
                    continue;
                }
                require(s.kind == SymbolKind::Variable, "only scalar registers are supported");
                model.states.emplace(n, BitType{1, v.getType().isSigned()});
                if (auto init = v.getInitializer()) {
                    while (auto c = init->as_if<ConversionExpression>())
                        init = &c->operand();
                    require(init->as_if<IntegerLiteral>() != nullptr,
                            "literal initializer required");
                    model.initial.emplace(n, expression(*init));
                }
                continue;
            }
            auto p = s.as_if<ProceduralBlockSymbol>();
            require(p, "unsupported module member: " + string(s.name));
            auto &b = p->getBody();
            if (auto st = b.as_if<TimedStatement>()) {
                require(p->procedureKind == ProceduralBlockKind::AlwaysFF ||
                            p->procedureKind == ProceduralBlockKind::Always,
                        "expected always_ff or always");
                clockOf(st->timing);
                blocks.push_back(&st->stmt);
            } else if (auto labelled = b.as_if<BlockStatement>()) {
                require(p->isFromAssertion, "only module-level concurrent properties");
                properties.push_back(labelled);
            } else
                throw std::invalid_argument("clocked RTL or labelled SVA required");
        }

        // Resolve every expression after collecting declarations, even on unreachable paths.
        auto enabled = add({{1, false}, true});
        for (auto block : blocks)
            lower(*block, block, enabled);
        require(driver.size() == model.states.size(), "undriven state");
        bool target = false;
        for (auto block : properties) {
            property(*block);
            if (model.properties.back().kind != Property::Assume) target = true;
        }
        require(target, "no assertions or cover goals");
    }
};
} // namespace

Model readDesign(const std::string &top, const std::string &source) {
    Reader reader;
    reader.model.top = ident(top);
    auto tree = slang::syntax::SyntaxTree::fromFile(source);
    require(bool(tree), "cannot read source");
    Compilation design;
    design.addSyntaxTree(*tree);
    auto &root = design.getRoot();
    // hasIssuedErrors() counts semantic errors only. Parse and preprocessor errors, such as
    // a missing include file, are found by issuing every diagnostic.
    slang::DiagnosticEngine engine(*design.getSourceManager());
    auto text = std::make_shared<slang::TextDiagnosticClient>();
    engine.addClient(text);
    engine.issue(design.getAllDiagnostics());
    if (engine.getNumErrors() > 0) std::cerr << text->getString();
    require(engine.getNumErrors() == 0 && !design.hasIssuedErrors() && !design.hasFatalErrors(),
            "slang rejected source");
    require(root.topInstances.size() == 1 && root.topInstances.front()->name == top,
            "expected exactly one matching top");
    reader.read(root.topInstances.front()->body);
    return std::move(reader.model);
}
} // namespace native
