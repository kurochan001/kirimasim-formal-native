// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// Single-clock BMC. All unsupported AST shapes must stop before solving.
#include "model.hpp"
#include "bits.hpp"
#include "cycles.hpp"
#include "helper.hpp"
#include "hierarchy.hpp"
#include "late.hpp"
#include "memory.hpp"
#include "place.hpp"
#include "property.hpp"
#include "range.hpp"
#include "reset.hpp"
#include <slang/ast/ASTVisitor.h>
#include <slang/ast/Compilation.h>
#include <slang/ast/Lookup.h>
#include <slang/ast/types/AllTypes.h>
#include <slang/ast/types/Type.h>
#include <slang/ast/types/NetType.h>
#include <slang/diagnostics/CompilationDiags.h>
#include <slang/diagnostics/DeclarationsDiags.h>
#include <slang/diagnostics/DiagnosticEngine.h>
#include <slang/diagnostics/LookupDiags.h>
#include <slang/diagnostics/TextDiagnosticClient.h>
#include <slang/ast/expressions/AssertionExpr.h>
#include <slang/ast/expressions/AssignmentExpressions.h>
#include <slang/ast/expressions/CallExpression.h>
#include <slang/ast/expressions/ConversionExpression.h>
#include <slang/ast/expressions/LiteralExpressions.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/expressions/OperatorExpressions.h>
#include <slang/ast/expressions/SelectExpressions.h>
#include <slang/ast/EvalContext.h>
#include <slang/ast/statements/ConditionalStatements.h>
#include <slang/ast/statements/LoopStatements.h>
#include <slang/ast/statements/MiscStatements.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/ast/symbols/CompilationUnitSymbols.h>
#include <slang/ast/symbols/InstanceSymbols.h>
#include <slang/ast/symbols/MemberSymbols.h>
#include <slang/ast/symbols/ParameterSymbols.h>
#include <slang/ast/symbols/PortSymbols.h>
#include <slang/ast/symbols/SubroutineSymbols.h>
#include <slang/ast/symbols/VariableSymbols.h>
#include <slang/syntax/AllSyntax.h>
#include <slang/parsing/Parser.h>
#include <slang/syntax/SyntaxTree.h>
#include <slang/text/SourceManager.h>
#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <iostream>
#include <iterator>
#include <limits>
#include <memory>
#include <ranges>
#include <set>
#include <stdexcept>
#include <string_view>

namespace native {
namespace {
using namespace slang::ast;
using std::string;

using frontend::ident;
using frontend::Place;
using frontend::require;

using SyntaxNodes = std::set<const slang::syntax::SyntaxNode *>;

// Each word of a memory is a register of its own, and each element of an input an input.
constexpr std::uint64_t maxWords = 16384, maxInputWords = 256;
constexpr unsigned maxIterations = 65536;
// Every tool has to support this width, says the standard.
constexpr int maxWidth = 65536;
constexpr auto tooManyWords = "at most 16384 memory words";
constexpr auto onlyPrints = "the action of a property can only print messages";
constexpr auto onlySomeSampled = "sampled functions in only some passes of a loop";
constexpr auto differentWords =
    "expected the same first value in all words of a memory with more than 16384 words: ";
constexpr auto onlyWords =
    "expected accesses to single words of a memory with more than 16384 words: ";
constexpr auto needsSingleSignals =
    "disable iff across samples requires an OR of terms that each follow one input or one register "
    "assigned at most once per edge";
constexpr auto openLatch = "expected a latch that is open until the edge of a clock";

// Digits of a constant that match any value: none, z and ? as in casez, or x as well.
enum class Wildcards { None, Z, XZ };

// Where a literal is written decides whether its digits x, z and ? are a pattern.
Wildcards wildcardsOf(const slang::syntax::SyntaxNode &parent,
                      const slang::syntax::SyntaxNode &child, Wildcards outer) {
    using slang::parsing::TokenKind;
    using slang::syntax::SyntaxKind;
    switch (parent.kind) {
        case SyntaxKind::ParenthesizedExpression:
        case SyntaxKind::ScopedName:
            return outer;
        case SyntaxKind::RangeList:
            return Wildcards::XZ;
        case SyntaxKind::WildcardEqualityExpression:
        case SyntaxKind::WildcardInequalityExpression:
            return &child == parent.as<slang::syntax::BinaryExpressionSyntax>().right
                       ? Wildcards::XZ
                       : Wildcards::None;
        case SyntaxKind::StandardCaseItem: {
            // The other child is the statement of the item, which is no literal.
            auto statement = parent.parent;
            if (!statement || statement->kind != SyntaxKind::CaseStatement) return Wildcards::None;
            const auto &s = statement->as<slang::syntax::CaseStatementSyntax>();
            if (s.matchesOrInside.kind == TokenKind::InsideKeyword ||
                s.caseKeyword.kind == TokenKind::CaseXKeyword)
                return Wildcards::XZ;
            return s.caseKeyword.kind == TokenKind::CaseZKeyword ? Wildcards::Z : Wildcards::None;
        }
        default:
            return Wildcards::None;
    }
}

// Who evaluates an expression: slang while it builds the design, a property, or the design
// itself while it runs. The value of a constant may only pass on its bits. Who evaluates it is
// then decided where something reads the constant.
// The driver of a net can also be Z where nothing changes its value.
enum class Evaluation { Elaboration, Constant, Property, Design, Driver };

// A parameter or a value of an enumeration that is declared with the value in this clause.
const slang::syntax::DeclaratorSyntax *constantWith(const slang::syntax::SyntaxNode &value) {
    using namespace slang::syntax;
    if (value.kind != SyntaxKind::EqualsValueClause || !value.parent) return nullptr;
    const auto declarator = value.parent->as_if<DeclaratorSyntax>();
    const auto list = declarator ? declarator->parent : nullptr;
    return list && (list->kind == SyntaxKind::ParameterDeclaration ||
                    list->kind == SyntaxKind::EnumType)
               ? declarator
               : nullptr;
}

// Whether the value of an expression of this kind is made of the bits of its operands.
bool passesBits(slang::syntax::SyntaxKind kind) {
    using slang::syntax::SyntaxKind;
    switch (kind) {
        case SyntaxKind::ParenthesizedExpression:
        case SyntaxKind::ConcatenationExpression:
        case SyntaxKind::MultipleConcatenationExpression:
        case SyntaxKind::AssignmentPatternExpression:
        case SyntaxKind::SimpleAssignmentPattern:
        case SyntaxKind::StructuredAssignmentPattern:
        case SyntaxKind::ReplicatedAssignmentPattern:
        case SyntaxKind::AssignmentPatternItem:
        case SyntaxKind::ScopedName:
            return true;
        default:
            return false;
    }
}

Evaluation evaluationOf(const slang::syntax::SyntaxNode &parent,
                        const slang::syntax::SyntaxNode &child, Evaluation outer) {
    using namespace slang::syntax;
    auto only = [&](bool selected, Evaluation inside, Evaluation others) {
        return selected ? inside : others;
    };
    if (constantWith(parent)) return Evaluation::Constant;
    if (outer == Evaluation::Constant && !passesBits(parent.kind)) return Evaluation::Elaboration;
    if (outer == Evaluation::Driver) {
        switch (parent.kind) {
            case SyntaxKind::SimplePropertyExpr:
            case SyntaxKind::SimpleSequenceExpr:
            case SyntaxKind::ParenthesizedExpression:
            case SyntaxKind::ConcatenationExpression:
            case SyntaxKind::MultipleConcatenationExpression:
                break;
            case SyntaxKind::AssignmentExpression:
                return only(&child == parent.as<BinaryExpressionSyntax>().right, outer,
                            Evaluation::Design);
            case SyntaxKind::ConditionalExpression:
                return only(&child != parent.as<ConditionalExpressionSyntax>().predicate, outer,
                            Evaluation::Design);
            default:
                outer = Evaluation::Design;
        }
    }
    switch (parent.kind) {
        case SyntaxKind::ContinuousAssign:
        case SyntaxKind::NamedPortConnection:
        case SyntaxKind::OrderedPortConnection:
            return Evaluation::Driver;
        case SyntaxKind::ExpressionStatement:
        case SyntaxKind::ReturnStatement:
            return Evaluation::Design;
        case SyntaxKind::EqualsValueClause: {
            // Not a parameter, a value of an enumeration or a variable of a for loop.
            auto declaration = parent.parent ? parent.parent->parent : nullptr;
            if (declaration && declaration->kind == SyntaxKind::NetDeclaration)
                return Evaluation::Driver;
            const bool signal = declaration &&
                                (declaration->kind == SyntaxKind::DataDeclaration ||
                                 declaration->kind == SyntaxKind::LocalVariableDeclaration ||
                                 declaration->kind == SyntaxKind::ImplicitAnsiPort ||
                                 declaration->kind == SyntaxKind::PortDeclaration);
            return only(signal, Evaluation::Design, outer);
        }
        // The statements inside these decide for themselves.
        case SyntaxKind::ConditionalStatement:
            return only(&child == parent.as<ConditionalStatementSyntax>().predicate,
                        Evaluation::Design, Evaluation::Elaboration);
        case SyntaxKind::CaseStatement:
            return only(&child == parent.as<CaseStatementSyntax>().expr, Evaluation::Design,
                        Evaluation::Elaboration);
        case SyntaxKind::PropertySpec:
        case SyntaxKind::PropertyDeclaration:
        case SyntaxKind::SequenceDeclaration:
        case SyntaxKind::DefaultDisableDeclaration:
        case SyntaxKind::ImmediateAssertStatement:
        case SyntaxKind::ImmediateAssumeStatement:
        case SyntaxKind::ImmediateCoverStatement:
            return Evaluation::Property;
        case SyntaxKind::DelayedSequenceElement:
            return only(&child == parent.as<DelayedSequenceElementSyntax>().expr, outer,
                        Evaluation::Elaboration);
        case SyntaxKind::CastExpression:
            return only(&child == parent.as<CastExpressionSyntax>().right, outer,
                        Evaluation::Elaboration);
        case SyntaxKind::MultipleConcatenationExpression:
            return only(&child == parent.as<MultipleConcatenationExpressionSyntax>().concatenation,
                        outer, Evaluation::Elaboration);
        case SyntaxKind::SequenceRepetition:
        case SyntaxKind::VariableDimension:
            return Evaluation::Elaboration;
        default:
            return outer;
    }
}

// The functions of a source whose result can depend on an X, and the constants with X or Z
// bits, by their names.
struct XSources {
    using Names = std::set<string, std::less<>>;
    Names functions, constants;
    // Whether the source has any X at all.
    bool any = false;

    // Leaves out the parts of the source in "unused".
    XSources(const std::vector<std::shared_ptr<slang::syntax::SyntaxTree>> &trees,
             const SyntaxNodes &unused) : unused(unused) {
        Uses reads, calls;
        for (const auto &tree : trees) findConstants(tree->root(), reads, nullptr);
        spread(constants, reads);
        for (const auto &tree : trees) collect(tree->root(), calls, nullptr);
        spread(functions, calls);
    }
    static string calledBy(const slang::syntax::InvocationExpressionSyntax &call) {
        return string(call.left->getLastToken().valueText());
    }

    // The name of a constant with X or Z bits if the node is one.
    std::optional<string> constantAt(const slang::syntax::SyntaxNode &node) const {
        auto name = nameAt(node);
        return name && constants.contains(*name) ? std::move(name) : std::nullopt;
    }

  private:
    const SyntaxNodes &unused;
    // What each function or constant uses.
    using Uses = std::map<string, std::set<string>>;

    static std::optional<string> nameAt(const slang::syntax::SyntaxNode &node) {
        using namespace slang::syntax;
        if (auto name = node.as_if<IdentifierNameSyntax>())
            return string(name->identifier.valueText());
        if (auto name = node.as_if<IdentifierSelectNameSyntax>())
            return string(name->identifier.valueText());
        return std::nullopt;
    }
    static void spread(Names &names, const Uses &uses) {
        for (bool more = true; more;) {
            more = false;
            for (const auto &[name, used] : uses)
                if (!names.contains(name) &&
                    std::ranges::any_of(used, [&](auto &other) { return names.contains(other); }))
                    more = names.insert(name).second;
        }
    }
    static bool isUnknown(const slang::parsing::Token &token) {
        using slang::parsing::TokenKind;
        return (token.kind == TokenKind::IntegerLiteral && token.intValue().hasUnknown()) ||
               (token.kind == TokenKind::UnbasedUnsizedLiteral && token.bitValue().isUnknown());
    }
    // The value of a constant does not depend on the X and Z bits of a pattern in it.
    void findConstants(const slang::syntax::SyntaxNode &node, Uses &uses, const string *constant,
                       Wildcards wildcards = Wildcards::None) {
        if (unused.contains(&node)) return;
        string name;
        if (auto declared = constantWith(node)) {
            name = string(declared->name.valueText());
            constant = &name;
        }
        const bool counts = constant && wildcards == Wildcards::None;
        if (auto used = nameAt(node); used && counts) uses[*constant].insert(std::move(*used));
        for (uint32_t i = 0; i < node.getChildCount(); ++i)
            if (auto child = node.childNode(i))
                findConstants(*child, uses, constant, wildcardsOf(node, *child, wildcards));
            else if (auto token = node.childToken(i); token && counts && isUnknown(token))
                constants.insert(*constant);
    }
    void collect(const slang::syntax::SyntaxNode &node, Uses &uses, const string *function,
                 Wildcards wildcards = Wildcards::None) {
        using namespace slang::syntax;
        if (unused.contains(&node)) return;
        string name;
        if (node.kind == SyntaxKind::FunctionDeclaration) {
            const auto &prototype = *node.as<FunctionDeclarationSyntax>().prototype;
            name = string(prototype.name->getLastToken().valueText());
            function = &name;
        }
        if (function && node.kind == SyntaxKind::InvocationExpression)
            uses[*function].insert(calledBy(node.as<InvocationExpressionSyntax>()));
        auto found = [&] {
            any = true;
            if (function) functions.insert(*function);
        };
        if (wildcards == Wildcards::None && constantAt(node)) found();
        for (uint32_t i = 0; i < node.getChildCount(); ++i)
            if (auto child = node.childNode(i))
                collect(*child, uses, function, wildcardsOf(node, *child, wildcards));
            else if (auto token = node.childToken(i);
                     token && wildcards == Wildcards::None && isUnknown(token))
                found();
    }
};

// The modules, interfaces and branches of generate statements in the source of which the design
// has no instance.
SyntaxNodes withoutInstance(const Compilation &design, const InstanceSymbol &top) {
    SyntaxNodes used, unused;
    auto visitor = makeVisitor(
        [&](auto &self, const InstanceSymbol &one) {
            used.insert(one.getDefinition().getSyntax());
            self.visitDefault(one);
        },
        [&](auto &self, const GenerateBlockSymbol &block) {
            (block.isUninstantiated ? unused : used).insert(block.getSyntax());
            if (!block.isUninstantiated) self.visitDefault(block);
        });
    top.visit(visitor);
    // slang puts the interfaces at the ports of the top beside it.
    for (const auto &port : top.body.membersOfType<InterfacePortSymbol>())
        if (auto connected = port.getConnection().first) connected->visit(visitor);
    for (auto one : design.getDefinitions()) unused.insert(one->getSyntax());
    SyntaxNodes result;
    std::ranges::set_difference(unused, used, std::inserter(result, result.end()));
    return result;
}

// Constant folding and casts to two-state types can erase X/Z bits before
// elaboration exposes a parameter value, range bound or selection index.
// Skip only patterns, parts of the source without an instance, operands that no instance or loop
// iteration evaluates, and X bits that the reader sees because the design evaluates them while it
// runs.
void checkLiterals(const slang::syntax::SyntaxNode &node, const SyntaxNodes &unused,
                   const XSources &sources, Wildcards wildcards = Wildcards::None,
                   Evaluation evaluation = Evaluation::Elaboration) {
    using slang::parsing::TokenKind;
    using slang::syntax::SyntaxKind;
    if (unused.contains(&node)) return;
    auto known = [&](slang::logic_t digit) {
        const bool z = digit.value == slang::logic_t::Z_VALUE;
        return !digit.isUnknown() || wildcards == Wildcards::XZ ||
               evaluation == Evaluation::Constant || evaluation == Evaluation::Driver ||
               (wildcards == Wildcards::Z && z) ||
               (evaluation == Evaluation::Design && !z);
    };
    // The reader has looked at the bits of each constant in a pattern or in the design.
    if (auto name = sources.constantAt(node); name && wildcards == Wildcards::None) {
        Place place(node.sourceRange());
        require(evaluation == Evaluation::Design || evaluation == Evaluation::Driver ||
                    evaluation == Evaluation::Constant,
                "a constant with X/Z bits can only be a value or a pattern: " + *name);
    }
    // slang computes the call itself, also as the whole value of a constant.
    if ((evaluation == Evaluation::Elaboration || evaluation == Evaluation::Constant) &&
        node.kind == SyntaxKind::InvocationExpression) {
        const auto name = XSources::calledBy(node.as<slang::syntax::InvocationExpressionSyntax>());
        Place place(node.sourceRange());
        require(!sources.functions.contains(name),
                "a constant cannot call a function with an X/Z literal: " + name);
    }
    // A sum or a concatenation of literals is no pattern.
    const bool literal = node.kind == slang::syntax::SyntaxKind::IntegerVectorExpression ||
                         slang::syntax::LiteralExpressionSyntax::isKind(node.kind);
    // An operand of === and !== is no value that anything reads. The reader sees its X bits.
    const bool compares =
        (node.kind == SyntaxKind::CaseEqualityExpression ||
         node.kind == SyntaxKind::CaseInequalityExpression) &&
        (evaluation == Evaluation::Design || evaluation == Evaluation::Driver ||
         evaluation == Evaluation::Property);
    for (uint32_t i = 0; i < node.getChildCount(); ++i) {
        if (auto child = node.childNode(i)) {
            checkLiterals(*child, unused, sources,
                          compares ? Wildcards::XZ : wildcardsOf(node, *child, wildcards),
                          evaluationOf(node, *child, evaluation));
        } else if (auto token = node.childToken(i)) {
            Place place(token.location());
            if (token.kind == TokenKind::IntegerLiteral && token.intValue().hasUnknown()) {
                const auto value = token.intValue();
                bool pattern = literal;
                for (unsigned bit = 0; bit < value.getBitWidth(); ++bit)
                    pattern = pattern && known(value[static_cast<int>(bit)]);
                require(pattern, "explicit X/Z literal");
            }
            if (token.kind == TokenKind::UnbasedUnsizedLiteral)
                require(known(token.bitValue()), "explicit X/Z literal");
        }
    }
}

// The variables of "for (int i = 0; ...)" are declared in one list with the loop.
const ForLoopStatement *declaredLoop(const StatementList &list) {
    if (list.list.empty()) return nullptr;
    auto loop = list.list.back()->as_if<ForLoopStatement>();
    if (!loop || loop->loopVars.size() + 1 != list.list.size()) return nullptr;
    for (std::size_t i = 0; i < loop->loopVars.size(); ++i) {
        auto declaration = list.list[i]->as_if<VariableDeclStatement>();
        if (!declaration || &declaration->symbol != loop->loopVars[i]) return nullptr;
    }
    return loop;
}

// The statements y++, ++y, y-- and --y.
const UnaryExpression *increment(const Expression &e) {
    auto u = e.as_if<UnaryExpression>();
    if (!u || (u->op != UnaryOperator::Preincrement && u->op != UnaryOperator::Postincrement &&
               u->op != UnaryOperator::Predecrement && u->op != UnaryOperator::Postdecrement))
        return nullptr;
    return u;
}

// Looks for anything in an assertion that changes the design or where a process goes on. A sequence
// can have variables of its own, and so can the functions that it calls.
struct Changes : ASTVisitor<Changes, VisitFlags::AllGood> {
    bool found = false;
    std::set<const Symbol *> called = {};
    // Whether the statement is one of a function and not of the action.
    bool inside = false;

    bool isOwn(const Symbol &symbol) const {
        if (symbol.kind == SymbolKind::LocalAssertionVar) return true;
        for (auto scope = symbol.getParentScope(); scope; scope = scope->asSymbol().getParentScope())
            if (called.contains(&scope->asSymbol())) return true;
        return false;
    }

    void write(const Expression &left) {
        if (auto value = left.as_if<ValueExpressionBase>()) {
            found = found || !isOwn(value->symbol);
        } else if (auto element = left.as_if<ElementSelectExpression>()) {
            write(element->value());
        } else if (auto part = left.as_if<RangeSelectExpression>()) {
            write(part->value());
        } else if (auto member = left.as_if<MemberAccessExpression>()) {
            write(member->value());
        } else if (auto all = left.as_if<ConcatenationExpression>()) {
            for (auto operand : all->operands())
                write(*operand);
        } else {
            found = true;
        }
    }

    void handle(const AssignmentExpression &e) {
        write(e.left());
        visitDefault(e);
    }

    void handle(const UnaryExpression &e) {
        if (auto step = increment(e)) write(step->operand());
        visitDefault(e);
    }

    void handle(const CallExpression &e) {
        // Tasks such as $readmemh and methods such as reverse write to their arguments. Other
        // functions of the system with outputs assign them.
        static const std::set<std::string_view> tasks{
            "$display", "$write", "$strobe", "$monitor", "$error",
            "$warning", "$info",  "$fatal",  "$finish",  "$stop"};
        if (auto subroutine = std::get_if<const SubroutineSymbol *>(&e.subroutine)) {
            if (called.insert(*subroutine).second) {
                const bool outer = std::exchange(inside, true);
                (*subroutine)->getBody().visit(*this);
                inside = outer;
            }
        } else if (const auto name = e.getSubroutineName();
                   e.type->isVoid() && !tasks.contains(name)) {
            found = true;
        }
        visitDefault(e);
    }

    template <typename T>
        requires std::derived_from<T, Statement>
    void handle(const T &s) {
        switch (s.kind) {
            case StatementKind::Empty:
            case StatementKind::List:
            case StatementKind::Block:
            case StatementKind::ExpressionStatement:
            case StatementKind::VariableDeclaration:
            case StatementKind::Conditional:
            case StatementKind::Case:
            case StatementKind::ImmediateAssertion:
            case StatementKind::ConcurrentAssertion:
                break;
            // A function takes no time, so these stay in it.
            case StatementKind::Return:
            case StatementKind::Break:
            case StatementKind::Continue:
            case StatementKind::ForLoop:
            case StatementKind::RepeatLoop:
            case StatementKind::ForeachLoop:
            case StatementKind::WhileLoop:
            case StatementKind::DoWhileLoop:
            case StatementKind::ForeverLoop:
                found = found || !inside;
                break;
            default:
                found = true;
        }
        visitDefault(s);
    }
};

struct Reader {
    explicit Reader(const Choices &choices) : requested(choices) {}
    const Choices &requested;
    Model model;
    frontend::Hierarchy hierarchy;
    const Scope *top = nullptr;
    // The assertion of each label. Two of them can have one name in blocks without a name.
    std::map<string, const Statement *> labelled;
    // The labels that --skip names.
    std::set<string> unwanted;
    // A named block or generate scope in the top does not make a child instance.
    std::set<const Statement *> childChecks;
    std::set<string> keptAssumptions;
    // The signals that --free names.
    std::set<string> wanted;
    // Whether a process is read once more for another source of its clock.
    bool copied = false;
    // Where the checks of the process being read start in Model::properties.
    std::size_t ownChecks = 0;
    // The checks that it has run so far, and how many of them came before each of its calls that
    // end the simulation.
    std::vector<string> ran;
    std::vector<std::size_t> ranBefore;
    // All checks in processes that count at once, and the endings that come after all of these.
    std::set<string> direct;
    std::vector<std::size_t> endsLate;
    // The clocks of the entries in Model::endings, as for immediate checks.
    std::map<std::size_t, std::size_t> endClocks;
    static constexpr auto onlyUndriven = "--free expects a signal without a driver, not ";
    // The label of the property that is being read. It stays after a rejection, for the message.
    string current;
    // Turns a location into text for messages.
    std::function<string(slang::SourceLocation)> position;
    // The declaration of each signal and memory word, for problems found after reading.
    std::map<string, slang::SourceLocation> declared;
    // The declared ranges of each memory, the leftmost one first, and the arrays that only
    // combinational logic may assign because they are too large.
    std::map<string, std::vector<slang::ConstantRange>> memories;
    // How many updates of words follow from the recorded writes to a memory.
    std::map<string, std::size_t> followed;
    std::set<string> wireArrays;
    Use use = Use::Bounded;
    // The bits of each signal that one assignment or one block drives.
    using Drives = std::map<string, std::vector<bool>>;
    Drives drives;
    // The values that a block has assigned: the bits that an always_comb block drives, and
    // the variables that a block or a function declares.
    using Locals = std::map<string, frontend::Bits>;
    // One position in a block, with the condition under which a path gets there.
    struct Path {
        Locals locals;
        ExprId guard = 0;
        // Some path took a break, continue or return since the enclosing statement began.
        bool left = false;
        // All paths did, so nothing gets here.
        bool ended = false;
        // Only an X gets here, because the items of a case cover all other values.
        bool idle = false;
        // The delay of the last assignment to each register that has one.
        std::map<string, double> delays;
    };
    enum class Exit { Break, Continue, Return };
    // The block or the function that is being read.
    struct Frame {
        Path path;
        // Where paths left early. Their conditions exclude each other.
        std::map<Exit, std::vector<Path>> exits;
        // The clocked process, or null in always_comb and in functions.
        const Statement *process = nullptr;
        const SubroutineSymbol *function = nullptr;
        // Whether a clocked process calls the function.
        bool clocked = false;
        // The body of a task or of a function without a value stands in place of its call, so
        // it can assign what the caller can.
        bool task = false;
        // Simulation evaluates the block again when a signal changes that the body of a call
        // reads, so it can read more than its arguments. That is so for functions in
        // always_comb, but neither for tasks there nor in assign and always @*.
        bool follows = false;
        // $past(t) would need the value that a variable t had one edge earlier.
        bool sampling = false;
        // An initial block, which gives registers their first values, and those that some path
        // of it assigns.
        bool initial = false;
        std::set<string> starts;
        // A block of combinational logic whose signals keep their values on a path that does
        // not assign them.
        bool holds = false;
        // A condition of a property, which can use $past at the start.
        bool check = false;
        // Registers have the value from their declaration.
        bool declared = false;
        // The clock of a process at both edges and its level after the edge that started it.
        std::optional<std::pair<frontend::Bit, bool>> level;
        // The target of "y += a" while its value is being read.
        const Expression *modified = nullptr;
    };
    Frame frame;
    // The values of the signals that only a declaration or an initial block assigns.
    std::map<string, ExprId> tables;
    // The values from declarations that an initial block replaces.
    std::map<string, ExprId> replaced;
    // The signals with the result of a C function in their declaration, and the calls that have
    // an entry in outsideReads.
    std::set<string> startOfC;
    std::vector<std::pair<std::size_t, slang::SourceRange>> callsOfC;
    // The comparisons that can tell an X from 0 and 1, with the operator or function.
    struct Compared : Comparison {
        slang::SourceRange range;
        const char *name;
        string property;
    };
    std::vector<Compared> comparisons;
    // Only once all registers are known.
    std::optional<Uncertain> unsure;
    // The variables of blocks and functions. The names cannot collide with signals.
    std::map<const Symbol *, string> variables;
    std::map<string, BitType> variableTypes;
    std::set<const Symbol *> calls;
    // The arguments that the body of a function or of a task assigns.
    std::map<const Symbol *, std::set<const Symbol *>> assigned;
    // Registers with a value from an initial block, and the bodies of always_ff.
    std::map<string, slang::SourceRange> initialized;
    // Registers and large memories that an initial block does not assign on every path.
    std::map<string, slang::SourceRange> uncertainStarts;
    // Registers that can hold an X. Others would start with 0 instead.
    std::set<string> fourState;
    std::set<const Statement *> exclusive;
    // Signals without a single driver for all of their bits. Each part has its own
    // definition, so that y[1] can depend on y[0].
    std::map<string, frontend::Bits> parts;
    // The signal of each part and the first of its bits there.
    std::map<string, std::pair<string, unsigned>> partPlaces;
    // The signals that simulation can compute several times at one moment, because they depend on
    // each other through different bits.
    std::set<string> recomputed;
    // The signals that the present block of combinational logic assigns without blocking, and all
    // such signals. They change a little later than what a block assigns with blocking.
    std::set<string> postponed, later;
    // Those with bits that nothing drives. The model does not have these signals, but only the
    // groups of such bits that something reads.
    struct Floating {
        BitType type;
        std::vector<bool> open;
    };
    std::map<string, Floating> floating;
    // Where each signal is declared. An output of a child stands for the signal in the parent.
    std::map<string, const ValueSymbol *> origins;
    std::map<string, std::vector<const Statement *>> driver;
    // The clocked processes with their places, and the registers of which several assign some
    // bit. A word of a memory counts as a register.
    struct Process {
        const Statement *body;
        const Symbol *symbol;
    };
    std::vector<Process> processes;
    std::set<string> shared;
    // A process is there once for each source that its clock can have. This is the first one.
    std::vector<std::size_t> originals;
    // The clock of each of them, and its reset if it has one.
    std::vector<std::size_t> processClocks;
    std::vector<std::optional<AsyncReset>> processResets;
    // The clocks with an edge that a reset can make.
    struct ResetEdge {
        string edge;
        AsyncReset reset;
    };
    std::map<std::size_t, std::vector<ResetEdge>> cleared;
    // What enables each gate, and the registers that it reads without a latch in between.
    struct Enable {
        struct Term {
            ExprId expr;
            bool value, latched, direct;
        };
        std::vector<Term> terms;
        std::set<std::pair<string, unsigned>> registers;
        // One of the latches.
        string latch;
    };
    std::map<std::size_t, Enable> enables;
    // The conditions of the gates, for a joined clock without and with those of its other sources.
    std::map<std::size_t, ExprId> passed, pulses, finished;
    // For each expression whether it reads a latch, directly or through wires.
    std::vector<bool> readsLatch;
    // Whether a joined clock has an edge at the end of a pulse of another source, and the same for
    // the clocks that open latches.
    std::map<std::size_t, ExprId> glitch, glitches;
    // The registers in Model::openGates, and what the latches let through at the present sample.
    std::vector<std::pair<string, ExprId>> opening;
    // The clocks of immediate checks, by the positions of the property and the attempt. Nothing
    // for a process at a clock from a register, whose expressions were checked before.
    std::map<std::pair<std::size_t, std::size_t>, std::optional<std::size_t>> immediates;
    // Whether the stable inputs have certain values, for each set of values that selects a source
    // of a clock. Then the entries that have the edges of all sources of a clock.
    std::map<std::vector<bool>, ExprId> selected;
    std::map<std::vector<std::size_t>, std::size_t> joined;
    // Right operands of && and || that a constant left operand decides, or not.
    SyntaxNodes skipped, evaluated;
    // The names of the assertions without a label.
    std::map<const Statement *, string> numbered;
    // The functions with X bits, and what is known about expressions with such bits.
    std::optional<XSources> sourcesOfX;
    mutable std::map<const Expression *, bool> hasX;
    // Values of the enclosing loop variables while a loop is unrolled.
    EvalContext *bindings = nullptr;
    std::set<string> loopVariables;
    // Signals that nothing drives. Only a design that reads one is rejected.
    std::set<string> undriven;
    // Signals with an assignment that a constant condition excludes. They can lack a driver.
    std::set<string> neverAssigned;
    unsigned iterations = 0;
    // $past reads no sample before 0 if these guards are false there.
    std::vector<std::tuple<ExprId, slang::SourceLocation, string>> sampledGuards;
    unsigned sampledCalls = 0;
    // The value of what slang leaves empty at the output of a child or of a task.
    std::optional<ExprId> given;
    bool sampledBranch = false, resetBlock = false, resetBranch = false;
    // The input that is the clock of the process that is being read, and whether a gate can
    // take edges from it.
    std::size_t blockClock = 0;
    bool blockGated = false;
    // The registers of processes that do not run at every sample.
    std::set<string> waiting;
    // Signals that change some time after what they depend on. For registers also the shortest
    // delay in a reset branch and the longest one in the whole process.
    std::set<string> delayed;
    struct Delay {
        double reset = std::numeric_limits<double>::infinity(), longest = 0;
    };
    std::map<string, Delay> delays;
    // All delays of assignments to registers, with 0 for those without one.
    std::set<double> times;
    // A latch that is open between the edges of a clock. Whatever runs at an edge reads what the
    // latch had just before, which is the present value of its input.
    struct Transparent {
        std::size_t clock;
        const Statement *body;
        // Whether it reads the register that is the clock itself and not a wire behind it.
        bool direct;
    };
    // The signals that latches drive.
    std::map<string, Transparent> latches;
    // Signals of latches that no clock opens, with the reason that rejects a read.
    struct Held {
        slang::SourceRange latch;
        string reason;
    };
    std::map<string, Held> held;
    // Signals that get their value from one of these, with its name.
    std::map<string, string> behindHeld;

    // The name of a variable without the number that makes it unique.
    static string shown(const string &name) { return name.substr(0, name.find('#')); }

    BitType typeOfValue(const string &name) const {
        if (auto it = variableTypes.find(name); it != variableTypes.end()) return it->second;
        if (auto it = floating.find(name); it != floating.end()) return it->second.type;
        return model.signal(name);
    }

    string nameOf(const Expression &e, bool writing = false) const {
        Place place(e.sourceRange);
        // Also the name of a signal in another module, such as "u.q", but only to read it. All
        // modules can assign the signals of an interface.
        auto n = e.as_if<ValueExpressionBase>();
        require(n != nullptr, "expected a signal");
        if (auto it = variables.find(&n->symbol); it != variables.end()) {
            require(!frame.sampling,
                    "sampled functions cannot read a variable of a block: " + shown(it->second));
            return it->second;
        }
        if (frame.function && !(writing ? frame.task : frame.follows || assignedHere(n->symbol)))
            throw std::invalid_argument(
                (frame.function->subroutineKind == SubroutineKind::Task
                     ? "a task in combinational logic may read only its arguments and its own "
                       "variables: "
                     : "a function may use only its arguments and its own variables: ") +
                string(n->symbol.name));
        require(!writing || e.kind == ExpressionKind::NamedValue ||
                    frontend::Hierarchy::shared(n->symbol),
                "assignment to a signal of another module");
        const auto &signal = frontend::Hierarchy::signal(n->symbol);
        if (writing)
            require(!hierarchy.childOutputs.contains(&signal) &&
                        (!hierarchy.childInputs.contains(&signal) ||
                         hierarchy.nets.isDriven(signal)),
                    "assignment to a connected port");
        auto name = writing ? hierarchy.name(n->symbol) : hierarchy.readAs(n->symbol);
        require(!writing || !wanted.contains(name), onlyUndriven + name);
        // The block would still find the value from before.
        require(writing || !postponed.contains(name),
                "expected blocking assignments in a block that reads its own result: " + name);
        return name;
    }
    // Whether the block of combinational logic that is being read assigns all of a signal.
    // Such a signal does not start the block again.
    bool assignedHere(const Symbol &symbol) const {
        if (frame.initial) return false;
        const auto name = hierarchy.name(symbol);
        auto own = drives.find(name);
        return frame.path.locals.contains(name) && own != drives.end() &&
               std::ranges::all_of(own->second, std::identity{});
    }

    // The start of a message about something that needs an edge at every sample.
    string clockKind() const {
        if (!model.hasSeveralClocks())
            return hierarchy.hasStates() ? "with a clock from a register " : "with a gated clock ";
        const bool single = model.clocks[0].other &&
                            (model.clocks.size() == 2 || model.clocks[2].gate);
        return single ? "with both edges of a clock " : "with several clocks ";
    }

    // The positions of the edges of a clock in Model::clocks, with the rising one first.
    std::vector<std::size_t> clockOf(const TimingControl &tc) const {
        Place place(tc.sourceRange);
        std::vector<std::size_t> result;
        if (auto list = tc.as_if<EventListControl>()) {
            for (auto event : list->events)
                for (auto one : clockOf(*event))
                    if (!std::ranges::contains(result, one)) result.push_back(one);
            require(std::ranges::all_of(result, [&](std::size_t one) {
                        return hierarchy.edgeOf(result[0], hierarchy.clocks[one].rising) == one;
                    }),
                    "expected one clock in an event");
            std::ranges::sort(result);
            return result;
        }
        auto c = tc.as_if<SignalEventControl>();
        const auto found = c ? hierarchy.clockOf(c->expr) : std::nullopt;
        if (found && !c->iffCondition && c->edge != EdgeKind::None)
            for (const bool rising : {true, false})
                if (c->edge != (rising ? EdgeKind::NegEdge : EdgeKind::PosEdge))
                    if (const auto one = hierarchy.edgeOf(*found, rising)) result.push_back(*one);
        if (!result.empty()) return result;
        string all;
        for (std::size_t i = 0; i < hierarchy.clocks.size(); ++i)
            if (const auto &clock = hierarchy.clocks[i];
                (!found || clock.name == hierarchy.clocks[*found].name) &&
                hierarchy.variantsOf(i).front() == i)
                all += (all.empty() ? "@(" : " or @(") +
                       string(clock.rising ? "posedge " : "negedge ") + clock.name + ")";
        throw std::invalid_argument("only " + all + " is supported");
    }

    struct Edges {
        // One edge of the clock or both.
        std::vector<std::size_t> clocks;
        // The reset edge of "posedge clk or posedge rst", or null for the clock alone.
        const SignalEventControl *reset;
        // The signal of the clock.
        const Expression *signal;
    };
    Edges edgesOf(const TimingControl &tc) const {
        Place place(tc.sourceRange);
        auto list = tc.as_if<EventListControl>();
        if (!list) {
            auto result = clockOf(tc);
            return {std::move(result), nullptr, &tc.as<SignalEventControl>().expr};
        }
        Edges result{{}, nullptr, nullptr};
        for (auto event : list->events) {
            auto one = event->as_if<SignalEventControl>();
            require(one, "expected a clock and one asynchronous reset");
            if (!hierarchy.clockOf(one->expr)) {
                require(!result.reset, "expected a clock and one asynchronous reset");
                result.reset = one;
                continue;
            }
            const auto clock = hierarchy.bitOf(one->expr);
            require(!result.signal || hierarchy.bitOf(*result.signal) == clock,
                    "expected one clock for each process");
            require(one->edge != EdgeKind::None, "expected posedge or negedge of a clock");
            result.signal = &one->expr;
            for (auto edge : clockOf(*one))
                if (!std::ranges::contains(result.clocks, edge)) result.clocks.push_back(edge);
        }
        require(result.signal, "expected a clock and one asynchronous reset");
        std::ranges::sort(result.clocks);
        const auto reset = result.reset;
        require(!reset || (!reset->iffCondition &&
                           (reset->edge == EdgeKind::PosEdge || reset->edge == EdgeKind::NegEdge)),
                "expected posedge or negedge of an asynchronous reset");
        return result;
    }

    // The bits of a structure, a union or an array of several dimensions are numbered from
    // the right, as if it were a vector.
    static BitType typeOf(const Type &type) {
        if (auto array = type.getCanonicalType().as_if<FixedSizeUnpackedArrayType>()) {
            const auto width = array->range.fullWidth() * widthOf(array->elementType);
            require(width <= 1u << 20, "expected at most 1048576 bits in an array");
            return {static_cast<unsigned>(width), false, static_cast<int>(width) - 1, 0};
        }
        const auto tagged = type.getCanonicalType().as_if<PackedUnionType>();
        require(type.isIntegral() && !(tagged && tagged->isTagged), "expected a packed type");
        const auto width = type.getBitWidth();
        require(width && width <= maxWidth, "expected an integral width in 1..65536");
        const auto range = type.getFixedRange();
        if (elementsOf(type).width == 1) return {width, type.isSigned(), range.left, range.right};
        return {width, type.isSigned(), static_cast<int>(width) - 1, 0};
    }

    static std::uint64_t widthOf(const Type &type) { return typeOf(type).width; }

    // What an index selects from a value, with the width of each element in bits. The leftmost
    // element of an array holds the highest bits, also without "packed".
    struct Elements {
        slang::ConstantRange range;
        unsigned width;
    };
    static Elements elementsOf(const Type &type) {
        const bool array = type.isPackedArray() || type.isUnpackedArray();
        return {type.getFixedRange(), array ? typeOf(*type.getArrayElementType()).width : 1};
    }

    static std::vector<Model::Dimension> dimensionsOf(const Type &type) {
        std::vector<Model::Dimension> dimensions;
        for (auto next = &type; next->getBitWidth() > 1 || next->isPackedArray();) {
            const auto [range, width] = elementsOf(*next);
            dimensions.push_back({range.left, range.right, width});
            if (!next->isPackedArray()) break;
            next = next->getArrayElementType();
        }
        return dimensions;
    }

    // Record how to write one bit of a signal with several dimensions.
    void shape(const string &name, std::vector<Model::Dimension> dimensions) {
        if (dimensions.size() > 1) model.shapes.emplace(name, std::move(dimensions));
    }

    // The bits of a signal from the first one up to the last one, which is not included.
    struct Span {
        unsigned first, last;
        bool overlaps(Span other) const { return first < other.last && other.first < last; }
    };

    // Signals that clocked logic assigns. If combinational logic assigns some bits of one, the
    // others are registers with names of their own, such as q[7:4] or mem[1].
    std::set<string> clockedSignals;
    std::map<string, std::vector<std::pair<string, Span>>> registerParts;
    // What the words of such an array start with.
    std::map<string, frontend::Bits> firstValues;

    // Bits with a name in the source, such as w[3:2], s.a or v[1].
    struct Named {
        string name;
        unsigned offset;
        BitType type;
        std::vector<Model::Dimension> dimensions;
    };

    // Divide some bits of a signal into groups that have a name, as large as possible. Call the
    // function for each group that has one of the bits "near", until it returns false. What an
    // index selects from a packed array has only the sign of a type with a name.
    template <typename Body>
    static bool eachName(const Type &type, const string &name, unsigned base, Span bits, Span near,
                         const Body &body, bool hasSign = true) {
        auto whole = typeOf(type);
        whole.isSigned = whole.isSigned && hasSign;
        const Span own{base, base + whole.width};
        if (!own.overlaps(bits) || !own.overlaps(near)) return true;
        // No testbench could assign several elements of an unpacked array as one vector.
        const bool array = type.isUnpackedArray();
        if (!array && bits.first <= own.first && own.last <= bits.last)
            return body(Named{name, base, whole, dimensionsOf(type)});
        const auto &canonical = type.getCanonicalType();
        if (canonical.isStruct()) {
            for (auto &field : canonical.as<Scope>().membersOfType<FieldSymbol>())
                if (!eachName(field.getType(), name + "." + string(field.name),
                              base + static_cast<unsigned>(field.bitOffset), bits, near, body))
                    return false;
            return true;
        }
        const auto [range, width] = elementsOf(type);
        const auto element = array || type.isPackedArray() ? type.getArrayElementType() : nullptr;
        auto index = [&](unsigned place) {
            const auto distance = static_cast<int>(place);
            return range.left < range.right ? range.right - distance : range.right + distance;
        };
        // The elements of an unpacked array never form a group.
        const auto first = std::max({bits.first, base, array ? near.first : 0}) - base;
        const auto last = std::min({bits.last, own.last, array ? near.last : own.last}) - base;
        for (auto at = first / width, next = at; at * width < last; at = next) {
            next = at + 1;
            if (!array && at * width >= first)
                while ((next + 1) * width <= last)
                    ++next;
            const auto offset = base + at * width;
            const auto high = index(next - 1), low = index(at);
            if (next == at + 1 && element) {
                if (!eachName(*element, frontend::Words::name(name, low), offset, bits, near, body,
                              array || element->isAlias()))
                    return false;
                continue;
            }
            const auto size = (next - at) * width;
            if (!Span{offset, offset + size}.overlaps(near)) continue;
            if (next == at + 1) {
                if (!body(Named{frontend::Words::name(name, low), offset, {1, false}, {}}))
                    return false;
                continue;
            }
            Named slice{name + "[" + std::to_string(high) + ":" + std::to_string(low) + "]",
                        offset, {size, false, high, low}, {{high, low, width}}};
            if (width > 1) {
                slice.type = {size, false, static_cast<int>(size) - 1, 0};
                const auto inner = dimensionsOf(*element);
                slice.dimensions.insert(slice.dimensions.end(), inner.begin(), inner.end());
            }
            if (!body(slice)) return false;
        }
        return true;
    }

    // A literal in the design, or the value of a constant that it reads. Each X bit has any
    // value at each sample, as in hardware.
    ExprId literal(const Expression &e, const slang::SVInt &v) {
        return literal(e, typeOf(*e.type), v);
    }
    ExprId literal(const Expression &e, BitType type, const slang::SVInt &v) {
        if (!v.hasUnknown()) return literal(type, v);
        require(type.width == v.getBitWidth(), "invalid literal width");
        const auto digit = [&](unsigned i) { return v[static_cast<int>(i)]; };
        const auto isZ = [&](unsigned i) { return digit(i).value == slang::logic_t::Z_VALUE; };
        for (unsigned i = 0; i < type.width; ++i)
            require(!isZ(i) || !drivenNets.empty(), "X/Z bits in a constant");
        Concat word;
        for (auto end = type.width; end;) {
            auto start = end - 1;
            while (start && digit(start - 1).isUnknown() == digit(end - 1).isUnknown() &&
                   isZ(start - 1) == isZ(end - 1))
                --start;
            const BitType part{end - start, false, static_cast<int>(end - start) - 1, 0};
            if (isZ(start) && whileOff) {
                word.parts.push_back(number(part.width, 0));
            } else if (digit(start).isUnknown()) {
                const auto any = model.add(part, Unknown{model.outsideReads.size()});
                model.outsideReads.push_back({.memory = {},
                                              .literal = {},
                                              .processes = {},
                                              .value = any,
                                              .condition = model.add({1, false}, true),
                                              .firstSample = 0});
                auto &read = model.outsideReads.back();
                (isZ(start) ? read.floating : read.literal) =
                    isZ(start) ? drivenNets : position(e.sourceRange.start());
                word.parts.push_back(any);
            } else {
                word.parts.push_back(literal(part, v.slice(static_cast<int>(end) - 1,
                                                           static_cast<int>(start))));
            }
            end = start;
        }
        return model.add(type, std::move(word));
    }

    ExprId literal(BitType type, slang::SVInt v) {
        require(!v.hasUnknown(), "X/Z bits in a constant");
        require(type.width == v.getBitWidth(), "invalid literal width");
        v.setSigned(false);
        if (type.width == 1) return model.add(type, v.as<unsigned>().value() != 0);
        return model.add(type, Literal{v.toString(slang::LiteralBase::Decimal, false)});
    }

    // Some bits of a signal that an assignment writes.
    struct Part {
        unsigned offset, width;
        // The first bit of the assigned value that goes there.
        unsigned from = 0;
        // Holds for the indices that select this part.
        std::optional<ExprId> condition = std::nullopt;
        // An index that selects single bits among these.
        std::optional<frontend::Moving> moving = std::nullopt;
    };
    struct Destination {
        const Expression &base;
        unsigned width;
        std::vector<Part> parts;
        // Whether the place is constant. There is only one part then.
        bool fixed;
    };

    // slang would turn an X into 0 in a cast to a two-state type, take one branch of a
    // condition or compare it with ===. So an expression with an X is no constant, unless the
    // X is part of a pattern.
    bool dependsOnX(const Expression &expr) const {
        if (!sourcesOfX || !sourcesOfX->any) return false;
        if (auto it = hasX.find(&expr); it != hasX.end()) return it->second;
        bool found = false;
        auto visitor = makeVisitor(
            [&](auto &, const IntegerLiteral &n) { found |= n.getValue().hasUnknown(); },
            [&](auto &, const UnbasedUnsizedIntegerLiteral &n) {
                found |= n.getLiteralValue().isUnknown();
            },
            [&](auto &, const ValueExpressionBase &ref) { found |= isUnknown(ref.symbol); },
            [&](auto &self, const BinaryExpression &b) {
                b.left().visit(self);
                if (b.op != BinaryOperator::WildcardEquality &&
                    b.op != BinaryOperator::WildcardInequality)
                    b.right().visit(self);
            },
            [&](auto &self, const InsideExpression &in) { in.left().visit(self); },
            [&](auto &self, const CallExpression &call) {
                found |= !call.isSystemCall() &&
                         sourcesOfX->functions.contains(call.getSubroutineName());
                self.visitDefault(call);
            });
        expr.visit(visitor);
        hasX.emplace(&expr, found);
        return found;
    }

    // Whether a type has a two-state bit at a place with an X or Z.
    static bool erasesX(const Type &type, const slang::ConstantValue &value) {
        if (!value.hasUnknown()) return false;
        if (value.isInteger())
            return erasesX(type, value.integer().resize(static_cast<unsigned>(widthOf(type))));
        const auto element = type.getArrayElementType();
        return value.isUnpacked() && element &&
               std::ranges::any_of(value.elements(),
                                   [&](auto &one) { return erasesX(*element, one); });
    }
    static bool erasesX(const Type &type, const slang::SVInt &value, unsigned offset = 0) {
        const auto &canonical = type.getCanonicalType();
        if (canonical.isStruct() || canonical.isPackedUnion())
            return std::ranges::any_of(
                canonical.as<Scope>().membersOfType<FieldSymbol>(), [&](auto &field) {
                    return erasesX(field.getType(), value,
                                   offset + static_cast<unsigned>(field.bitOffset));
                });
        const auto width = widthOf(type);
        if (canonical.isPackedArray() && !canonical.isSimpleBitVector()) {
            const auto &element = *canonical.getArrayElementType();
            for (std::uint64_t i = 0; i < width; i += widthOf(element))
                if (erasesX(element, value, offset + static_cast<unsigned>(i))) return true;
            return false;
        }
        for (std::uint64_t i = 0; i < width && !canonical.isFourState(); ++i)
            if (value[static_cast<int>(offset + i)].isUnknown()) return true;
        return false;
    }

    // Whether X or Z bits of this constant come from literals. Others, such as those of a
    // division by zero, are a mistake.
    bool namesX(const Symbol &symbol) const {
        return sourcesOfX && sourcesOfX->constants.contains(symbol.name);
    }

    // Whether an X or Z in the declaration of a constant went through a two-state type, which
    // made it a 0 in the value that slang computes.
    bool erasesX(const Symbol &symbol) const {
        if (symbol.kind != SymbolKind::Parameter && symbol.kind != SymbolKind::EnumValue)
            return false;
        if (!namesX(symbol)) return false;
        const auto value = symbol.as<ValueSymbol>().getInitializer();
        const auto item = symbol.as_if<EnumValueSymbol>();
        bool found = erasesX(symbol.as<ValueSymbol>().getType(),
                             item ? item->getValue() : symbol.as<ParameterSymbol>().getValue());
        if (!value) return found;
        auto visitor = makeVisitor(
            [&](auto &, const ValueExpressionBase &ref) { found |= erasesX(ref.symbol); },
            [&](auto &self, const ConversionExpression &c) {
                found |= erasesX(*c.type, computed(c.operand()));
                c.operand().visit(self);
            },
            // The members, whose types a default does not have.
            [&](auto &self, const StructuredAssignmentPatternExpression &pattern) {
                for (auto element : pattern.elements()) element->visit(self);
            });
        value->visit(visitor);
        return found;
    }

    // Whether a constant has X or Z bits, or had some.
    bool isUnknown(const Symbol &symbol) const {
        if (!namesX(symbol)) return false;
        auto item = symbol.as_if<EnumValueSymbol>();
        auto parameter = symbol.as_if<ParameterSymbol>();
        return (item && item->getValue().hasUnknown()) ||
               (parameter && parameter->getValue().hasUnknown()) || erasesX(symbol);
    }

    // The value that slang computes, with any X bits.
    slang::ConstantValue computed(const Expression &expr) const {
        if (bindings) return expr.eval(*bindings);
        return ASTContext(*top, LookupLocation::max).tryEval(expr);
    }

    slang::ConstantValue constant(const Expression &expr) const {
        return dependsOnX(expr) ? slang::ConstantValue() : computed(expr);
    }

    // The value of a condition that parameters and the variables of unrolled loops decide. The
    // alternative that it rules out may select a bit outside the range, as q[i - 1] does at 0.
    std::optional<slang::ConstantValue> knownValue(const Expression &expr) const {
        auto value = constant(expr);
        if (!value.isInteger() || value.integer().hasUnknown()) return std::nullopt;
        return value;
    }

    int index(const Expression &expr) const {
        Place place(expr.sourceRange);
        auto value = constant(expr);
        auto n = value.isInteger() ? value.integer().as<int>() : std::nullopt;
        require(n.has_value(), "expected a constant index");
        return *n;
    }

    // Operations that the model lacks may still appear between constants.
    ExprId fold(const Expression &expr, BitType type, const string &message) {
        auto value = constant(expr);
        require(value.isInteger(), message);
        return literal(type, value.integer());
    }

    // A constant that the design reads, also one for a whole array.
    ExprId literal(const Expression &e, const Type &type, const slang::ConstantValue &value) {
        if (value.isInteger()) return literal(e, typeOf(type), value.integer());
        require(value.isUnpacked() && type.isUnpackedArray(),
                "expected a known integral parameter");
        Concat all;
        for (const auto &element : value.elements())
            all.parts.push_back(literal(e, *type.getArrayElementType(), element));
        return model.add(typeOf(type), std::move(all));
    }

    // What an assignment writes, with the offset in the assigned value. Only a
    // concatenation such as {carry, sum} has more than one target.
    struct Target {
        const Expression &expr;
        unsigned offset;
    };

    static std::vector<Target> targets(const Expression &left) {
        std::vector<Target> result;
        unsigned offset = 0;
        auto visit = [&](auto &self, const Expression &e) -> void {
            if (auto concat = e.as_if<ConcatenationExpression>()) {
                for (auto part : concat->operands() | std::views::reverse)
                    self(self, *part);
                return;
            }
            Place place(e.sourceRange);
            result.push_back({e, offset});
            offset += typeOf(*e.type).width;
        };
        visit(visit, left);
        return result;
    }

    // The bits of the assigned value that one of several targets receives. Within a
    // concatenation, read only the operands that hold them. In {y, z} = {z, x} the value of
    // y depends on z, but not on itself.
    ExprId valueFor(const Target &target, ExprId value, bool several) {
        if (!several) return value;
        return part(value, target.offset, typeOf(*target.expr.type).width);
    }

    ExprId part(ExprId value, unsigned offset, unsigned width) {
        if (offset == 0 && width == model.expressions.at(value).type.width) return value;
        const BitType type{width, false, static_cast<int>(width) - 1, 0};
        auto concat = std::get_if<Concat>(&model.expressions.at(value).value);
        if (!concat || concat->repeat != 1) return model.add(type, Select{value, offset});
        Concat result;
        unsigned low = 0;
        for (auto operand : std::vector(concat->parts) | std::views::reverse) {
            const auto high = low + model.expressions.at(operand).type.width;
            const auto first = std::max(low, offset), last = std::min(high, offset + width);
            if (first < last)
                result.parts.insert(result.parts.begin(), part(operand, first - low, last - first));
            low = high;
        }
        if (result.parts.size() == 1) return result.parts.front();
        return model.add(type, std::move(result));
    }

    // A simulator may assign the parts of a concatenation in any order.
    using Written = std::set<std::pair<string, unsigned>>;
    static void once(Written &written, const string &name, const Destination &dest,
                     const string &what = "a concatenation") {
        std::set<unsigned> bits;
        for (const auto &part : dest.parts)
            for (unsigned i = part.offset; i < part.offset + part.width; ++i)
                bits.insert(i);
        for (auto i : bits)
            require(written.emplace(name, i).second,
                    what + " may assign one bit twice: " + shown(name));
    }

    // Whether an index in this part reads a signal that a part of the concatenation assigns.
    // Nothing says whether that happens before or after the assignment.
    bool indexDependsOn(const Expression &part, const std::vector<Target> &assigned) const {
        // One signal can have several symbols, but only one name.
        auto key = [&](const ValueExpressionBase &ref) {
            return isSignal(ref) ? std::pair<const Symbol *, string>(nullptr, nameOf(ref))
                                 : std::pair(static_cast<const Symbol *>(&ref.symbol), string());
        };
        std::set<std::pair<const Symbol *, string>> changed;
        auto bases = makeVisitor(
            [](auto &self, const ElementSelectExpression &e) { e.value().visit(self); },
            [](auto &self, const RangeSelectExpression &e) { e.value().visit(self); },
            [&](auto &, const ValueExpressionBase &ref) { changed.insert(key(ref)); });
        for (const auto &target : assigned) target.expr.visit(bases);
        bool found = false;
        auto reads = makeVisitor(
            [&](auto &, const ValueExpressionBase &ref) { found |= changed.contains(key(ref)); },
            [&](auto &self, const CallExpression &call) {
                // A function can also read signals that are not among its arguments.
                found |= !call.isSystemCall();
                self.visitDefault(call);
            });
        auto indices = makeVisitor(
            [&](auto &self, const ElementSelectExpression &e) {
                e.selector().visit(reads);
                e.value().visit(self);
            },
            [&](auto &self, const RangeSelectExpression &e) {
                e.left().visit(reads);
                e.right().visit(reads);
                e.value().visit(self);
            });
        part.visit(indices);
        return found;
    }

    // One selection or access to a member: what it takes from the value before it.
    struct Step {
        const Expression &value;
        // The bits of one element, and the place of the first selected bit if it is constant.
        unsigned scale, offset;
        // Otherwise the index, the value that it has for the element at place 0, and the
        // number of selected elements.
        const Expression *selector = nullptr;
        int right = 0;
        unsigned count = 1;
    };

    // A variable of a block, a function or a task. It can have the name of a signal.
    static bool isLocal(const Symbol &symbol) {
        auto scope = symbol.getParentScope();
        return scope && (scope->asSymbol().kind == SymbolKind::StatementBlock ||
                         scope->asSymbol().kind == SymbolKind::Subroutine);
    }

    // Whether an expression names an array with one signal for each word. Other arrays
    // are combinational or belong to a block, and each is one long vector.
    bool isMemory(const Expression &e) const {
        auto n = e.as_if<ValueExpressionBase>();
        if (!n || !e.type->isUnpackedArray()) return false;
        const auto &signal = frontend::Hierarchy::signal(n->symbol);
        return (signal.kind == SymbolKind::Variable || signal.kind == SymbolKind::Net) &&
               !isLocal(signal) && memories.contains(nameOf(e));
    }
    // The memory of which this expression selects a word, with an index in each dimension.
    const ValueExpressionBase *memoryOf(const Expression &e) const {
        std::size_t indices = 0;
        auto base = &e;
        for (; auto element = base->as_if<ElementSelectExpression>(); ++indices)
            base = &element->value();
        if (!indices || !isMemory(*base) || memories.at(nameOf(*base)).size() != indices)
            return nullptr;
        return &base->as<ValueExpressionBase>();
    }

    // Nothing for the name of a signal, for a memory word and for all other values. The caller can
    // ask whether the selection is outside the declared range, which is an error otherwise.
    std::optional<Step> step(const Expression &e, bool *outside = nullptr) const {
        if (auto access = e.as_if<MemberAccessExpression>()) {
            auto field = access->member.as_if<FieldSymbol>();
            typeOf(*access->value().type);
            require(field != nullptr, "unsupported member");
            return Step{access->value(), 1, static_cast<unsigned>(field->bitOffset)};
        }
        auto element = e.as_if<ElementSelectExpression>();
        auto part = e.as_if<RangeSelectExpression>();
        if (!part && (!element || memoryOf(e))) return std::nullopt;
        const auto &value = element ? element->value() : part->value();
        typeOf(*value.type);
        const auto [range, scale] = elementsOf(*value.type);
        int left = 0, right = 0;
        if (element) {
            const auto fixed = constant(element->selector());
            if (!fixed.isInteger())
                return Step{value, scale, 0, &element->selector(), range.right};
            const auto i = fixed.integer().as<int>();
            require(i.has_value(), "invalid bit index");
            left = right = *i;
        } else {
            const auto kind = part->getSelectionKind();
            const bool up = kind == RangeSelectionKind::IndexedUp;
            right = index(part->right());
            if (kind != RangeSelectionKind::Simple) {
                const int width = right;
                require(width > 0 && width <= maxWidth, "invalid part select");
                if (!constant(part->left()).isInteger()) {
                    // The index names the lowest element for +: with a range such as [7:0] and
                    // for -: with a range such as [0:7]. Otherwise it names the highest one.
                    const bool lowest = range.isDescending() == up;
                    const int far = lowest ? 0 : range.isDescending() ? width - 1 : 1 - width;
                    return Step{value, scale, 0, &part->left(), range.right + far,
                                static_cast<unsigned>(width)};
                }
                // Order the bounds as declared.
                left = index(part->left());
                require(std::abs(std::int64_t{left}) <= 1 << 30, "invalid part select");
                const int end = up ? left + (width - 1) : left - (width - 1);
                const int low = std::min(left, end), high = std::max(left, end);
                left = range.isDescending() ? high : low;
                right = range.isDescending() ? low : high;
            } else {
                left = index(part->left());
            }
        }
        if (!range.containsPoint(left) || !range.containsPoint(right)) {
            require(outside, "selection outside declared range");
            *outside = true;
            return std::nullopt;
        }
        const auto high = range.translateIndex(left), low = range.translateIndex(right);
        require(high >= low && static_cast<unsigned>(high - low + 1) * scale ==
                                   typeOf(*e.type).width,
                "invalid selection direction or width");
        return Step{value, scale, static_cast<unsigned>(low) * scale};
    }

    // The value that a chain of selections starts from, and the place if all are constant.
    const Expression &rootOf(const Expression &e) const {
        if (auto access = e.as_if<MemberAccessExpression>()) return rootOf(access->value());
        if (auto part = e.as_if<RangeSelectExpression>()) return rootOf(part->value());
        auto element = e.as_if<ElementSelectExpression>();
        if (element && !memoryOf(e)) return rootOf(element->value());
        return e;
    }
    std::optional<unsigned> placeOf(const Expression &e) const {
        const auto last = step(e);
        if (!last) return 0;
        if (last->selector) return std::nullopt;
        const auto before = placeOf(last->value);
        if (!before) return std::nullopt;
        return *before + last->offset;
    }

    frontend::Moving moving(const Step &last, int past) {
        const auto range = last.value.type->getFixedRange();
        return {model,      expression(*last.selector, past),
                last.right, range.left < range.right,
                last.count, typeOf(*last.value.type).width / last.scale};
    }

    ExprId bitsOf(ExprId value, unsigned offset, unsigned width) {
        return model.add({width, false, static_cast<int>(width) - 1, 0}, Select{value, offset});
    }

    // Some bits of the value that a chain of selections starts from. Only these bits need a
    // value, and only their drivers are read.
    ExprId bitsAt(const Expression &root, BitType type, unsigned place, int past) {
        if (auto ref = root.as_if<ValueExpressionBase>(); ref && !frame.declared)
            if (const auto kind = frontend::Hierarchy::signal(ref->symbol).kind;
                kind == SymbolKind::Variable || kind == SymbolKind::FormalArgument ||
                kind == SymbolKind::Net)
                if (!bindings || !bindings->findLocal(&ref->symbol))
                    if (auto value = combinationalBits(nameOf(*ref), type, place)) return *value;
        return model.add(type, Select{expression(root, past), place});
    }

    // Read what a selection or an access to a member takes from a value. Elements outside the
    // declared range are unknown.
    ExprId selection(const Expression &e, BitType type, int past) {
        const auto &root = rootOf(e);
        if (const auto place = placeOf(e)) return bitsAt(root, type, *place, past);
        const auto last = step(e).value();
        const auto operand = expression(last.value, past);
        if (!last.selector) return model.add(type, Select{operand, last.offset});
        const auto part = moving(last, past);
        const int count = static_cast<int>(part.width), size = static_cast<int>(part.size);
        model.sharesTerms = true;
        if (auto places = part.all(model); last.scale > 1 && !places.empty()) {
            std::vector<ExprId> words;
            for (int place : places)
                words.push_back(model.add(
                    type, Select{operand, static_cast<unsigned>(place) * last.scale}));
            return frontend::choose(model, part.index.selector, std::move(words));
        }
        std::optional<ExprId> value, unknown;
        if (!part.inside())
            value = unknown = model.add(type, Unknown{model.outsideReads.size()});
        auto elements = [&](ExprId from, int first, int end) {
            return bitsOf(from, static_cast<unsigned>(first) * last.scale,
                          static_cast<unsigned>(end - first) * last.scale);
        };
        // A shift finds single bits. For wider elements compare the index with each place.
        for (int place : last.scale == 1 ? part.partial() : part.touching()) {
            const int first = std::max(place, 0), end = std::min(place + count, size);
            Concat word;
            if (end < place + count) word.parts.push_back(elements(*unknown, end - place, count));
            word.parts.push_back(elements(operand, first, end));
            if (first > place) word.parts.push_back(elements(*unknown, 0, first - place));
            const auto one = model.add(type, std::move(word));
            value = value ? model.add(type, Mux{part.at(model, place), one, *value}) : one;
        }
        if (last.scale == 1) {
            // A selection as wide as the value has only one place.
            const auto selected = model.add(type, part.width == part.size
                                                      ? Select{operand, 0}
                                                      : Select{operand, 0, part.index});
            value = value ? model.add(type, Mux{part.wholly(model), selected, *value}) : selected;
        }
        if (unknown) {
            const auto outside = model.add({1, false}, Unary{Unary::Not, part.wholly(model)});
            model.outsideReads.push_back(
                {sourceName(root), {}, {}, *unknown, outside, model.history(part.index.selector)});
        }
        return *value;
    }

    string sourceName(const Expression &root) const {
        if (auto memory = memoryOf(root)) return nameOf(*memory);
        // A constant can come from a package, which has no path.
        if (auto ref = root.as_if<ValueExpressionBase>();
            ref && ref->symbol.kind == SymbolKind::Parameter)
            return string(ref->symbol.name);
        return shown(nameOf(root));
    }

    // Where an assignment writes. Nothing happens to elements outside the declared range.
    // Single bits can stay together unless another selection follows.
    Destination destination(const Expression &e, bool follows = false) {
        const auto width = typeOf(*e.type).width;
        const auto &root = rootOf(e);
        if (const auto place = placeOf(e)) return {root, width, {{*place, width}}, true};
        const auto last = step(e).value();
        const auto before = destination(last.value, true);
        // Each word of a memory is written on its own.
        follows = follows || isMemory(root);
        Destination result{root, width, {}, false};
        std::optional<frontend::Moving> part;
        if (last.selector) part = moving(last, false);
        for (const auto &whole : before.parts) {
            require(!whole.moving && whole.width == before.width,
                    "unsupported selection from a part select");
            if (!part) {
                result.parts.push_back({whole.offset + last.offset, width, 0, whole.condition});
                continue;
            }
            if (last.scale == 1 && !follows) {
                result.parts.push_back({whole.offset, whole.width, 0, whole.condition, part});
                continue;
            }
            const int count = static_cast<int>(part->width), size = static_cast<int>(part->size);
            for (int place : part->touching()) {
                const int first = std::max(place, 0), end = std::min(place + count, size);
                const auto selected = part->at(model, place);
                result.parts.push_back({whole.offset + static_cast<unsigned>(first) * last.scale,
                                        static_cast<unsigned>(end - first) * last.scale,
                                        static_cast<unsigned>(first - place) * last.scale,
                                        whole.condition ? both(*whole.condition, selected)
                                                        : selected});
            }
        }
        return result;
    }

    // Give each word of a memory a register, or each element of an input an input of its own.
    // False if there are too many of them.
    bool declareMemory(const ValueSymbol &v, bool input = false, bool isFree = false) {
        std::vector<slang::ConstantRange> ranges;
        std::uint64_t count = 1;
        auto element = &v.getType();
        while (auto array = element->getCanonicalType().as_if<FixedSizeUnpackedArrayType>()) {
            ranges.push_back(array->range);
            count *= array->range.fullWidth();
            if (input && count > maxInputWords) return false;
            element = &array->elementType;
        }
        const auto type = typeOf(*element);
        const auto base = hierarchy.name(v), path = hierarchy.path(v);
        if (!input && count > maxWords) return use == Use::Bounded && declareLarge(v, *element, ranges);
        slang::ConstantValue start;
        if (auto init = hierarchy.firstValueOf(v)) {
            start = constant(*init);
            require(start.isUnpacked(), "constant initializer required");
        }
        auto declare = [&](auto &self, const string &name, const string &stored,
                           const slang::ConstantValue &value, std::size_t dimension) -> void {
            if (dimension == ranges.size()) {
                // The user can name single words if others have a driver.
                const bool isOpen = isFree || (!input && wanted.contains(name));
                auto &signals = input || isOpen ? model.inputs : model.states;
                require(signals.emplace(name, type).second, "duplicate memory word: " + name);
                shape(name, dimensionsOf(*element));
                declared.emplace(name, v.location);
                if (isOpen) {
                    require(!start, onlyUndriven + name);
                    model.free.emplace(name, isFree ? base : name);
                    if (path != base) model.storage.emplace(name, stored);
                }
                if (input || isOpen) return;
                driver[name].resize(type.width);
                if (path != base) model.storage.emplace(name, stored);
                if (!start) return;
                require(value.isInteger(), "constant initializer required");
                model.initial.emplace(name, literal(type, value.integer()));
                return;
            }
            const auto range = ranges[dimension];
            require(!start || (value.isUnpacked() && value.elements().size() == range.fullWidth()),
                    "constant initializer required");
            for (int i = range.lower();; ++i) {
                const auto place =
                    static_cast<std::size_t>(std::abs(std::int64_t{i} - range.left));
                self(self, frontend::Words::name(name, i), frontend::Words::name(stored, i),
                     start ? value.elements()[place] : value, dimension + 1);
                if (i == range.upper()) return;
            }
        };
        declare(declare, base, path, start, 0);
        if (input && !isFree)
            for (const auto &range : ranges)
                model.inputArrays[base].emplace_back(range.left, range.right);
        memories.emplace(base, std::move(ranges));
        return true;
    }

    // The words of a larger memory have no registers, only its accesses count.
    bool declareLarge(const ValueSymbol &v, const Type &element,
                      const std::vector<slang::ConstantRange> &ranges) {
        const auto name = hierarchy.name(v), path = hierarchy.path(v);
        const auto type = typeOf(element);
        LargeMemory memory{type, {}, {}};
        for (const auto &range : ranges)
            memory.ranges.emplace_back(range.lower(), range.upper());
        if (auto init = hierarchy.firstValueOf(v))
            memory.initial = literal(type, sameValue(constant(*init), name));
        model.large.emplace(name, std::move(memory));
        if (path != name) model.storage.emplace(name, path);
        declared.emplace(name, v.location);
        driver[name].resize(type.width);
        memories.emplace(name, ranges);
        return true;
    }

    // The value that all elements have.
    static slang::SVInt sameValue(const slang::ConstantValue &value, const string &name) {
        if (value.isInteger()) return value.integer();
        require(value.isUnpacked() && !value.elements().empty(), "constant initializer required");
        const auto first = sameValue(value.elements().front(), name);
        for (const auto &element : value.elements())
            require(exactlyEqual(sameValue(element, name), first), differentWords + name);
        return first;
    }

    bool isLarge(const string &name) const { return model.large.contains(name); }

    // The words of a memory from the right one on, so that the first holds the lowest bits.
    std::vector<string> wordsOf(const string &name) const {
        require(!isLarge(name), onlyWords + name);
        return allWords(name);
    }
    std::vector<string> allWords(const string &name) const {
        std::vector<string> words{name};
        for (const auto &range : memories.at(name)) {
            std::vector<string> next;
            for (const auto &prefix : words)
                for (int i = range.right;; i += range.right <= range.left ? 1 : -1) {
                    next.push_back(frontend::Words::name(prefix, i));
                    if (i == range.left) break;
                }
            words = std::move(next);
        }
        return words;
    }

    // The present value of a signal, with all words of a memory.
    ExprId valueOf(const string &name, BitType type) {
        if (memories.contains(name)) {
            Concat all;
            for (const auto &word : wordsOf(name) | std::views::reverse)
                all.parts.push_back(model.add(
                    (model.inputs.contains(word) ? model.inputs : model.states).at(word), word));
            return model.add(type, std::move(all));
        }
        if (auto value = combinationalBits(name, type, 0)) return *value;
        const auto source = behindHeld.find(name);
        if (auto latch = held.find(source == behindHeld.end() ? name : source->second);
            latch != held.end()) {
            Place place(latch->second.latch);
            throw std::invalid_argument(latch->second.reason);
        }
        require(model.inputs.contains(name) || model.states.contains(name) ||
                    model.splitInputs.contains(name),
                "unknown signal or clock used as data: " + name);
        return model.add(type, name);
    }

    // The value of the clock in a process that starts at both edges, unless the model has one
    // anyway. With one edge the value would be a constant, and in hardware a race.
    std::optional<ExprId> levelOf(const Expression &e) {
        const bool selects = ValueExpressionBase::isKind(e.kind) ||
                             e.kind == ExpressionKind::ElementSelect ||
                             e.kind == ExpressionKind::MemberAccess;
        if (!frame.level || frame.function || !selects ||
            hierarchy.bitOf(e) != frame.level->first)
            return std::nullopt;
        const auto clock = hierarchy.clockOf(e);
        if (!clock || hierarchy.hasValue(*clock)) return std::nullopt;
        require(!frame.sampling, "sampled functions cannot read the clock of the process");
        return model.add({1, false}, frame.level->second);
    }

    static inline const string initialWords =
        "combinational logic assigns an array with an initial value: ";

    // The signals of which a statement in clocked logic assigns something, also through tasks.
    void findAssigned(const Statement &body, std::set<string> &names) const {
        auto visit = [&](auto &self, const Expression &left) -> void {
            if (auto element = left.as_if<ElementSelectExpression>()) self(self, element->value());
            if (auto range = left.as_if<RangeSelectExpression>()) self(self, range->value());
            if (auto member = left.as_if<MemberAccessExpression>()) self(self, member->value());
            if (auto all = left.as_if<ConcatenationExpression>())
                for (auto operand : all->operands())
                    self(self, *operand);
            if (auto n = left.as_if<ValueExpressionBase>(); n && !isLocal(n->symbol))
                names.insert(hierarchy.name(n->symbol));
        };
        std::set<const SubroutineSymbol *> known;
        auto visitor = makeVisitor(
            [&](auto &, const AssignmentExpression &a) { visit(visit, a.left()); },
            [&](auto &self, const CallExpression &c) {
                if (auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine))
                    if (known.insert(*called).second) (*called)->getBody().visit(self);
            });
        body.visit(visitor);
    }

    // Combinational logic assigns this array, so it has no state.
    void becomeWire(const string &name) {
        require(!model.inputArrays.contains(name), "assignment to an input: " + name);
        if (auto it = model.large.find(name); it != model.large.end()) {
            require(!it->second.initial,
                    "combinational logic assigns an array with an initial value: " + name);
            std::uint64_t size = it->second.type.width;
            for (const auto &range : memories.at(name)) {
                size *= range.fullWidth();
                require(size <= 1u << 20, "expected at most 1048576 bits in an array");
            }
            const auto width = static_cast<unsigned>(size);
            model.large.erase(it);
            model.states.emplace(name, BitType{width, false, static_cast<int>(width) - 1, 0});
            driver[name].assign(width, nullptr);
            memories.erase(name);
            return;
        }
        const auto words = wordsOf(name);
        const auto width = model.signal(words.front()).width;
        const auto location = declared.at(words.front());
        const auto size = static_cast<unsigned>(words.size()) * width;
        require(size <= 1u << 20, "expected at most 1048576 bits in an array");
        frontend::Bits start(size);
        for (unsigned offset = 0; const auto &word : words) {
            if (auto it = model.initial.find(word); it != model.initial.end()) {
                require(clockedSignals.contains(name), initialWords + name);
                start.assign(offset, width, it->second);
                model.initial.erase(it);
            }
            offset += width;
            model.states.erase(word);
            model.inputs.erase(word);
            model.free.erase(word);
            model.storage.erase(word);
            model.shapes.erase(word);
            declared.erase(word);
            driver.erase(word);
        }
        if (clockedSignals.contains(name)) firstValues.emplace(name, std::move(start));
        model.states.emplace(name, BitType{size, false, static_cast<int>(size) - 1, 0});
        declared.emplace(name, location);
        driver[name].resize(size);
        memories.erase(name);
    }

    // The parts of a write to a whole memory or to several of its words, for each word.
    template <typename Body>
    void eachWord(const string &memory, const Destination &dest, Body body) const {
        unsigned offset = 0;
        for (const auto &word : wordsOf(memory)) {
            const auto width = model.states.at(word).width;
            for (const auto &place : dest.parts)
                if (place.offset <= offset && offset < place.offset + place.width)
                    body(word, Part{0, width, place.from + offset - place.offset, place.condition});
            offset += width;
        }
    }

    // The words that a selection with an index in each dimension can reach.
    frontend::Words memory(const Expression &word, int past) {
        return frontend::Words::indexed(model, nameOf(*memoryOf(word)), subscripts(word, past));
    }
    frontend::LargeAccess largeMemory(const Expression &word, int past) {
        return frontend::LargeAccess::indexed(model, nameOf(*memoryOf(word)),
                                              subscripts(word, past));
    }

    std::vector<frontend::Subscript> subscripts(const Expression &word, int past) {
        const auto name = nameOf(*memoryOf(word));
        std::vector<const Expression *> selectors;
        for (auto e = &word; auto element = e->as_if<ElementSelectExpression>();
             e = &element->value())
            selectors.push_back(&element->selector());
        std::vector<frontend::Subscript> subscripts;
        for (const auto &range : memories.at(name)) {
            const auto &selector = *selectors.back();
            selectors.pop_back();
            const auto value = constant(selector);
            if (!value.isInteger()) {
                subscripts.push_back({range.lower(), range.upper(), expression(selector, past)});
                continue;
            }
            const auto i = value.integer().as<int>();
            require(i.has_value(), "selection outside memory: " + name);
            subscripts.push_back({range.lower(), range.upper(), *i});
        }
        return subscripts;
    }

    ExprId unary(const UnaryExpression &u, BitType type, int past) {
        auto arg = expression(u.operand(), past);
        auto apply = [&](Unary::Op op) { return model.add(type, Unary{op, arg}); };
        auto negate = [&](ExprId id) { return model.add(type, Unary{Unary::Not, id}); };
        switch (u.op) {
            case UnaryOperator::Plus:
                return apply(Unary::Convert);
            case UnaryOperator::Minus:
                return apply(Unary::Negate);
            case UnaryOperator::LogicalNot:
                return apply(Unary::Not);
            case UnaryOperator::BitwiseNot:
                return apply(type.width == 1 ? Unary::Not : Unary::Invert);
            case UnaryOperator::BitwiseAnd:
                return apply(Unary::ReduceAnd);
            case UnaryOperator::BitwiseOr:
                return apply(Unary::ReduceOr);
            case UnaryOperator::BitwiseXor:
                return apply(Unary::ReduceXor);
            case UnaryOperator::BitwiseNand:
                return negate(apply(Unary::ReduceAnd));
            case UnaryOperator::BitwiseNor:
                return negate(apply(Unary::ReduceOr));
            case UnaryOperator::BitwiseXnor:
                return negate(apply(Unary::ReduceXor));
            default:
                throw std::invalid_argument("unsupported unary operation");
        }
    }

    // A constant left operand of && or || can decide the result. The right one is
    // then not part of the circuit and may contain an X/Z literal.
    std::optional<ExprId> decided(const BinaryExpression &b, BitType type) {
        bool either = b.op == BinaryOperator::LogicalOr;
        if (!either && b.op != BinaryOperator::LogicalAnd) return std::nullopt;
        auto right = &b.right();
        while (!right->syntax && right->as_if<ConversionExpression>())
            right = &right->as<ConversionExpression>().operand();
        auto value = constant(b.left());
        bool skip = value.isInteger() && !value.integer().hasUnknown() && value.isTrue() == either;
        if (right->syntax) (skip ? skipped : evaluated).insert(right->syntax);
        if (!skip) return std::nullopt;
        return model.add(type, either);
    }

    // A condition whose value is known is not read, but its operands may still be irrelevant.
    void noteDecided(const Expression &e) {
        auto b = e.unwrapImplicitConversions().as_if<BinaryExpression>();
        if (!b || (b->op != BinaryOperator::LogicalOr && b->op != BinaryOperator::LogicalAnd))
            return;
        noteDecided(b->left());
        if (!decided(*b, {1, false})) noteDecided(b->right());
    }

    SyntaxNodes unusedOperands() const {
        SyntaxNodes result;
        std::ranges::set_difference(skipped, evaluated, std::inserter(result, result.end()));
        return result;
    }

    ExprId negated(ExprId id) { return model.add({1, false}, Unary{Unary::Not, id}); }

    ExprId number(unsigned width, std::uint64_t value) {
        return literal({width, false, static_cast<int>(width) - 1, 0},
                       slang::SVInt(width, value, false));
    }

    // Move the bits of a constant amount directly. Otherwise the solver shifts.
    ExprId shift(const BinaryExpression &b, BitType type, int past) {
        const bool up =
            b.op == BinaryOperator::LogicalShiftLeft || b.op == BinaryOperator::ArithmeticShiftLeft;
        const bool sign = b.op == BinaryOperator::ArithmeticShiftRight && type.isSigned;
        const auto left = expression(b.left(), past);
        const auto constantAmount = constant(b.right());
        if (!constantAmount.isInteger())
            return model.add(type, Binary{up     ? Binary::ShiftLeft
                                          : sign ? Binary::ShiftRightSigned
                                                 : Binary::ShiftRight,
                                          left, expression(b.right(), past)});
        auto value = constantAmount.integer();
        require(!value.hasUnknown(), "X/Z bits in a constant");
        value.setSigned(false);
        const auto amount = std::min(value.as<unsigned>().value_or(type.width), type.width);
        const auto rest = type.width - amount;
        if (up && amount && rest)
            return model.add(type, Concat{{part(left, 0, rest), number(amount, 0)}});
        if (up && rest) return left;
        // Keep the sign of the type, which decides how a comparison reads the result.
        if (!rest && !sign) return literal(type, slang::SVInt(type.width, 0, false));
        const auto kept = part(left, std::min(amount, type.width - 1), std::max(rest, 1u));
        return model.add(type, Unary{sign ? Unary::SignExtend : Unary::Convert, kept});
    }

    // A power of a constant such as 2, whose exponent moves the only bit that is set, or a value
    // to the power of a constant.
    ExprId power(const BinaryExpression &b, BitType type, int past) {
        const auto one = literal(type, slang::SVInt(type.width, 1, false));
        if (auto exponent = constant(b.right()); exponent.isInteger()) {
            const auto count = exponent.integer().as<int>();
            require(count && *count >= 0 && *count <= 64, "expected an exponent from 0 to 64");
            auto result = one;
            auto square = expression(b.left(), past);
            for (auto rest = static_cast<unsigned>(*count); rest; rest /= 2) {
                if (rest % 2)
                    result = result == one
                                 ? square
                                 : model.add(type, Binary{Binary::Multiply, result, square});
                if (rest > 1) square = model.add(type, Binary{Binary::Multiply, square, square});
            }
            return result;
        }
        Place place(b.left().sourceRange);
        const auto base = constant(b.left());
        const auto bits = base.isInteger() && !base.integer().hasUnknown()
                              ? base.integer().countOnes()
                              : 0;
        require(bits == 1 && !base.integer().isNegative() && base.integer().getActiveBits() > 1,
                "expected a power of a constant such as 2 or with a constant exponent");
        const auto step = base.integer().getActiveBits() - 1;
        const auto exponent = expression(b.right(), past);
        const auto own = model.expressions.at(exponent).type;
        // The distance must not wrap around.
        const auto width = own.width + static_cast<unsigned>(std::bit_width(step));
        const BitType wide{width, false, static_cast<int>(width) - 1, 0};
        auto distance = model.add(wide, Unary{Unary::Convert, exponent});
        if (step > 1)
            distance = model.add(wide, Binary{Binary::Multiply, distance, number(width, step)});
        const auto result = model.add(type, Binary{Binary::ShiftLeft, one, distance});
        if (!own.isSigned) return result;
        // The reciprocal of a number above 1 is 0 as an integer.
        const auto zero = literal(type, slang::SVInt(type.width, 0, false));
        return model.add(type, Mux{part(exponent, own.width - 1, 1), zero, result});
    }

    // Shifts, products, quotients and remainders. Division by 0 would give X.
    std::optional<ExprId> arithmetic(const BinaryExpression &b, BitType type, int past) {
        static const std::map<BinaryOperator, Binary::Op> known{
            {BinaryOperator::Multiply, Binary::Multiply},
            {BinaryOperator::Divide, Binary::Divide},
            {BinaryOperator::Mod, Binary::Remainder}};
        const bool shifts = b.op == BinaryOperator::LogicalShiftLeft ||
                            b.op == BinaryOperator::LogicalShiftRight ||
                            b.op == BinaryOperator::ArithmeticShiftLeft ||
                            b.op == BinaryOperator::ArithmeticShiftRight;
        const auto op = known.find(b.op);
        if (!shifts && op == known.end() && b.op != BinaryOperator::Power) return std::nullopt;
        if (auto value = constant(b); value.isInteger() && !value.integer().hasUnknown())
            return literal(type, value.integer());
        if (shifts) return shift(b, type, past);
        if (b.op == BinaryOperator::Power) return power(b, type, past);
        if (b.op != BinaryOperator::Multiply) {
            Place divisor(b.right().sourceRange);
            auto value = constant(b.right());
            require(value.isInteger() && !value.integer().hasUnknown() && value.isTrue(),
                    "expected a constant divisor other than 0");
        }
        const auto left = expression(b.left(), past);
        return model.add(type, Binary{op->second, left, expression(b.right(), past)});
    }

    // In simulation "===" and "$isunknown" can tell an X from 0 and 1, which the model cannot.
    // Without an X they are the same as "==" and 0. The registers are known only at the end, and
    // so is whether anything depends on the result.
    ExprId comparison(BitType type, Binary value, const Expression &e, const char *name) {
        const auto result = model.add(type, value);
        comparisons.push_back({{result, value.left, value.right, {}}, e.sourceRange, name, current});
        return result;
    }

    // Whether the value has an X, which is a comparison with itself until the registers are known.
    ExprId isUnknown(ExprId id, BitType type, const Expression &e, const char *name, bool wanted) {
        bool onlyInputs = true;
        auto look = [&](auto &self, ExprId at) -> void {
            const auto &expr = model.expressions.at(at);
            if (auto name = std::get_if<string>(&expr.value))
                onlyInputs = onlyInputs &&
                             (model.inputs.contains(*name) || model.stable.contains(*name));
            else if (std::holds_alternative<Unknown>(expr.value) ||
                     std::holds_alternative<Access>(expr.value))
                onlyInputs = false;
            eachOperand(expr, [&](ExprId operand) { self(self, operand); });
        };
        look(look, id);
        if (onlyInputs) return model.add(type, !wanted);
        return comparison(type, Binary{wanted ? Binary::NotEqual : Binary::Equal, id, id}, e, name);
    }

    ExprId identical(const BinaryExpression &b, BitType type, int past) {
        if (auto value = constant(b); value.isInteger()) return literal(type, value.integer());
        const bool same = b.op == BinaryOperator::CaseEquality;
        const auto name = same ? "===" : "!==";
        // Nothing but an X equals a constant with an X.
        for (auto [one, other] : {std::pair(&b.left(), &b.right()), {&b.right(), &b.left()}})
            if (auto pattern = computed(*one);
                pattern.isInteger() && pattern.integer().hasUnknown())
                return isUnknown(expression(*other, past), type, b, name, same);
        const auto left = expression(b.left(), past), right = expression(b.right(), past);
        return comparison(type, Binary{same ? Binary::Equal : Binary::NotEqual, left, right}, b,
                          name);
    }

    ExprId binary(const BinaryExpression &b, BitType type, int past) {
        if (auto result = decided(b, type)) return *result;
        if (b.op == BinaryOperator::CaseEquality || b.op == BinaryOperator::CaseInequality)
            return identical(b, type, past);
        if (auto result = arithmetic(b, type, past)) return *result;
        if (b.op == BinaryOperator::WildcardEquality ||
            b.op == BinaryOperator::WildcardInequality) {
            const auto same = matches(expression(b.left(), past), b.right(), Wildcards::XZ, past);
            return b.op == BinaryOperator::WildcardEquality ? same : negated(same);
        }
        auto left = expression(b.left(), past);
        auto right = expression(b.right(), past);
        auto apply = [&](Binary::Op op) { return model.add(type, Binary{op, left, right}); };
        if (b.op == BinaryOperator::LogicalAnd) return apply(Binary::And);
        if (b.op == BinaryOperator::LogicalOr) return apply(Binary::Or);
        if (b.op == BinaryOperator::LogicalImplication)
            return model.add(type, Binary{Binary::Or, negated(left), right});
        if (b.op == BinaryOperator::LogicalEquivalence)
            return model.add(type, Binary{Binary::Equal, negated(left), negated(right)});
        // slang inserts the conversions required by each context.
        require(b.left().type->getBitWidth() == b.right().type->getBitWidth(),
                "unsupported binary operand widths");
        bool scalar = type.width == 1;
        switch (b.op) {
            case BinaryOperator::BinaryAnd:
                return apply(scalar ? Binary::And : Binary::BitAnd);
            case BinaryOperator::BinaryOr:
                return apply(scalar ? Binary::Or : Binary::BitOr);
            case BinaryOperator::BinaryXor:
                return apply(scalar ? Binary::NotEqual : Binary::BitXor);
            case BinaryOperator::BinaryXnor:
                if (scalar) return apply(Binary::Equal);
                return model.add(type, Unary{Unary::Invert, apply(Binary::BitXor)});
            case BinaryOperator::Equality:
                return apply(Binary::Equal);
            case BinaryOperator::Inequality:
                return apply(Binary::NotEqual);
            case BinaryOperator::Add:
                return apply(Binary::Add);
            case BinaryOperator::Subtract:
                return apply(Binary::Subtract);
            case BinaryOperator::LessThan:
                return apply(Binary::Less);
            case BinaryOperator::LessThanEqual:
                return apply(Binary::LessEqual);
            case BinaryOperator::GreaterThan:
                return apply(Binary::Greater);
            case BinaryOperator::GreaterThanEqual:
                return apply(Binary::GreaterEqual);
            default:
                throw std::invalid_argument("unsupported binary operation");
        }
    }

    // Compare a value with a constant that may contain wildcards, or with an expression.
    ExprId matches(ExprId value, const Expression &item, Wildcards wildcards, int past) {
        Place place(item.sourceRange);
        const auto type = model.expressions.at(value).type;
        require(!item.type->isUnpackedArray(), "expected no array in a set of values");
        require(type.width == typeOf(*item.type).width, "unsupported item width");
        const BitType bit{1, false};
        // A plain case compares like ===, where an X matches nothing but an X.
        require(wildcards != Wildcards::None || !dependsOnX(item), "X/Z bits in an item of case");
        auto known = wildcards == Wildcards::None ? slang::ConstantValue() : computed(item);
        if (!known.isInteger() || !known.integer().hasUnknown()) {
            require(known.isInteger() || !dependsOnX(item),
                    "X bits in a pattern that is not constant");
            return model.add(bit, Binary{Binary::Equal, value, expression(item, past)});
        }
        // checkLiterals accepts a plain literal here. This constant may also be a concatenation.
        auto &source = item.unwrapImplicitConversions();
        require(source.syntax, "X/Z bits in a constant");
        skipped.insert(source.syntax);
        std::optional<ExprId> all;
        const auto &word = known.integer();
        for (unsigned i = 0; i < type.width;) {
            const auto digit = word[static_cast<int>(i)];
            if (digit.isUnknown()) {
                require(wildcards == Wildcards::XZ || digit.value == slang::logic_t::Z_VALUE,
                        "X bits in an item of casez");
                ++i;
                continue;
            }
            auto end = i + 1;
            while (end < type.width && !word[static_cast<int>(end)].isUnknown())
                ++end;
            const auto width = end - i;
            auto expected = word.slice(static_cast<int>(end) - 1, static_cast<int>(i));
            const auto same =
                model.add(bit, Binary{Binary::Equal, part(value, i, width),
                                      literal({width, false, static_cast<int>(width) - 1, 0},
                                              std::move(expected))});
            all = all ? model.add(bit, Binary{Binary::And, *all, same}) : same;
            i = end;
        }
        return all ? *all : model.add(bit, true);
    }

    // One item of "inside": a value, or a range in which $ leaves a side open.
    ExprId member(ExprId value, const Expression &item, int past) {
        auto range = item.as_if<ValueRangeExpression>();
        if (!range) return matches(value, item, Wildcards::XZ, past);
        Place place(item.sourceRange);
        require(range->rangeKind == ValueRangeKind::Simple, "unsupported range of values");
        const auto type = model.expressions.at(value).type;
        auto side = [&](const Expression &bound, Binary::Op op) {
            if (bound.unwrapImplicitConversions().kind == ExpressionKind::UnboundedLiteral)
                return model.add({1, false}, true);
            const auto other = typeOf(*bound.type);
            require(other.width == type.width && other.isSigned == type.isSigned,
                    "unsupported range of values");
            return model.add({1, false}, Binary{op, value, expression(bound, past)});
        };
        const auto low = side(range->left(), Binary::GreaterEqual);
        return model.add({1, false},
                         Binary{Binary::And, low, side(range->right(), Binary::LessEqual)});
    }

    ExprId inside(const InsideExpression &e, int past) {
        const auto value = expression(e.left(), past);
        std::optional<ExprId> any;
        for (auto item : e.rangeList()) {
            const auto match = member(value, *item, past);
            any = any ? model.add({1, false}, Binary{Binary::Or, *any, match}) : match;
        }
        require(any.has_value(), "empty set of values");
        return *any;
    }

    // Add the bits in pairs, so that the sums stay as short as possible.
    ExprId countOnes(ExprId value, unsigned width) {
        std::vector<ExprId> sums;
        for (unsigned i = 0; i < width; ++i)
            sums.push_back(part(value, i, 1));
        for (unsigned size = 1; sums.size() > 1; ++size) {
            const BitType type{size + 1, false, static_cast<int>(size), 0};
            std::vector<ExprId> next;
            for (std::size_t i = 0; i < sums.size(); i += 2) {
                auto wide = [&](ExprId id) { return model.add(type, Unary{Unary::Convert, id}); };
                next.push_back(i + 1 == sums.size()
                                   ? wide(sums[i])
                                   : model.add(type, Binary{Binary::Add, wide(sums[i]),
                                                            wide(sums[i + 1])}));
            }
            sums = std::move(next);
        }
        return sums.front();
    }

    // At most one bit is set if x & (x - 1) is 0.
    ExprId oneHot(ExprId value, bool orNone) {
        const auto type = model.expressions.at(value).type;
        const BitType bit{1, false};
        const auto some = model.add(bit, Unary{Unary::ReduceOr, value});
        if (type.width == 1) return orNone ? model.add(bit, true) : some;
        const auto less = model.add(type, Binary{Binary::Subtract, value, number(type.width, 1)});
        const auto common = model.add(type, Binary{Binary::BitAnd, value, less});
        const auto most = negated(model.add(bit, Unary{Unary::ReduceOr, common}));
        return orNone ? most : model.add(bit, Binary{Binary::And, some, most});
    }

    static const SubroutineSymbol &bodyOf(const CallExpression &e) {
        const auto &f = *std::get<const SubroutineSymbol *>(e.subroutine);
        const bool task = f.subroutineKind == SubroutineKind::Task;
        require(!e.thisClass() && (!f.flags || isImported(f)),
                (task ? "unsupported task: " : "unsupported function: ") + string(f.name));
        return f;
    }

    // Execute a body. Arguments with a known value that it does not change can decide loops,
    // branches and indices, as the variables of loops do.
    void body(const SubroutineSymbol &f,
              const std::vector<std::pair<const Symbol *, slang::ConstantValue>> &known) {
        auto run = [&] {
            for (const auto &[argument, value] : known)
                bindings->createLocal(argument->as_if<ValueSymbol>(), value);
            execute(f.getBody());
            for (const auto &[argument, value] : known)
                bindings->deleteLocal(argument->as_if<ValueSymbol>());
        };
        known.empty() ? execute(f.getBody()) : withLocals(run);
        join(Exit::Return);
    }

    std::vector<std::pair<const Symbol *, slang::ConstantValue>>
    knownArguments(const CallExpression &e, const SubroutineSymbol &f) {
        auto [entry, added] = assigned.try_emplace(&f);
        auto &changed = entry->second;
        if (added) {
            auto change = [&](const Expression &left) {
                for (const auto &target : targets(left))
                    if (auto n = rootOf(target.expr).as_if<ValueExpressionBase>())
                        changed.insert(&n->symbol);
            };
            auto visitor = makeVisitor(
                [&](auto &self, const AssignmentExpression &a) {
                    change(a.left());
                    self.visitDefault(a);
                },
                [&](auto &self, const UnaryExpression &u) {
                    if (auto step = increment(u)) change(step->operand());
                    self.visitDefault(u);
                });
            f.getBody().visit(visitor);
        }
        std::vector<std::pair<const Symbol *, slang::ConstantValue>> known;
        for (std::size_t i = 0; i < f.getArguments().size(); ++i) {
            const auto &formal = *f.getArguments()[i];
            if (formal.direction != ArgumentDirection::In || changed.contains(&formal)) continue;
            auto value = constant(*e.arguments()[i]);
            if (!value.isInteger() || value.integer().hasUnknown()) continue;
            known.emplace_back(&formal, std::move(value));
        }
        return known;
    }

    // Read the body for these arguments.
    ExprId function(const CallExpression &e, int past) {
        const auto &f = bodyOf(e);
        const auto name = string(f.name);
        const bool imported = isImported(f);
        require(f.subroutineKind == SubroutineKind::Function && (imported || f.returnValVar) &&
                    !f.hasOutputArgs(),
                "unsupported function: " + name);
        if (imported) {
            for (auto argument : e.arguments())
                passArgument(*argument);
            return resultOf(e, f.getReturnType());
        }
        std::vector<ExprId> values;
        for (auto argument : e.arguments())
            values.push_back(expression(*argument, past));
        const auto known = knownArguments(e, f);
        require(calls.insert(&f).second, "recursive function: " + name);
        Place place(f.location);
        auto caller = std::exchange(frame, {});
        frame.function = &f;
        frame.clocked = caller.process || caller.clocked;
        // In $past the signals would need their earlier values.
        frame.follows = caller.follows && !caller.sampling;
        if (!caller.sampling) frame.path.locals = caller.path.locals;
        frame.path.guard = model.add({1, false}, true);
        for (std::size_t i = 0; i < values.size(); ++i)
            declare(*f.getArguments()[i], values[i]);
        declare(*f.returnValVar, std::nullopt);
        body(f, known);
        const auto type = typeOf(f.getReturnType());
        const auto &result = frame.path.locals.at(variables.at(f.returnValVar));
        require(result.known(0, type.width), "a path of the function gives no value: " + name);
        const auto value = result.read(model, type, 0);
        frame = std::move(caller);
        calls.erase(&f);
        return value;
    }

    // Execute the body of a task or of a function without a value in place of the call.
    void call(const CallExpression &e) {
        const auto &f = bodyOf(e);
        const bool imported = isImported(f);
        const auto name = string(f.name);
        const auto formals = f.getArguments();
        std::vector<std::optional<ExprId>> values;
        Written written;
        for (std::size_t i = 0; i < formals.size(); ++i) {
            const auto direction = formals[i]->direction;
            const auto &argument = *e.arguments()[i];
            Place place(argument.sourceRange);
            require(direction != ArgumentDirection::Ref, "unsupported ref argument: " + name);
            if (direction == ArgumentDirection::In) {
                if (imported)
                    passArgument(argument);
                else
                    values.push_back(expression(argument));
                continue;
            }
            const auto &actual = argument.as<AssignmentExpression>().left();
            require(!frame.process || writesVariables(actual),
                    "in a clocked process a task can only return variables of the block: " + name);
            for (const auto &target : targets(actual)) {
                const auto dest = destination(target.expr);
                require(dest.fixed, "expected a constant index at an output of " + name);
                once(written, nameOf(dest.base, true), dest, "the outputs of " + name);
            }
            if (direction == ArgumentDirection::Out || imported) {
                values.push_back(std::nullopt);
                continue;
            }
            const auto kind = actual.type->isSigned() ? Unary::SignExtend : Unary::Convert;
            values.push_back(
                model.add(typeOf(formals[i]->getType()), Unary{kind, expression(actual)}));
        }

        // The caller gets the outputs at the end.
        auto finish = [&](auto output) {
            for (std::size_t i = 0; i < formals.size(); ++i) {
                if (formals[i]->direction == ArgumentDirection::In) continue;
                const auto &argument = e.arguments()[i]->as<AssignmentExpression>();
                Place place(argument.sourceRange);
                blocking(argument.left(), [&] {
                    given = output(*formals[i]);
                    const auto value = expression(argument.right());
                    given.reset();
                    return value;
                });
            }
        };
        if (imported)
            return finish([&](const FormalArgumentSymbol &formal) {
                return resultOf(e, formal.getType(), formal.name);
            });

        const auto known = knownArguments(e, f);
        require(calls.insert(&f).second, "recursive task: " + name);
        const auto guard = frame.path.guard;
        const bool left = frame.path.left;
        std::set<string> outer;
        for (const auto &[variable, bits] : frame.path.locals)
            outer.insert(variable);
        auto returns = std::exchange(frame.exits[Exit::Return], {});
        const auto function = std::exchange(frame.function, &f);
        const bool task = std::exchange(frame.task, true);
        const bool follows = frame.follows;
        if (f.subroutineKind == SubroutineKind::Task && !frame.process) frame.follows = false;
        {
            Place place(f.location);
            for (std::size_t i = 0; i < formals.size(); ++i)
                declare(*formals[i], values[i]);
            body(f, known);
        }
        // Every path comes back.
        frame.path.guard = guard;
        frame.path.left = left;
        frame.function = function;
        frame.task = task;
        frame.follows = follows;
        frame.exits[Exit::Return] = std::move(returns);
        calls.erase(&f);

        finish([&](const FormalArgumentSymbol &formal) {
            const auto type = typeOf(formal.getType());
            const auto &result = frame.path.locals.at(variables.at(&formal));
            require(result.known(0, type.width),
                    "a path of the task gives no value: " + string(formal.name));
            return result.read(model, type, 0);
        });
        std::erase_if(frame.path.locals,
                      [&](const auto &local) { return !outer.contains(local.first); });
    }

    void declare(const VariableSymbol &symbol, std::optional<ExprId> value) {
        const auto type = typeOf(symbol.getType());
        const auto number = std::to_string(variables.size());
        const auto &name =
            variables.try_emplace(&symbol, ident(symbol.name) + "#" + number).first->second;
        variableTypes.insert_or_assign(name, type);
        // Each entry of the block starts without a value.
        auto &bits =
            frame.path.locals.insert_or_assign(name, frontend::Bits(type.width)).first->second;
        if (value) bits.assign(0, type.width, *value);
    }

    ExprId call(const CallExpression &e, BitType type, int past) {
        if (!e.isSystemCall()) return function(e, past);
        const auto function = e.getSubroutineName();
        static const std::set<std::string_view> constants{
            "$clog2", "$bits", "$size", "$left", "$right", "$low", "$high", "$increment",
            "$dimensions", "$unpacked_dimensions"};
        if (constants.contains(function))
            return fold(e, type, "expected a constant argument to " + string(function));
        static const std::set<std::string_view> samples{"$past", "$stable", "$changed", "$rose",
                                                        "$fell"};
        const auto arguments = e.arguments();
        if (function == "$isunknown" && arguments.size() == 1) {
            return isUnknown(expression(*arguments[0], past), type, e, "$isunknown", true);
        }
        const bool sample = samples.contains(function);
        require(sample || function == "$signed" || function == "$unsigned" ||
                    function == "$countones" || function == "$onehot" || function == "$onehot0",
                "unsupported call of " + string(function));
        int depth = 1;
        if (function == "$past" && arguments.size() == 2 &&
            arguments[1]->kind != ExpressionKind::EmptyArgument) {
            depth = index(*arguments[1]);
            require(depth > 0, "$past needs at least one sample");
        } else
            require(arguments.size() == 1, "unsupported arguments of " + string(function));
        if (sample) {
            require(past > 0 || frame.check, "sampled functions are only supported in assertions");
            return sampled(e, *arguments[0], type, depth, past);
        }
        const auto value = expression(*arguments[0], past);
        if (function == "$countones")
            return model.add(type, Unary{Unary::Convert,
                                         countOnes(value, model.expressions.at(value).type.width)});
        if (function == "$onehot" || function == "$onehot0")
            return oneHot(value, function == "$onehot0");
        return model.add(type, Unary{Unary::Convert, value});
    }

    // "past" tells how many earlier samples there are for certain.
    ExprId sampled(const CallExpression &e, const Expression &arg, BitType result, int depth,
                   int past) {
        const auto function = e.getSubroutineName();
        ++sampledCalls;
        // Read only preceding frames. Recurse without allowing
        // sampled calls in the argument so no negative time is ever read.
        const bool outer = std::exchange(frame.sampling, true);
        const bool check = std::exchange(frame.check, false);
        auto value = expression(arg);
        frame.sampling = outer;
        frame.check = check;
        const bool rises = function == "$rose", edge = rises || function == "$fell";
        // A transition samples the rightmost bit for either index direction.
        auto lowest = [&](ExprId id) {
            return model.expressions.at(id).type.width == 1
                       ? id
                       : model.add({1, false}, Select{id, 0});
        };
        if (edge) value = lowest(value);
        const auto type = model.expressions.at(value).type;
        auto since = [&](ExprId prior) {
            if (function == "$past") return model.add(result, Unary{Unary::Convert, prior});
            if (!edge)
                return model.add(result, Binary{function == "$stable" ? Binary::Equal
                                                                      : Binary::NotEqual,
                                                prior, value});
            const auto wasLow = negated(rises ? prior : value);
            return model.add(result, Binary{Binary::And, wasLow, rises ? value : prior});
        };
        auto prior = value;
        for (int i = 1; i < depth; ++i)
            prior = model.add(type, Unary{Unary::Past, prior});
        const auto after = function == "$past" ? model.add(result, Unary{Unary::Past, prior})
                                               : since(model.add(type, Unary{Unary::Past, prior}));
        if (past >= depth) return after;

        // The clock had no edge that long ago. The function then takes the value from the
        // declaration, which is X for a signal without one.
        std::optional<ExprId> before;
        if (const auto first = declaredValue(arg)) {
            before = since(edge ? lowest(*first) : *first);
        } else if (frame.check && function != "$past" && startsAsX(arg) &&
                   !uncertain().reason(value)) {
            // An X differs from every value, and leaving it for 1 or 0 counts as an edge.
            before = rises ? value : edge ? negated(value) : model.add(result, function != "$stable");
        } else {
            const auto open = model.add(type, Unknown{model.outsideReads.size()});
            before = since(open);
            // With several clocks the samples of the search do not count the edges of this one.
            const auto early = !model.hasSeveralClocks() && model.clocks.size() == 1
                                   ? model.add({1, false},
                                               Early{model.add({1, false}, true),
                                                     model.add({1, false}, false), depth})
                                   : model.add({1, false}, true);
            model.outsideReads.push_back({.memory = {},
                                          .literal = {},
                                          .processes = {},
                                          .value = open,
                                          .condition = early,
                                          .firstSample = 0,
                                          .start = position(e.sourceRange.start())});
        }
        return model.add(result, Early{*before, after, depth});
    }

    Uncertain &uncertain() {
        if (!unsure) unsure.emplace(model);
        return *unsure;
    }

    // The value that a signal has before the first edge for a sampled function. It comes from the
    // declaration, also for a wire. A two-state type starts with 0.
    ExprId atDeclaration(const Symbol &symbol, string name, BitType type) {
        // --stable holds a signal only from the start on.
        if (hierarchy.isFixed(symbol)) name = hierarchy.name(symbol);
        const auto variable = frontend::Hierarchy::signal(symbol).as_if<VariableSymbol>();
        if (variable && hierarchy.firstValueOf(*variable)) {
            require(!startOfC.contains(name),
                    "a sampled function reads a first value from a C function: " + name);
            if (auto it = replaced.find(name); it != replaced.end()) return it->second;
            if (auto it = tables.find(name); it != tables.end()) return it->second;
            if (auto it = model.initial.find(name); it != model.initial.end()) return it->second;
        }
        require(!symbol.as<ValueSymbol>().getType().isFourState(), "expected a first value");
        return literal(type, slang::SVInt(type.width, 0, false));
    }

    // The value of an expression from the declarations of its signals alone.
    std::optional<ExprId> declaredValue(const Expression &arg) {
        bool known = true;
        // A function in a property reads nothing but its arguments.
        arg.visit(makeVisitor([&](auto &, const ValueExpressionBase &value) {
            const auto &symbol = frontend::Hierarchy::signal(value.symbol);
            if (value.symbol.kind == SymbolKind::Parameter ||
                value.symbol.kind == SymbolKind::EnumValue)
                return;
            const auto variable = symbol.as_if<VariableSymbol>();
            known = known && !isLocal(symbol) && !isMemory(value) &&
                    ((variable && hierarchy.firstValueOf(*variable)) ||
                     !symbol.as<ValueSymbol>().getType().isFourState());
        }));
        if (!known) return std::nullopt;
        const bool outer = std::exchange(frame.declared, true);
        const auto result = expression(arg);
        frame.declared = outer;
        return result;
    }

    // Whether all bits of the expression are X if its signals are.
    bool startsAsX(const Expression &e) {
        if (auto value = e.as_if<ValueExpressionBase>()) {
            const auto &symbol = frontend::Hierarchy::signal(value->symbol);
            const auto variable = symbol.as_if<VariableSymbol>();
            return e.type->isFourState() && !e.type->isUnpackedArray() && !isLocal(symbol) &&
                   (symbol.kind == SymbolKind::Net ||
                    (variable && !hierarchy.firstValueOf(*variable)));
        }
        if (auto c = e.as_if<ConversionExpression>())
            return e.type->isFourState() && e.type->getBitWidth() <=
                                                c->operand().type->getBitWidth() &&
                   startsAsX(c->operand());
        if (auto u = e.as_if<UnaryExpression>()) return startsAsX(u->operand());
        if (auto b = e.as_if<BinaryExpression>()) {
            switch (b->op) {
                case BinaryOperator::Equality:
                case BinaryOperator::Inequality:
                case BinaryOperator::LessThan:
                case BinaryOperator::LessThanEqual:
                case BinaryOperator::GreaterThan:
                case BinaryOperator::GreaterThanEqual:
                case BinaryOperator::Add:
                case BinaryOperator::Subtract:
                case BinaryOperator::BinaryXor:
                case BinaryOperator::BinaryXnor:
                    return startsAsX(b->left()) || startsAsX(b->right());
                case BinaryOperator::BinaryAnd:
                case BinaryOperator::BinaryOr:
                case BinaryOperator::LogicalAnd:
                case BinaryOperator::LogicalOr:
                    return startsAsX(b->left()) && startsAsX(b->right());
                default:
                    return false;
            }
        }
        if (auto one = step(e)) return !one->selector && startsAsX(one->value);
        return false;
    }

    // Bits of a signal that the current block assigns or that has several drivers.
    std::optional<ExprId> combinationalBits(const string &name, BitType type, unsigned offset) {
        const auto &locals = frame.path.locals;
        if (auto local = locals.find(name); local != locals.end()) {
            auto own = type.width;
            if (!variableTypes.contains(name) && !frame.initial) {
                const auto first = drives.at(name).begin() + offset;
                own = static_cast<unsigned>(std::count(first, first + type.width, true));
            }
            if (own) {
                const auto &mine = local->second;
                const string early = "read before blocking assignment: " + shown(name);
                if (own == type.width) {
                    require(mine.known(offset, type.width), early);
                    return mine.read(model, type, offset);
                }
                // The other bits must be ones that never start the block again.
                frontend::Bits all(type.width);
                runs(drives.at(name), [&](unsigned first, unsigned width) {
                    const auto from = std::max(first, offset);
                    const auto end = std::min(first + width, offset + type.width);
                    if (from >= end) return;
                    require(mine.known(from, end - from), early);
                    const BitType part{end - from, false, static_cast<int>(end - from) - 1, 0};
                    all.assign(from - offset, part.width, mine.read(model, part, from));
                });
                const auto open = floating.find(name);
                for (unsigned i = 0; i < type.width; ++i) {
                    if (all.known(i, 1)) continue;
                    require(open != floating.end() && open->second.open[offset + i],
                            "read of bits inside and outside this block: " + name);
                    openBits(name, {offset + i, offset + i + 1});
                    all.assign(i, 1, parts.at(name).read(model, {1, false}, offset + i));
                }
                return all.read(model, type, 0);
            }
        }
        auto it = parts.find(name);
        if (it == parts.end()) return std::nullopt;
        if (!it->second.known(offset, type.width)) openBits(name, {offset, offset + type.width});
        return it->second.read(model, type, offset);
    }

    // The model has a signal for each group of bits without a driver that something reads. At the
    // end no register, clock or property may depend on it, unless the user wants it.
    void openBits(const string &name, Span near) {
        eachOpen(name, near, [&](const Named &one) {
            if (!parts.at(name).known(one.offset, one.type.width)) open(one, name);
        });
    }

    // The groups that have one of the bits "near".
    template <typename Body> void eachOpen(const string &name, Span near, Body body) const {
        runs(floating.at(name).open, [&](unsigned offset, unsigned width) {
            eachName(origins.at(name)->getType(), name, 0, {offset, offset + width}, near,
                     [&](const Named &one) {
                         body(one);
                         return true;
                     });
        });
    }
    template <typename Body> void eachOpen(const string &name, Body body) const {
        eachOpen(name, {0, floating.at(name).type.width}, body);
    }

    void open(const Named &one, const string &signal) {
        const bool isFree = wanted.contains(one.name);
        auto &signals = isFree ? model.inputs : model.states;
        require(signals.emplace(one.name, one.type).second, "duplicate signal: " + one.name);
        if (isFree) model.free.emplace(one.name, one.name);
        else undriven.insert(one.name);
        shape(one.name, one.dimensions);
        declared.emplace(one.name, declared.at(signal));
        if (const auto path = hierarchy.path(*origins.at(signal)); path != signal)
            model.storage.emplace(one.name, path + one.name.substr(signal.size()));
        parts.at(signal).assign(one.offset, one.type.width, model.add(one.type, one.name));
    }

    // Propagation extends using the context sign. A separate assignment conversion or
    // integral cast extends using the source sign.
    static bool extendsSign(const ConversionExpression &c) {
        return c.conversionKind == ConversionKind::Propagated ? c.type->isSigned()
                                                              : c.operand().type->isSigned();
    }

    // {<<4{x}} takes slices of x from the right. A wider target gets zeros on the right.
    ExprId streamed(const StreamingConcatenationExpression &stream, BitType type, int past) {
        Concat all;
        for (const auto &one : stream.streams()) {
            require(!one.withExpr, "unsupported streaming operator");
            all.parts.push_back(expression(*one.operand, past));
        }
        const auto width = static_cast<unsigned>(stream.getBitstreamWidth());
        const auto slice = static_cast<unsigned>(stream.getSliceSize());
        require(width > 0 && width <= type.width, "unsupported streaming operator");
        auto value = model.add({width, false, static_cast<int>(width) - 1, 0}, std::move(all));
        if (slice > 0) {
            Concat reversed;
            for (unsigned offset = 0; offset < width; offset += slice)
                reversed.parts.push_back(part(value, offset, std::min(slice, width - offset)));
            value = model.add(model.expressions.at(value).type, std::move(reversed));
        }
        if (width == type.width) return model.add(type, Unary{Unary::Convert, value});
        return model.add(type, Concat{{value, number(type.width - width, 0)}});
    }

    ExprId expression(const Expression &e, int past = false) {
        Place place(e.sourceRange);
        // Anything that computes with a Z gets no Z. "onOf" follows the same expressions.
        if (!drivenNets.empty() && !passesZ(e))
            return withoutZ([&] { return expression(e, past); });
        if (auto level = levelOf(e)) return *level;
        auto type = typeOf(*e.type);
        if (auto n = e.as_if<IntegerLiteral>()) return literal(e, n->getValue());
        if (auto n = e.as_if<UnbasedUnsizedIntegerLiteral>()) return literal(e, n->getValue());
        if (auto ref = e.as_if<ValueExpressionBase>()) {
            // Constants may come from a package. Signals may not, see Hierarchy::path.
            // An X in a two-state type would become 0, so it is most likely a mistake.
            require(!erasesX(ref->symbol),
                    "X/Z bits in a two-state constant: " + string(ref->symbol.name));
            const auto item = ref->symbol.as_if<EnumValueSymbol>();
            const auto parameter = ref->symbol.as_if<ParameterSymbol>();
            if (item || parameter) {
                const auto &value = item ? item->getValue() : parameter->getValue();
                require(!value.hasUnknown() || namesX(ref->symbol), "X/Z bits in a constant");
                return literal(e, item ? item->getType() : parameter->getType(), value);
            }
            if (auto value = bindings ? bindings->findLocal(&ref->symbol) : nullptr)
                return literal(type, value->integer());
            const auto name = nameOf(e);
            if (frame.declared) return atDeclaration(ref->symbol, name, type);
            return valueOf(name, type);
        }
        if (auto c = e.as_if<ConversionExpression>()) {
            require(!e.type->isUnpackedArray() && !c->operand().type->isUnpackedArray(),
                    "unsupported conversion of an array");
            if (auto stream = c->operand().as_if<StreamingConcatenationExpression>())
                return streamed(*stream, type, past);
            return model.add(type, Unary{extendsSign(*c) ? Unary::SignExtend : Unary::Convert,
                                         expression(c->operand(), past)});
        }
        if (auto u = e.as_if<UnaryExpression>()) return unary(*u, type, past);
        if (auto b = e.as_if<BinaryExpression>()) return binary(*b, type, past);
        if (auto c = e.as_if<ConditionalExpression>()) {
            require(c->conditions.size() == 1 && !c->conditions[0].pattern,
                    "unsupported condition");
            if (auto known = knownValue(*c->conditions[0].expr)) {
                noteDecided(*c->conditions[0].expr);
                const auto &chosen = known->isTrue() ? c->left() : c->right();
                return model.add(type, Unary{Unary::Convert, expression(chosen, past)});
            }
            const auto when =
                withoutZ([&] { return expression(*c->conditions[0].expr, past); });
            if (!drivenNets.empty()) choices.insert_or_assign(c, when);
            return model.add(type, Mux{when, expression(c->left(), past),
                                       expression(c->right(), past)});
        }
        if (auto c = e.as_if<ConcatenationExpression>()) {
            Concat concat;
            // Copying something 0 times has no bits, as in {{N{1'b0}}, a} for N = 0.
            for (auto element : c->operands())
                if (!element->type->isVoid()) concat.parts.push_back(expression(*element, past));
            require(!concat.parts.empty(), "empty concatenation");
            return model.add(type, std::move(concat));
        }
        if (auto r = e.as_if<ReplicationExpression>()) {
            int count = index(r->count());
            require(count > 0 && static_cast<unsigned>(count) <= type.width,
                    "invalid replication count");
            const bool any = dependsOnX(r->concat());
            require(!any || !callsC(r->concat()), "unsupported C function beside an X literal");
            return repeated(type, count, any,
                            [&] { return expression(r->concat(), past); });
        }
        if (auto array = memoryOf(e))
            return isLarge(nameOf(*array)) ? largeMemory(e, past).read(model)
                                           : memory(e, past).read(model);
        if (e.as_if<ElementSelectExpression>() || e.as_if<RangeSelectExpression>() ||
            e.as_if<MemberAccessExpression>())
            return selection(e, type, past);
        if (auto p = e.as_if<SimpleAssignmentPatternExpression>())
            return pattern(p->elements(), 1, type, past);
        if (auto p = e.as_if<StructuredAssignmentPatternExpression>())
            return pattern(p->elements(), 1, type, past);
        if (auto p = e.as_if<ReplicatedAssignmentPatternExpression>())
            return pattern(p->elements(), index(p->count()), type, past);
        if (e.kind == ExpressionKind::EmptyArgument) {
            require(given.has_value(), "expected an argument");
            return *given;
        }
        if (e.kind == ExpressionKind::LValueReference) {
            // The left operand of "y += a" is the present value of y.
            require(frame.modified, "expected an assignment with an operator");
            return expression(*frame.modified, past);
        }
        if (auto in = e.as_if<InsideExpression>()) return inside(*in, past);
        if (auto c = e.as_if<CallExpression>()) return call(*c, type, past);
        if (e.as_if<StringLiteral>()) return fold(e, type, "expected a string of known length");
        throw std::invalid_argument("unsupported RTL expression");
    }

    // The members of a structure or the elements of an array, from the left.
    ExprId pattern(std::span<const Expression *const> elements, int count, BitType type,
                   int past) {
        require(count > 0 && !elements.empty(), "empty assignment pattern");
        const bool any = std::ranges::any_of(elements, [&](auto e) { return dependsOnX(*e); });
        const BitType part{type.width / static_cast<unsigned>(count), false,
                           static_cast<int>(type.width) / count - 1, 0};
        require(count == 1 || std::ranges::none_of(elements, [](auto e) { return callsC(*e); }),
                "unsupported C function in a repeated assignment pattern");
        return repeated(type, count, any, [&] {
            Concat word;
            for (auto element : elements)
                word.parts.push_back(expression(*element, past));
            return model.add(part, std::move(word));
        });
    }

    // Copies of a value. In {8{1'bx}} each bit is an X of its own, so read it for each copy.
    template <typename Read>
    ExprId repeated(BitType type, int count, bool separate, Read read) {
        if (!separate) return model.add(type, Concat{{read()}, static_cast<unsigned>(count)});
        Concat all;
        for (int i = 0; i < count; ++i)
            all.parts.push_back(read());
        return model.add(type, std::move(all));
    }

    // Without a signal on its right-hand side an assignment runs only once, at the start. The
    // result of a C function then stays, so the signal is a register that never changes.
    void defineOnce(const string &name, ExprId value) {
        Results results;
        require(isAny(value, results) && !parts.contains(name) && !model.initial.contains(name) &&
                    !initialized.contains(name),
                "a C function has to give the whole first value of " + name);
        startWith(name, value);
    }

    // Several drivers can share a net. Each is on or off for each run of its bits, counted from
    // the right. The condition has one bit, or one for each bit of the run. Without a condition
    // the driver is always on.
    struct Run {
        unsigned width;
        std::optional<ExprId> on;
    };
    using Runs = std::vector<Run>;
    // What one driver gives some bits of a signal that can be Z or has several drivers.
    struct Contribution {
        unsigned offset;
        ExprId value;
        Runs runs;
    };
    std::map<string, std::vector<Contribution>> contributions;
    // The nets that several drivers can share and the ports of the top that something outside
    // drives as well, with their bits that have a driver.
    std::map<string, std::vector<bool>> sharedBits;
    std::set<string> sharedNets;
    // The bits of them that have several drivers, as all bits of a port of the top have.
    std::map<string, std::vector<bool>> contested;
    // The nets of the driver that is being read. Only there a Z has a meaning.
    string drivenNets;
    // Whether nothing reads the value of this driver while it is off.
    bool whileOff = false;
    // The conditions of the "? :" in it.
    std::map<const ConditionalExpression *, ExprId> choices;
    // The signals of which something needs to know whether they are Z.
    std::set<string> asked;

    static string isOn(const string &name) { return name + "!on"; }

    // Whether the bits of an operand of this expression are bits of its value, also as Z.
    static bool passesZ(const Expression &e) {
        switch (e.kind) {
            case ExpressionKind::IntegerLiteral:
            case ExpressionKind::UnbasedUnsizedIntegerLiteral:
            case ExpressionKind::NamedValue:
            case ExpressionKind::Conversion:
            case ExpressionKind::ConditionalOp:
            case ExpressionKind::Concatenation:
            case ExpressionKind::Replication:
                return true;
            default:
                return false;
        }
    }
    template <typename F> ExprId withoutZ(F read) {
        const auto nets = std::exchange(drivenNets, {});
        const auto off = std::exchange(whileOff, false);
        const auto value = read();
        drivenNets = nets;
        whileOff = off;
        return value;
    }

    Run cut(const Run &run, unsigned offset, unsigned width) {
        if (!run.on || model.expressions.at(*run.on).type.width == 1) return {width, run.on};
        return {width, part(*run.on, offset, width)};
    }
    Runs cut(const Runs &runs, unsigned offset, unsigned width) {
        Runs result;
        unsigned at = 0;
        for (const auto &run : runs) {
            const auto first = std::max(at, offset), end = std::min(at + run.width, offset + width);
            if (first < end) result.push_back(cut(run, first - at, end - first));
            at += run.width;
        }
        return result;
    }

    std::optional<bool> constantOf(const std::optional<ExprId> &on) const {
        if (!on) return true;
        const auto value = std::get_if<bool>(&model.expressions.at(*on).value);
        return value ? std::optional(*value) : std::nullopt;
    }

    // The condition for the bits of a run, one for each.
    ExprId maskOf(const Run &run) {
        const BitType type{run.width, false, static_cast<int>(run.width) - 1, 0};
        const auto on = run.on ? *run.on : model.add({1, false}, true);
        if (model.expressions.at(on).type.width == run.width) return on;
        return model.add(type, Concat{{on}, run.width});
    }

    // The runs of one of two drivers, which a condition selects.
    Runs chosen(ExprId when, const Runs &yes, const Runs &no) {
        std::set<unsigned> ends;
        unsigned width = 0;
        for (const auto *runs : {&yes, &no}) {
            unsigned at = 0;
            for (const auto &run : *runs)
                ends.insert(at += run.width);
            width = at;
        }
        require(!ends.empty() && *ends.rbegin() == width, "invalid driver");
        Runs result;
        for (unsigned at = 0; auto end : ends) {
            const auto a = cut(yes, at, end - at).front(), b = cut(no, at, end - at).front();
            const auto first = constantOf(a.on), second = constantOf(b.on);
            const auto size = end - at;
            at = end;
            if (first && first == second) {
                result.push_back({size, a.on});
            } else if (first && second) {
                result.push_back({size, *first ? when : negated(when)});
            } else {
                auto width = [&](const Run &run) {
                    return run.on ? model.expressions.at(*run.on).type.width : 1;
                };
                const bool single = width(a) == 1 && width(b) == 1;
                const Run one{single ? 1 : size, a.on}, two{single ? 1 : size, b.on};
                const BitType type{one.width, false, static_cast<int>(one.width) - 1, 0};
                result.push_back({size, model.add(type, Mux{when, maskOf(one), maskOf(two)})});
            }
        }
        return result;
    }

    // The bits of a driver that are not Z. It has been read, so its conditions are known.
    Runs onOf(const Expression &e, const Symbol *output = nullptr) {
        const auto width = typeOf(*e.type).width;
        const Runs always{{width, std::nullopt}};
        auto bitsOf = [&](const Symbol &symbol, unsigned offset) -> Runs {
            const auto &signal = frontend::Hierarchy::signal(symbol);
            if (!hierarchy.nets.canFloat(signal)) return always;
            const auto name = hierarchy.name(signal);
            const auto type = typeOf(signal.as<ValueSymbol>().getType());
            if (asked.insert(name).second) {
                model.states.emplace(isOn(name), BitType{type.width, false, type.left, type.right});
                declared.emplace(isOn(name), signal.location);
                origins.emplace(isOn(name), &signal.as<ValueSymbol>());
            }
            const auto all = model.add(model.states.at(isOn(name)), isOn(name));
            return {{width, part(all, offset, width)}};
        };
        if (frontend::Nets::hasZ(e)) {
            Runs result;
            const auto word = frontend::Nets::wordOf(e).value();
            for (unsigned i = 0; i < width; ++i) {
                const bool on = word[static_cast<int>(i)].value != slang::logic_t::Z_VALUE;
                if (!result.empty() && constantOf(result.back().on) == on) {
                    ++result.back().width;
                    continue;
                }
                result.push_back({1, on ? std::nullopt
                                        : std::optional(model.add({1, false}, false))});
            }
            return result;
        }
        if (e.kind == ExpressionKind::EmptyArgument && output) return bitsOf(*output, 0);
        if (auto c = e.as_if<ConditionalExpression>()) {
            const auto &condition = *c->conditions[0].expr;
            if (auto known = knownValue(condition))
                return onOf(known->isTrue() ? c->left() : c->right(), output);
            auto when = choices.at(c);
            if (model.expressions.at(when).type.width > 1)
                when = model.add({1, false}, Unary{Unary::ReduceOr, when});
            return chosen(when, onOf(c->left(), output), onOf(c->right(), output));
        }
        if (auto c = e.as_if<ConcatenationExpression>()) {
            Runs result;
            for (auto part : c->operands() | std::views::reverse)
                if (!part->type->isVoid())
                    for (const auto &run : onOf(*part, output))
                        result.push_back(run);
            return result;
        }
        if (auto r = e.as_if<ReplicationExpression>()) {
            Runs result;
            const auto one = onOf(r->concat(), output);
            for (int i = index(r->count()); i > 0; --i)
                result.insert(result.end(), one.begin(), one.end());
            return result;
        }
        if (auto c = e.as_if<ConversionExpression>()) {
            // A type with two states turns Z into 0.
            if (!e.type->isFourState() || !c->operand().type->isIntegral()) return always;
            auto result = onOf(c->operand(), output);
            const auto size = typeOf(*c->operand().type).width;
            if (width <= size) return cut(result, 0, width);
            const auto sign = cut(result, size - 1, 1).front();
            result.push_back({width - size, extendsSign(*c) ? sign.on : std::nullopt});
            return result;
        }
        if (e.as_if<ValueExpressionBase>() || e.as_if<ElementSelectExpression>() ||
            e.as_if<RangeSelectExpression>() || e.as_if<MemberAccessExpression>()) {
            const auto root = rootOf(e).as_if<ValueExpressionBase>();
            const auto place = placeOf(e);
            // With a variable index the value is open anyway while the driver is off.
            if (root && place && isSignal(*root)) return bitsOf(root->symbol, *place);
        }
        return always;
    }

    // Read the right side of the driver of some nets, which can be Z.
    ExprId driverValue(const Expression &e, const string &nets, bool off) {
        drivenNets = nets;
        whileOff = off;
        const auto value = expression(e);
        drivenNets.clear();
        whileOff = false;
        return value;
    }

    // The places in the shared nets of the design that some bits of a signal stand for. An inout
    // port of a child passes its drivers on to what it is connected to.
    struct Spot {
        string net;
        unsigned offset, width, from;
    };
    void findSpots(const Symbol &symbol, const Spot &spot, std::vector<Spot> &result) {
        const auto port = hierarchy.inouts.find(&symbol);
        if (port == hierarchy.inouts.end()) {
            require(!hierarchy.childInputs.contains(&symbol), "assignment to a connected port");
            require(!wanted.contains(spot.net), onlyUndriven + spot.net);
            result.push_back(spot);
            return;
        }
        for (const auto &target : targets(port->second->left())) {
            Place place(target.expr.sourceRange);
            const auto width = typeOf(*target.expr.type).width;
            const auto first = std::max(target.offset, spot.offset);
            const auto end = std::min(target.offset + width, spot.offset + spot.width);
            if (first >= end) continue;
            const auto [signal, offset] = netAt(target.expr);
            findSpots(*signal, {hierarchy.name(*signal), offset + (first - target.offset),
                                end - first, spot.from + (first - spot.offset)}, result);
        }
    }
    // The net of which an expression on the left side selects some bits, and the first bit.
    std::pair<const Symbol *, unsigned> netAt(const Expression &target) const {
        const auto root = rootOf(target).as_if<ValueExpressionBase>();
        const auto place = placeOf(target);
        require(root && place, "expected a constant index in a continuous assignment");
        return {&frontend::Hierarchy::signal(root->symbol), *place};
    }
    // These places for one target of an assignment, or nothing if it is no shared net.
    std::vector<Spot> spotsOf(const Expression &target) {
        std::vector<Spot> result;
        const auto root = rootOf(target).as_if<ValueExpressionBase>();
        if (!root || !hierarchy.nets.isShared(frontend::Hierarchy::signal(root->symbol)))
            return result;
        const auto [signal, offset] = netAt(target);
        findSpots(*signal, {hierarchy.name(*signal), offset, typeOf(*target.type).width, 0},
                  result);
        return result;
    }

    // Note the bits of shared nets that an assignment drives.
    void claimShared(const Expression &target) {
        for (const auto &spot : spotsOf(target)) {
            require(model.states.contains(spot.net), "invalid combinational assignment target");
            auto &bits = sharedBits[spot.net], &several = contested[spot.net];
            bits.resize(model.states.at(spot.net).width);
            several.resize(bits.size());
            for (auto at = spot.offset; at < spot.offset + spot.width; ++at) {
                several[at] = several[at] || bits[at];
                bits[at] = true;
            }
        }
    }
    // Whether an assignment has some bits of a net for itself. Its value also counts there while
    // it is Z, so that whatever reads the net then finds the same value as in the source of the Z.
    bool isAlone(const Expression &target) {
        for (const auto &spot : spotsOf(target)) {
            const auto &several = contested.at(spot.net);
            const auto first = several.begin() + spot.offset;
            if (std::find(first, first + spot.width, false) != first + spot.width) return true;
        }
        return false;
    }

    // Add what an assignment drives there, or whether its value is Z.
    void contribute(const Expression &target, ExprId value, const Runs &runs) {
        for (const auto &[net, offset, width, from] : spotsOf(target))
            contributions[net].push_back({offset, part(value, from, width),
                                          cut(runs, from, width)});
    }

    // Give a net or the input of a child the value of an expression.
    void connect(const string &name, const Expression &e, const Symbol &symbol) {
        const auto known = callsOfC.size();
        const bool isShared =
            hierarchy.nets.isShared(symbol) && !hierarchy.inouts.contains(&symbol);
        const bool alone = !isShared || std::ranges::contains(contested.at(name), false);
        const auto value = driverValue(e, name, !alone);
        noteStarts(known, e, {});
        if (isShared || hierarchy.nets.canFloat(symbol))
            contributions[name].push_back({0, value, onOf(e)});
        if (isShared) {
            require(readsSignals(e) || functionIn(value).empty(), sharedOnce + name);
            return;
        }
        if (!readsSignals(e) && !functionIn(value).empty())
            defineOnce(name, value);
        else
            define(name, value);
    }

    // Note which signals start the calls of C functions again that have come up since "first".
    void noteStarts(std::size_t first, const auto &code, const Drives &own) {
        if (first == callsOfC.size()) return;
        const auto signals = triggers(code, own);
        for (const auto &[read, range] : callsOfC | std::views::drop(first))
            model.outsideReads.at(read).starts = signals;
    }

    // If a clock started a call again, two processes at one edge could read different results.
    void checkCalls() {
        for (const auto &[read, range] : callsOfC) {
            auto &starts = model.outsideReads.at(read).starts;
            const auto missing = std::erase_if(starts, [&](const string &name) {
                if (name.empty() || model.inputs.contains(name) || model.states.contains(name) ||
                    model.definitions.contains(name))
                    return false;
                Place place(range);
                require(parts.contains(name), "unknown signal or clock used as data: " + name);
                return true;
            });
            // Some bits of this signal have no driver.
            if (missing) starts.emplace();
        }
    }

    static bool readsSignals(const Expression &e) {
        bool result = false;
        e.visit(makeVisitor([&](auto &, const ValueExpressionBase &value) {
            result = result || (value.symbol.kind != SymbolKind::Parameter &&
                                value.symbol.kind != SymbolKind::EnumValue);
        }));
        return result;
    }

    void define(const string &name, ExprId value) {
        require(model.states.contains(name) && !hasFirstValue(name),
                "expected an uninitialized combinational destination: " + name);
        require(model.states.at(name).width == model.expressions.at(value).type.width,
                "combinational assignment width mismatch");
        require(model.definitions.emplace(name, value).second,
                "multiple combinational drivers for " + name);
    }

    static constexpr auto sharedOnce =
        "a C function without a signal among its arguments cannot drive a net with several "
        "drivers: ";

    // An unknown value of some bits of a net.
    ExprId openValue(unsigned width, ExprId condition, string OutsideRead::*kind,
                     const string &net) {
        const BitType type{width, false, static_cast<int>(width) - 1, 0};
        const auto any = model.add(type, Unknown{model.outsideReads.size()});
        model.outsideReads.push_back({.memory = {}, .literal = {}, .processes = {}, .value = any,
                                      .condition = condition, .firstSample = 0});
        model.outsideReads.back().*kind = net;
        return any;
    }

    // The value of some bits of a shared net from the drivers that these bits have.
    // "any" gets the condition under which one of them is on.
    ExprId sharedValue(const string &net, unsigned width, const std::vector<Contribution> &all,
                       std::optional<ExprId> outside, Run &any) {
        const BitType type{width, false, static_cast<int>(width) - 1, 0};
        const BitType bit{1, false};
        auto combine = [&](Binary::Op op, ExprId a, ExprId b) {
            return model.add(type, Binary{op, a, b});
        };
        auto invert = [&](ExprId a) { return model.add(type, Unary{Unary::Invert, a}); };
        auto isSome = [&](ExprId a) {
            return width == 1 ? a : model.add(bit, Unary{Unary::ReduceOr, a});
        };
        any = {width, model.add(bit, false)};
        for (const auto &one : all) {
            const auto &on = one.runs.front().on;
            if (constantOf(on) == false) continue;
            if (constantOf(any.on) == false) {
                any.on = on;
            } else if (!on || !any.on) {
                any.on.reset();
            } else {
                const bool single = model.expressions.at(*on).type.width == 1 &&
                                    model.expressions.at(*any.on).type.width == 1;
                any.on = single ? model.add(bit, Binary{Binary::Or, *any.on, *on})
                                : combine(Binary::BitOr, maskOf(any), maskOf({width, on}));
            }
        }
        // What the net has while a driver of a bit is on.
        std::optional<ExprId> value;
        std::vector<Contribution> active;
        std::ranges::copy_if(all, std::back_inserter(active), [&](const auto &one) {
            return constantOf(one.runs.front().on) != false;
        });
        if (active.size() == 1) {
            value = active.front().value;
        } else if (!active.empty()) {
            std::optional<ExprId> ones, zeros;
            for (const auto &one : active) {
                const auto &on = one.runs.front().on;
                const auto mask = maskOf({width, on});
                const auto high = on ? combine(Binary::BitAnd, mask, one.value) : one.value;
                const auto low = on ? combine(Binary::BitAnd, mask, invert(one.value))
                                    : invert(one.value);
                ones = ones ? combine(Binary::BitOr, *ones, high) : high;
                zeros = zeros ? combine(Binary::BitOr, *zeros, low) : low;
            }
            const auto both = combine(Binary::BitAnd, *ones, *zeros);
            const auto open = openValue(width, isSome(both), &OutsideRead::conflict, net);
            value = combine(Binary::BitAnd, *ones,
                            combine(Binary::BitOr, invert(*zeros), open));
        }
        if (!any.on) return *value;
        const auto off = invert(maskOf(any));
        if (!outside) outside = openValue(width, isSome(off), &OutsideRead::floating, net);
        if (!value) return *outside;
        if (model.expressions.at(*any.on).type.width == 1)
            return model.add(type, Mux{*any.on, *value, *outside});
        return combine(Binary::BitOr, combine(Binary::BitAnd, maskOf(any), *value),
                       combine(Binary::BitAnd, off, *outside));
    }

    // Give every shared net its value. Then nothing depends on its drivers any more.
    void shareNets() {
        for (const auto &[net, bits] : sharedBits) {
            Place place(declared.at(net));
            const auto width = static_cast<unsigned>(bits.size());
            const auto found = contributions.find(net);
            const auto all = found == contributions.end() ? std::vector<Contribution>()
                                                          : found->second;
            std::set<unsigned> ends{width};
            for (const auto &one : all) {
                ends.insert(one.offset);
                for (auto at = one.offset; const auto &run : one.runs)
                    ends.insert(at += run.width);
            }
            ends.erase(0);
            const auto port = model.inouts.find(net);
            std::optional<ExprId> outside;
            if (port != model.inouts.end()) {
                auto &input = port->second.outside;
                input = net + "!outside";
                model.inputs.emplace(input, port->second.type);
                declared.emplace(input, declared.at(net));
                outside = model.add(port->second.type, input);
            }
            frontend::Bits value(width);
            Concat driven;
            for (unsigned at = 0; const auto end : ends) {
                const auto size = end - at;
                std::vector<Contribution> here;
                for (const auto &one : all) {
                    const auto first = one.offset;
                    const auto last = first + model.expressions.at(one.value).type.width;
                    if (first <= at && end <= last)
                        here.push_back({0, part(one.value, at - first, size),
                                        cut(one.runs, at - first, size)});
                }
                Run any{size, std::nullopt};
                if (!contested.at(net)[at] && here.size() == 1) {
                    value.assign(at, size, here.front().value);
                    any = here.front().runs.front();
                } else if (!here.empty() || outside)
                    value.assign(at, size,
                                 sharedValue(net, size, here,
                                             outside ? std::optional(part(*outside, at, size))
                                                     : std::nullopt,
                                             any));
                else
                    any.on = model.add({1, false}, false);
                driven.parts.insert(driven.parts.begin(), maskOf(any));
                at = end;
            }
            defineBits(net, bits, value);
            const BitType type{width, false, static_cast<int>(width) - 1, 0};
            if (outside) port->second.driven = model.add(type, std::move(driven));
            else if (asked.contains(net)) define(isOn(net), model.add(type, std::move(driven)));
        }
        // The other signals have one driver for each bit.
        for (const auto &name : asked) {
            if (model.definitions.contains(isOn(name))) continue;
            const auto type = model.states.at(isOn(name));
            frontend::Bits on(type.width);
            on.assign(0, type.width, maskOf({type.width, std::nullopt}));
            for (const auto &one : contributions[name])
                for (auto at = one.offset; const auto &run : one.runs) {
                    on.assign(at, run.width, maskOf(run));
                    at += run.width;
                }
            define(isOn(name), on.read(model, type, 0));
        }
    }

    // An assign statement, or the connection of a child's output.
    struct Continuous {
        const AssignmentExpression &assignment;
        const Symbol *output = nullptr;
    };

    bool drivesShared(const Expression &left) const {
        return std::ranges::any_of(targets(left), [&](const auto &target) {
            const auto root = rootOf(target.expr).template as_if<ValueExpressionBase>();
            return root &&
                   hierarchy.nets.isShared(frontend::Hierarchy::signal(root->symbol));
        });
    }

    static Continuous assignmentOf(const ContinuousAssignSymbol &symbol) {
        Place place(symbol.getAssignment().sourceRange);
        auto a = symbol.getAssignment().as_if<AssignmentExpression>();
        require(a && !a->timingControl && !a->isCompound() && !a->isNonBlocking() &&
                    !symbol.getDriveStrength().first && !symbol.getDriveStrength().second,
                "expected a continuous assignment without strength");
        return {*a};
    }

    void continuous(const Continuous &one, const Drives &driven) {
        const auto &a = one.assignment;
        const bool shares = drivesShared(a.left());
        if (driven.empty() && !shares) return;
        Place place(a.sourceRange);
        std::map<string, frontend::Bits> values;
        for (const auto &[name, bits] : driven)
            values.emplace(name, static_cast<unsigned>(bits.size()));
        const auto parts = targets(a.left());
        std::vector<Destination> places;
        Written written;
        for (const auto &target : parts) {
            Place part(target.expr.sourceRange);
            places.push_back(destination(target.expr));
            require(places.back().fixed, "expected a constant index in a continuous assignment");
            once(written, nameOf(places.back().base), places.back());
        }
        if (one.output)
            given = valueOf(hierarchy.readAs(*one.output),
                            typeOf(one.output->as<ValueSymbol>().getType()));
        const auto calls = callsOfC.size();
        // An inout port of a child has the name of the net that it belongs to.
        string nets;
        std::set<string> known;
        auto note = [&](const string &net) {
            if (known.insert(net).second) nets += (nets.empty() ? "" : ", ") + net;
        };
        for (const auto &target : parts) {
            const auto spots = spotsOf(target.expr);
            for (const auto &spot : spots)
                note(spot.net);
            if (spots.empty()) note(nameOf(rootOf(target.expr)));
        }
        const bool alone = !driven.empty() || std::ranges::any_of(parts, [&](const auto &target) {
            return isAlone(target.expr);
        });
        auto rhs = driverValue(a.right(), nets, !alone);
        noteStarts(calls, a.right(), driven);
        given.reset();
        std::optional<Runs> runs;
        for (std::size_t i = 0; i < parts.size(); ++i) {
            auto value = valueFor(parts[i], rhs, parts.size() > 1);
            require(model.expressions.at(value).type.width == places[i].width,
                    "combinational assignment width mismatch");
            const auto &symbol = frontend::Hierarchy::signal(
                places[i].base.as<ValueExpressionBase>().symbol);
            const auto name = hierarchy.name(symbol);
            const bool isShared = hierarchy.nets.isShared(symbol);
            if (isShared || hierarchy.nets.canFloat(symbol)) {
                if (!runs) runs = onOf(a.right(), one.output);
                const auto own = cut(*runs, parts[i].offset, places[i].width);
                if (isShared) contribute(parts[i].expr, value, own);
                else contributions[name].push_back({places[i].parts.front().offset, value, own});
            }
            if (isShared) {
                require(readsSignals(a.right()) || functionIn(rhs).empty(), sharedOnce + name);
                continue;
            }
            values.at(name)
                .assign(places[i].parts.front().offset, places[i].width, value);
        }
        const bool once = !readsSignals(a.right()) && !functionIn(rhs).empty();
        for (const auto &[name, bits] : driven)
            if (once)
                defineOnce(name, values.at(name).read(model, model.states.at(name), 0));
            else
                defineBits(name, bits, values.at(name));
    }

    // Record the bits that a combinational assignment can write.
    void claim(const Expression &left) {
        for (const auto &target : targets(left))
            claimPart(target.expr);
    }
    // The same for a continuous assignment, which can also drive a shared net.
    void claimNets(const Expression &left) {
        for (const auto &target : targets(left))
            if (drivesShared(target.expr)) claimShared(target.expr);
            else claimPart(target.expr, false);
    }

    // In a block a constant index can lie outside the declared range, because nothing need get to
    // the assignment. Reading the block rejects the others.
    void claimPart(const Expression &target, bool inBlock = true) {
        Place place(target.sourceRange);
        const auto &root = rootOf(target);
        const auto word = memoryOf(root);
        const auto &base = word ? *word : root;
        if (isMemory(base)) becomeWire(nameOf(base, true));
        // Nothing outside a block or a task reads its variables.
        if (auto n = base.as_if<NamedValueExpression>(); n && isLocal(n->symbol)) return;
        auto name = nameOf(base, true);
        if (auto it = held.find(name); it != held.end())
            throw std::invalid_argument(it->second.reason);
        require(model.states.contains(name), "invalid combinational assignment target");
        const auto width = model.states.at(name).width;
        auto &bits = drives.try_emplace(name, width).first->second;
        // With a variable index, the statement drives all elements that it can select.
        auto part = &target;
        for (;;) {
            bool outside = false;
            const auto last = step(*part, inBlock ? &outside : nullptr);
            if (!last || !last->selector) break;
            part = &last->value;
        }
        for (auto first : placesOf(*part, inBlock))
            std::fill_n(bits.begin() + first, typeOf(*part->type).width, true);
    }

    // All places at which a selection can begin. In a block there is none if a constant index
    // lies outside the declared range.
    std::vector<unsigned> placesOf(const Expression &e, bool inBlock) const {
        bool outside = false;
        const auto last = step(e, inBlock ? &outside : nullptr);
        if (outside) return {};
        if (!last) return {0};
        const auto before = placesOf(last->value, inBlock);
        std::vector<unsigned> result;
        const auto elements = typeOf(*last->value.type).width / last->scale;
        for (auto place : before)
            if (last->selector)
                for (unsigned i = 0; i + last->count <= elements; ++i)
                    result.push_back(place + i * last->scale);
            else
                result.push_back(place + last->offset);
        return result;
    }

    // Call the function with the offset and the width of each group of adjacent set bits.
    template <typename Body> static void runs(const std::vector<bool> &bits, Body body) {
        for (auto first = std::ranges::find(bits, true); first != bits.end();) {
            auto last = std::find(first, bits.end(), false);
            body(static_cast<unsigned>(first - bits.begin()), static_cast<unsigned>(last - first));
            first = std::find(last, bits.end(), true);
        }
    }

    // The bits that one driver assigns, with their name in the source if they have one.
    Named partOf(const string &name, unsigned offset, unsigned width) const {
        const Span bits{offset, offset + width};
        std::optional<Named> result;
        eachName(origins.at(name)->getType(), name, 0, bits, bits, [&](const Named &one) {
            if (one.offset == offset && one.type.width == width) result = one;
            return false;
        });
        if (result) return *result;
        const auto high = static_cast<int>(width) - 1;
        return {name + "!" + std::to_string(offset + width - 1) + ":" + std::to_string(offset),
                offset, {width, false, high, 0}, {}};
    }
    string partName(const string &name, unsigned offset, unsigned width) const {
        return partOf(name, offset, width).name;
    }

    Named addPart(const string &name, unsigned offset, unsigned width,
                  slang::SourceLocation location) {
        auto part = partOf(name, offset, width);
        model.states.emplace(part.name, part.type);
        declared.emplace(part.name, location);
        partPlaces.emplace(part.name, std::pair{name, offset});
        return part;
    }

    struct Driver {
        Drives drives;
        slang::SourceLocation location;
        // What the text of a block assigns, also in passes of a loop that never happen.
        Drives written = {};
    };

    // A constant expression as a single literal.
    ExprId literalOf(ExprId id) {
        const auto type = model.expressions.at(id).type;
        const auto bits = model.constantBits(id).value();
        slang::SVInt value(type.width, 0, false);
        for (unsigned i = 0; i < type.width; ++i)
            if (const auto at = static_cast<int>(i); bits[i])
                value.set(at, at, slang::SVInt(1, 1, false));
        return literal(type, value);
    }

    // Bits that only clocked logic can assign become registers with a name of the source.
    void addRegisters(const string &name, Span bits, frontend::Bits &value) {
        const auto path = hierarchy.path(*origins.at(name));
        eachName(origins.at(name)->getType(), name, 0, bits, bits, [&](const Named &one) {
            const Span own{one.offset, one.offset + one.type.width};
            require(model.states.emplace(one.name, one.type).second,
                    "duplicate signal: " + one.name);
            shape(one.name, one.dimensions);
            model.partOf.emplace(one.name, name);
            declared.emplace(one.name, declared.at(name));
            driver[one.name].resize(one.type.width);
            if (path != name) model.storage.emplace(one.name, path + one.name.substr(name.size()));
            if (auto it = model.initial.find(name); it != model.initial.end())
                model.initial.emplace(one.name,
                                      literalOf(part(it->second, one.offset, one.type.width)));
            if (auto it = firstValues.find(name);
                it != firstValues.end() && it->second.known(one.offset, one.type.width))
                model.initial.emplace(one.name,
                                      literalOf(it->second.read(model, one.type, one.offset)));
            if (auto it = model.started.find(name); it != model.started.end())
                model.started.emplace(one.name, it->second);
            value.assign(one.offset, one.type.width, model.add(one.type, one.name));
            registerParts[name].emplace_back(one.name, own);
            return true;
        });
    }

    // Generate loops can give a signal the same constant several times. One of them is enough.
    void dropRepeated(const std::vector<Continuous> &assigns, std::vector<Driver> &all) const {
        std::map<string, std::vector<std::optional<bool>>> fixed;
        for (std::size_t i = 0; i < assigns.size(); ++i) {
            const auto &a = assigns[i].assignment;
            auto &drives = all[i].drives;
            if (assigns[i].output || drives.size() != 1 ||
                a.left().as_if<ConcatenationExpression>())
                continue;
            const auto first = placeOf(a.left());
            const auto value = constant(a.right());
            if (!first || !value.isInteger() || value.integer().hasUnknown()) continue;
            auto &[name, bits] = *drives.begin();
            auto &known = fixed.try_emplace(name, bits.size()).first->second;
            for (unsigned j = 0; j < value.integer().getBitWidth(); ++j) {
                const bool bit = bool(value.integer()[static_cast<int>(j)]);
                auto &before = known.at(*first + j);
                if (before == bit) bits.at(*first + j) = false;
                if (!before) before = bit;
            }
            if (std::ranges::none_of(bits, [](bool bit) { return bit; })) drives.clear();
        }
    }

    // Bits that only passes of a loop would assign that never happen keep their value like those
    // on a path without an assignment, unless something else drives them.
    void giveRest(std::vector<Driver> &all) const {
        Drives driven;
        for (const auto &one : all)
            for (const auto &[name, bits] : one.drives) {
                auto &sum = driven.try_emplace(name, bits.size()).first->second;
                std::ranges::transform(sum, bits, sum.begin(), std::logical_or{});
            }
        for (auto &one : all)
            for (const auto &[name, bits] : one.written) {
                // The rest of such a signal are registers.
                if (clockedSignals.contains(name)) continue;
                auto &sum = driven.try_emplace(name, bits.size()).first->second;
                for (std::size_t i = 0; i < bits.size(); ++i)
                    if (bits[i] && !sum[i]) {
                        one.drives.try_emplace(name, bits.size()).first->second[i] = true;
                        sum[i] = true;
                    }
            }
    }

    // Find the signals with several drivers before reading any expression.
    void split(const std::vector<Driver> &all) {
        std::map<string, std::vector<const Driver *>> drivers;
        for (const auto &one : all)
            for (const auto &[name, bits] : one.drives)
                drivers[name].push_back(&one);
        for (const auto &[name, list] : drivers) {
            Place declaration(declared.at(name));
            auto isSet = [](bool bit) { return bit; };
            if (auto start = firstValues.find(name); start != firstValues.end())
                for (auto one : list)
                    runs(one->drives.at(name), [&](unsigned offset, unsigned width) {
                        for (auto i = offset; i < offset + width; ++i)
                            require(!start->second.known(i, 1), initialWords + name);
                    });
            if (list.size() == 1 && std::ranges::all_of(list.front()->drives.at(name), isSet))
                continue;
            const auto type = model.states.at(name);
            std::vector<bool> driven(type.width);
            frontend::Bits value(type.width);
            for (auto one : list) {
                Place process(one->location);
                runs(one->drives.at(name), [&](unsigned offset, unsigned width) {
                    for (auto i = offset; i < offset + width; ++i) {
                        require(!driven[i], "multiple combinational drivers for " + name);
                        driven[i] = true;
                    }
                    const auto part = addPart(name, offset, width, one->location);
                    for (auto all : {&delayed, &later})
                        if (all->contains(name)) all->insert(part.name);
                    value.assign(offset, width, model.add(part.type, part.name));
                });
            }
            driven.flip();
            if (clockedSignals.contains(name)) {
                runs(driven, [&](unsigned offset, unsigned width) {
                    addRegisters(name, {offset, offset + width}, value);
                });
                driven.assign(type.width, false);
                if (auto old = model.initial.extract(name)) replaced.insert(std::move(old));
                model.started.erase(name);
            }
            // Bits that nothing assigns keep the value from the declaration.
            if (const auto start = model.initial.find(name);
                start != model.initial.end() && std::ranges::any_of(driven, isSet)) {
                runs(driven, [&](unsigned offset, unsigned width) {
                    value.assign(offset, width, part(start->second, offset, width));
                });
                driven.assign(type.width, false);
                replaced.insert(model.initial.extract(start));
            }
            const bool isWhole = std::ranges::none_of(driven, isSet);
            if (isWhole) define(name, value.read(model, type, 0));
            parts.emplace(name, std::move(value));
            if (isWhole) continue;
            model.states.erase(name);
            floating.emplace(name, Floating{type, std::move(driven)});
            // The user can also name bits that nothing reads.
            if (std::ranges::any_of(wanted, [&](const string &one) { return isIn(one, name); }))
                eachOpen(name, [&](const Named &one) {
                    if (wanted.contains(one.name)) open(one, name);
                });
        }
    }

    // The signal of the source to which a signal of the model belongs, and its first bit there.
    std::pair<string, unsigned> placeIn(const string &name) const {
        const auto it = partPlaces.find(name);
        return it == partPlaces.end() ? std::pair{name, 0u} : it->second;
    }

    // The definitions can depend on each other through different bits only. Then each group of
    // bits gets a definition of its own, as if it had a driver of its own.
    void splitCycles() {
        Cycles cycles(model);
        if (cycles.signals().empty()) return;
        for (const auto &[name, groups] : cycles.signals())
            // What reads a latch looks at its name.
            if (latches.contains(name) || (parts.contains(name) && groups.size() > 1))
                throw CombinationalCycle(name);
        cycles.split([&](const string &name, const Cycles::Part &part) {
            const auto width = model.states.at(name).width;
            const auto [signal, first] = placeIn(name);
            const auto own =
                part.width == width ? name : partName(signal, first + part.offset, part.width);
            recomputed.insert(own);
            return own;
        });
        for (const auto &[name, groups] : cycles.signals()) {
            if (groups.size() == 1) continue;
            const auto type = model.states.at(name);
            const auto [signal, first] = placeIn(name);
            auto &value = parts.try_emplace(signal, type.width).first->second;
            const auto block = model.blocks.find(name);
            for (const auto &[offset, width] : groups) {
                const auto part = addPart(signal, first + offset, width, declared.at(name));
                value.assign(first + offset, width, model.add(part.type, part.name));
                if (block != model.blocks.end()) model.blocks.emplace(part.name, block->second);
                for (auto all : {&delayed, &later})
                    if (all->contains(name)) all->insert(part.name);
            }
            if (block != model.blocks.end()) model.blocks.erase(block);
            if (name == signal) define(signal, value.read(model, type, 0));
            else model.states.erase(name);
        }
    }

    // One bit in the source that depends on itself, or the whole signal if no bit is known.
    string placeOf(const CombinationalCycle &cycle) const {
        if (!cycle.offset) return cycle.signal;
        const auto [signal, first] = placeIn(cycle.signal);
        return shown(partName(signal, first + *cycle.offset, 1));
    }

    // Whether a name can stand for bits of a signal.
    static bool isIn(const string &name, const string &signal) {
        return name.size() > signal.size() && name.starts_with(signal) &&
               (name[signal.size()] == '[' || name[signal.size()] == '.');
    }

    // For a message that rejects a name for --free.
    string openIn(const string &name) const {
        std::vector<string> names;
        for (const auto &[signal, _] : floating)
            if (isIn(name, signal))
                eachOpen(signal, [&](const Named &one) {
                    if (names.size() < 4) names.push_back(one.name);
                });
        string result;
        for (std::size_t i = 0; i < names.size(); ++i)
            result += (i ? " or " : "; expected ") + (i == 3 ? "others" : names[i]);
        return result;
    }

    void defineBits(const string &name, const std::vector<bool> &bits,
                    const frontend::Bits &value) {
        if (!parts.contains(name)) return define(name, value.read(model, model.states.at(name), 0));
        runs(bits, [&](unsigned offset, unsigned width) {
            auto part = partName(name, offset, width);
            define(part, value.read(model, model.states.at(part), offset));
        });
    }

    static Wildcards wildcardsOf(CaseStatementCondition condition) {
        switch (condition) {
            case CaseStatementCondition::WildcardJustZ:
                return Wildcards::Z;
            case CaseStatementCondition::WildcardXOrZ:
            case CaseStatementCondition::Inside:
                return Wildcards::XZ;
            default:
                return Wildcards::None;
        }
    }

    // The test for one item of a case statement, or nothing if the item is not constant.
    using ItemTest = std::function<bool(const slang::SVInt &)>;
    std::optional<ItemTest> itemTest(const Expression &item, Wildcards wildcards) const {
        auto known = [](const slang::ConstantValue &value) {
            return value.isInteger() && !value.integer().hasUnknown();
        };
        if (auto range = item.as_if<ValueRangeExpression>()) {
            if (range->rangeKind != ValueRangeKind::Simple) return std::nullopt;
            std::optional<slang::SVInt> low, high;
            for (bool upper : {false, true}) {
                auto bound = upper ? &range->right() : &range->left();
                if (bound->unwrapImplicitConversions().kind == ExpressionKind::UnboundedLiteral)
                    continue;
                auto value = constant(*bound);
                if (!known(value)) return std::nullopt;
                (upper ? high : low) = value.integer();
            }
            return [low, high](const slang::SVInt &value) {
                return (!low || bool(*low <= value)) && (!high || bool(value <= *high));
            };
        }
        auto value = wildcards == Wildcards::None ? constant(item) : computed(item);
        if (known(value))
            return [word = value.integer()](const slang::SVInt &v) { return bool(word == v); };
        if (!value.isInteger() || wildcards == Wildcards::None) return std::nullopt;
        std::vector<std::pair<int, bool>> digits;
        for (int i = 0; i < static_cast<int>(value.integer().getBitWidth()); ++i) {
            const auto digit = value.integer()[i];
            if (!digit.isUnknown())
                digits.emplace_back(i, bool(digit));
            else if (wildcards == Wildcards::Z && digit.value != slang::logic_t::Z_VALUE)
                return std::nullopt;
        }
        return [digits = std::move(digits)](const slang::SVInt &v) {
            return std::ranges::all_of(
                digits, [&](auto digit) { return bool(v[digit.first]) == digit.second; });
        };
    }

    // The statement that a case selects if its selector is constant, or null if none.
    std::optional<const Statement *> knownChoice(const CaseStatement &s) const {
        const auto selector = knownValue(s.expr);
        if (!selector) return std::nullopt;
        for (const auto &item : s.items)
            for (auto value : item.expressions) {
                const auto test = itemTest(*value, wildcardsOf(s.condition));
                if (!test) return std::nullopt;
                if ((*test)(selector->integer())) return &*item.stmt;
            }
        return s.defaultCase;
    }

    // Whether constant items leave no value of the selector without a match.
    bool coversAll(const CaseStatement &s) const {
        // slang widens the selector to the widest item, often to the 32 bits of an integer.
        auto source = &s.expr;
        std::vector<const ConversionExpression *> widened;
        while (auto c = source->as_if<ConversionExpression>()) {
            if (!c->isImplicit() || c->type->getBitWidth() < c->operand().type->getBitWidth())
                break;
            widened.push_back(c);
            source = &c->operand();
        }
        const auto type = typeOf(*source->type);
        if (type.width > 10) return false;
        std::size_t count = 0;
        for (const auto &item : s.items)
            count += item.expressions.size();
        if (s.condition == CaseStatementCondition::Normal && count < std::size_t{1} << type.width)
            return false;
        std::vector<slang::SVInt> open;
        for (unsigned i = 0; i < 1u << type.width; ++i) {
            slang::SVInt value(type.width, i, type.isSigned);
            for (auto c : widened | std::views::reverse) {
                value = value.extend(typeOf(*c->type).width, extendsSign(*c));
                value.setSigned(c->type->isSigned());
            }
            open.push_back(std::move(value));
        }
        for (const auto &item : s.items)
            for (auto value : item.expressions)
                if (const auto test = itemTest(*value, wildcardsOf(s.condition)))
                    std::erase_if(open, *test);
        return open.empty();
    }

    // Item tests are evaluated in the incoming environment. The first match
    // wins even when expressions overlap or multiple items share one body.
    using Arm = std::pair<ExprId, const Statement *>;
    std::vector<Arm> cases(const CaseStatement &s) {
        const auto wildcards = wildcardsOf(s.condition);
        std::vector<Arm> arms;
        auto selector = expression(s.expr);
        for (const auto &item : s.items) {
            std::optional<ExprId> any;
            for (auto value : item.expressions) {
                auto match = s.condition == CaseStatementCondition::Inside
                                 ? member(selector, *value, false)
                                 : matches(selector, *value, wildcards, false);
                any = any ? model.add({1, false}, Binary{Binary::Or, *any, match}) : match;
            }
            require(any.has_value(), "empty case item");
            arms.emplace_back(*any, &*item.stmt);
        }
        return arms;
    }

    ExprId both(ExprId a, ExprId b) { return model.add({1, false}, Binary{Binary::And, a, b}); }

    // Two paths meet. A variable that only one of them has is out of scope here.
    Path either(ExprId condition, Path yes, Path no) {
        if (yes.ended || no.ended) {
            auto &rest = yes.ended ? no : yes;
            rest.left = true;
            return std::move(rest);
        }
        std::erase_if(no.locals, [&](const auto &one) { return !yes.locals.contains(one.first); });
        for (auto &[name, bits] : no.locals)
            bits.merge(model, typeOfValue(name), condition, yes.locals.at(name), frame.holds,
                       {yes.idle, no.idle});
        no.idle = no.idle && yes.idle;
        for (const auto &[name, delay] : yes.delays) {
            auto &longest = no.delays[name];
            longest = std::max(longest, delay);
        }
        no.left = no.left || yes.left;
        // A third path may still turn out to have left, so the condition must be right.
        no.guard = model.add({1, false}, Binary{Binary::Or, yes.guard, no.guard});
        return no;
    }

    // Read one alternative of a statement that began at "start".
    template <typename Body> Path alternative(const Path &start, ExprId guard, Body body) {
        frame.path = start;
        frame.path.guard = guard;
        frame.path.left = false;
        body();
        return std::exchange(frame.path, {});
    }

    // Go on after a statement. Unless a path left it, the condition is that of its start.
    void resume(const Path &start, Path end) {
        frame.path = std::move(end);
        if (!frame.path.left) frame.path.guard = start.guard;
        frame.path.left = frame.path.left || start.left;
    }

    void leave(Exit exit) {
        frame.exits[exit].push_back(frame.path);
        frame.path.ended = true;
    }

    // The paths on which the condition of a loop is false leave it. Return whether some stay.
    bool leaveUnless(const Expression &condition) {
        const auto more = expression(condition);
        if (frontend::rangeOf(model, more).high == 0) return false;
        const auto guard = frame.path.guard;
        frame.exits[Exit::Break].push_back(frame.path);
        frame.exits[Exit::Break].back().guard = both(guard, negated(more));
        frame.path.guard = both(guard, more);
        frame.path.left = true;
        return true;
    }

    // Go on with the paths that left by this exit as well.
    void join(Exit exit) {
        for (auto &other : std::exchange(frame.exits[exit], {})) {
            const auto condition = other.guard;
            frame.path = either(condition, std::move(other), std::move(frame.path));
        }
    }

    // Call the function while slang can evaluate loop variables.
    template <typename Body> void withLocals(Body body) {
        std::optional<EvalContext> outermost;
        auto enclosing = bindings;
        if (!bindings) {
            bindings = &outermost.emplace(ASTContext(*top, LookupLocation::max));
            bindings->pushEmptyFrame();
        }
        body();
        bindings = enclosing;
    }
    void countIteration() {
        require(++iterations <= maxIterations, "loops need more than 65536 iterations");
    }

    template <typename Body> void unroll(const Statement &loop, Body body) {
        if (auto repeat = loop.as_if<RepeatLoopStatement>()) {
            Place place(repeat->count.sourceRange);
            const auto count = constant(repeat->count);
            require(count.isInteger() && !count.integer().hasUnknown(),
                    "expected a constant number of repetitions");
            if (count.integer().isSigned() && count.integer().isNegative()) return;
            const auto times = count.integer().as<unsigned>().value_or(~0u);
            for (unsigned i = 0; i < times; ++i) {
                countIteration();
                body(repeat->body);
            }
        } else if (auto each = loop.as_if<ForeachLoopStatement>()) {
            withLocals([&] { unroll(*each, 0, body); });
        } else {
            unroll(loop.as<ForLoopStatement>(), body);
        }
    }

    // Go through the dimensions of an array, each from its left bound to its right one.
    template <typename Body>
    void unroll(const ForeachLoopStatement &loop, std::size_t dimension, Body body) {
        if (dimension == loop.loopDims.size()) {
            countIteration();
            body(loop.body);
            return;
        }
        const auto &[range, variable] = loop.loopDims[dimension];
        require(range.has_value(), "expected an array of constant size");
        if (!variable) return unroll(loop, dimension + 1, body);
        const int step = range->left <= range->right ? 1 : -1;
        for (int i = range->left;; i += step) {
            bindings->createLocal(variable, slang::SVInt(32, static_cast<std::uint64_t>(i), true));
            unroll(loop, dimension + 1, body);
            bindings->deleteLocal(variable);
            if (i == range->right) break;
        }
    }

    // Run the body once for each value of the loop variables. slang evaluates the
    // bounds and steps, which may depend only on constants and enclosing loops.
    template <typename Body> void unroll(const ForLoopStatement &loop, Body body) {
        std::vector<std::pair<const ValueSymbol *, slang::ConstantValue>> variables;
        auto start = [&](const ValueSymbol &symbol, const Expression &expr) {
            Place place(expr.sourceRange);
            typeOf(symbol.getType());
            auto value = constant(expr);
            require(value.isInteger() && !value.integer().hasUnknown(),
                    "expected a constant loop start");
            require(!bindings || !bindings->findLocal(&symbol), "nested loops share a variable");
            variables.emplace_back(&symbol, std::move(value));
        };
        for (auto symbol : loop.loopVars) {
            require(symbol->getInitializer(), "expected a constant loop start");
            start(*symbol, *symbol->getInitializer());
        }
        for (auto init : loop.initializers) {
            auto a = init->as_if<AssignmentExpression>();
            require(a && !a->isNonBlocking() && !a->timingControl && !a->isCompound(),
                    "expected a constant loop start");
            auto name = nameOf(a->left(), true);
            if (variableTypes.contains(name)) {
                // The value that the loop leaves behind is not kept.
                frame.path.locals.insert_or_assign(name,
                                                   frontend::Bits(variableTypes.at(name).width));
            } else {
                require(model.states.contains(name) && !hasFirstValue(name),
                        "expected an uninitialized loop variable: " + name);
                loopVariables.insert(name);
            }
            start(a->left().as<NamedValueExpression>().symbol, a->right());
        }
        require(!variables.empty() && loop.stopExpr && !loop.steps.empty(),
                "expected a loop with a start, a condition and a step");

        withLocals([&] {
            for (auto &[symbol, value] : variables)
                bindings->createLocal(symbol, std::move(value));
            while (true) {
                auto more = loop.stopExpr->eval(*bindings);
                if (more.isInteger()) {
                    require(!more.integer().hasUnknown(), "expected a constant loop condition");
                    if (!more.isTrue()) break;
                } else {
                    // As in "i < 32 && !found". The loop ends once no value allows more.
                    if (!leaveUnless(*loop.stopExpr)) break;
                }
                countIteration();
                body(loop.body);
                for (auto step : loop.steps)
                    require(step->eval(*bindings).isInteger(), "expected a constant loop step");
            }
            for (auto &[symbol, value] : variables)
                bindings->deleteLocal(symbol);
        });
    }

    // Whether a loop goes on, as far as constants tell. In "i < 4 && !found" the first part does.
    std::optional<bool> goesOn(const Expression &condition) {
        if (const auto value = condition.eval(*bindings); value.isInteger())
            return value.isTrue();
        const auto both = condition.as_if<BinaryExpression>();
        if (!both || both->op != BinaryOperator::LogicalAnd) return std::nullopt;
        const auto left = goesOn(both->left()), right = goesOn(both->right());
        return left && right ? *left && *right : left ? left : right;
    }

    // Call the function for each pass of a loop, as in unroll, but without reading anything. If
    // constants do not tell the passes, the result is false.
    template <typename Body> bool eachPass(const ForLoopStatement &loop, Body body) {
        std::vector<std::pair<const ValueSymbol *, slang::ConstantValue>> variables;
        for (auto symbol : loop.loopVars)
            if (auto start = symbol->getInitializer())
                variables.emplace_back(symbol, constant(*start));
        for (auto init : loop.initializers)
            if (auto a = init->as_if<AssignmentExpression>(); a && !a->isCompound())
                if (auto n = a->left().as_if<NamedValueExpression>())
                    variables.emplace_back(&n->symbol, constant(a->right()));
        if (variables.size() != loop.loopVars.size() + loop.initializers.size() ||
            variables.empty() || !loop.stopExpr ||
            std::ranges::any_of(variables, [&](const auto &one) {
                return !one.second.isInteger() || (bindings && bindings->findLocal(one.first));
            }))
            return false;
        bool known = true;
        withLocals([&] {
            for (auto &[symbol, value] : variables)
                bindings->createLocal(symbol, std::move(value));
            while (true) {
                const auto more = goesOn(*loop.stopExpr);
                known = more && (!*more || ++iterations <= maxIterations);
                if (!known || !*more) break;
                body();
                for (auto step : loop.steps)
                    known = known && step->eval(*bindings).isInteger();
                if (!known) break;
            }
            for (auto &[symbol, value] : variables)
                bindings->deleteLocal(symbol);
        });
        return known;
    }

    // Record every output of a block first. A read of such an output must then see a
    // preceding blocking assignment on every path to the read. With "passes" only what some pass
    // of a loop assigns counts, and not what constants exclude.
    void outputs(const Statement &s, bool passes) {
        if (auto block = s.as_if<BlockStatement>()) {
            outputs(block->body, passes);
        } else if (auto list = s.as_if<StatementList>()) {
            for (auto child : list->list)
                outputs(*child, passes);
        } else if (auto branch = s.as_if<ConditionalStatement>()) {
            if (const auto only = passes ? decidedBranch(*branch) : std::nullopt) {
                if (*only) outputs(**only, passes);
                return;
            }
            outputs(branch->ifTrue, passes);
            if (branch->ifFalse) outputs(*branch->ifFalse, passes);
        } else if (auto cs = s.as_if<CaseStatement>()) {
            if (const auto only = passes ? decidedItem(*cs) : std::nullopt) {
                if (*only) outputs(**only, passes);
                return;
            }
            for (const auto &item : cs->items)
                outputs(*item.stmt, passes);
            if (cs->defaultCase) outputs(*cs->defaultCase, passes);
        } else if (auto loop = s.as_if<ForLoopStatement>()) {
            if (!passes || !eachPass(*loop, [&] { outputs(loop->body, passes); }))
                outputs(loop->body, passes);
        } else if (auto each = s.as_if<ForeachLoopStatement>()) {
            if (passes)
                unroll(*each, [&](const Statement &body) { outputs(body, passes); });
            else
                outputs(each->body, passes);
        } else if (auto times = s.as_if<RepeatLoopStatement>()) {
            outputs(times->body, passes);
        } else if (auto st = s.as_if<ExpressionStatement>()) {
            if (auto a = st->expr.as_if<AssignmentExpression>()) claim(a->left());
            if (auto step = increment(st->expr)) claim(step->operand());
            if (auto call = st->expr.as_if<CallExpression>(); call && !call->isSystemCall()) {
                const auto &f = bodyOf(*call);
                for (auto argument : call->arguments())
                    if (auto a = argument->as_if<AssignmentExpression>()) claim(a->left());
                require(calls.insert(&f).second, "recursive task: " + string(f.name));
                const auto function = std::exchange(frame.function, &f);
                const bool task = std::exchange(frame.task, true);
                outputs(f.getBody(), passes);
                frame.function = function;
                frame.task = task;
                calls.erase(&f);
            }
        }
    }

    // Whether an event control waits for signals without an edge, as in always @(a or b).
    static bool isCombinational(const TimingControl &tc) {
        auto free = [](const TimingControl &one) {
            auto event = one.as_if<SignalEventControl>();
            return event && event->edge == EdgeKind::None && !event->iffCondition;
        };
        auto list = tc.as_if<EventListControl>();
        return tc.kind == TimingControlKind::ImplicitEvent || free(tc) ||
               (list && std::ranges::all_of(list->events, [&](auto one) { return free(*one); }));
    }

    static bool has(const Drives &all, const string &name, unsigned bit) {
        auto it = all.find(name);
        return it != all.end() && bit < it->second.size() && it->second[bit];
    }

    // Whether an expression selects from a signal, and not from a variable of the block.
    bool isSignal(const Expression &e) const {
        auto value = rootOf(e).as_if<ValueExpressionBase>();
        if (!value) return false;
        const auto &symbol = frontend::Hierarchy::signal(value->symbol);
        return (symbol.kind == SymbolKind::Net || symbol.kind == SymbolKind::Variable) &&
               !isLocal(symbol) && !loopVariables.contains(nameOf(rootOf(e)));
    }

    // Call the function with everything that a block reads, as a signal with its selections.
    static void eachRead(const auto &block, auto use) {
        // The indices of a selection are read, also those of an assigned one.
        auto inside = [&](auto &visitor, const Expression &e, bool assigned) {
            if (!assigned) use(e);
            for (auto at = &e;;) {
                if (auto element = at->as_if<ElementSelectExpression>()) {
                    element->selector().visit(visitor);
                    at = &element->value();
                } else if (auto part = at->as_if<RangeSelectExpression>()) {
                    part->left().visit(visitor);
                    part->right().visit(visitor);
                    at = &part->value();
                } else if (auto access = at->as_if<MemberAccessExpression>()) {
                    at = &access->value();
                } else {
                    if (!at->as_if<ValueExpressionBase>()) at->visit(visitor);
                    return;
                }
            }
        };
        auto visitor = makeVisitor(
            [&](auto &self, const ElementSelectExpression &e) { inside(self, e, false); },
            [&](auto &self, const RangeSelectExpression &e) { inside(self, e, false); },
            [&](auto &self, const MemberAccessExpression &e) { inside(self, e, false); },
            [&](auto &, const NamedValueExpression &e) { use(e); },
            [&](auto &, const HierarchicalValueExpression &e) { use(e); },
            // The arguments of a message start nothing.
            [&](auto &self, const ImmediateAssertionStatement &a) { a.cond.visit(self); },
            [&](auto &self, const AssignmentExpression &a) {
                for (const auto &target : targets(a.left()))
                    inside(self, target.expr, true);
                a.right().visit(self);
            });
        block.visit(visitor);
    }

    // The signals that start a block again when they change, also those that a function reads.
    std::set<string> triggers(const auto &block, const Drives &own) {
        std::set<string> result;
        std::vector<const Statement *> bodies;
        std::set<const SubroutineSymbol *> known;
        auto calls = makeVisitor([&](auto &self, const CallExpression &c) {
            if (auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine))
                if (known.insert(*called).second) bodies.push_back(&(*called)->getBody());
            self.visitDefault(c);
        });
        auto look = [&](const auto &body) {
            body.visit(calls);
            eachRead(body, [&](const Expression &e) {
                const auto &root = rootOf(e);
                const auto array = memoryOf(root);
                if ((array && isMemory(*array)) || isMemory(root)) {
                    result.emplace();
                } else if (isSignal(e)) {
                    const auto name = nameOf(root);
                    const auto it = own.find(name);
                    // What the block has assigned itself does not start it.
                    if (it == own.end())
                        result.insert(name);
                    else if (std::ranges::contains(it->second, false))
                        result.emplace();
                }
            });
        };
        look(block);
        while (!bodies.empty()) {
            const auto body = bodies.back();
            bodies.pop_back();
            look(*body);
        }
        return result;
    }

    // Call the function for each signal of an event list.
    static void eachEvent(const TimingControl &tc, auto use) {
        if (auto list = tc.as_if<EventListControl>())
            for (auto one : list->events)
                use(one->as<SignalEventControl>().expr);
        else
            use(tc.as<SignalEventControl>().expr);
    }

    // Simulation runs a block with an event list only when a signal of the list changes. The
    // list must therefore have every bit that the block reads, except for its own results.
    void coversReads(const TimingControl &tc, const Statement &block, const Drives &own) {
        if (tc.kind == TimingControlKind::ImplicitEvent) return;
        Drives listed;
        auto mark = [&](const Expression &e, auto use) {
            // As far as the indices are constant, a selection reads only the selected bits.
            auto part = &e;
            for (auto at = &e;;) {
                const auto one = step(*at);
                if (!one) break;
                at = &one->value;
                if (one->selector) part = at;
            }
            const auto &root = rootOf(e);
            require(!memoryOf(root) && !isMemory(root),
                    "expected always_comb or always @* for a block that reads a memory");
            const auto name = nameOf(root);
            const auto first = placeOf(*part).value();
            use(name, first, typeOf(*part->type).width);
        };
        eachEvent(tc, [&](const Expression &expr) {
            Place place(expr.sourceRange);
            // An index in the list would hide changes of the other elements.
            require(rootOf(expr).as_if<ValueExpressionBase>() && placeOf(expr),
                    "expected signals in an event list");
            mark(expr, [&](const string &name, unsigned first, unsigned width) {
                auto &bits = listed[name];
                bits.resize(std::max<std::size_t>(bits.size(), first + width));
                std::fill_n(bits.begin() + first, width, true);
            });
        });
        eachRead(block, [&](const Expression &e) {
            Place place(e.sourceRange);
            if (auto array = memoryOf(rootOf(e)))
                require(!isMemory(*array), "expected always_comb or always @* for a block that "
                                           "reads a memory");
            if (!isSignal(e)) return;
            mark(e, [&](const string &name, unsigned first, unsigned width) {
                // A signal that never changes does not start a block.
                if (model.stable.contains(name)) return;
                for (auto bit = first; bit < first + width; ++bit)
                    require(has(listed, name, bit) || has(own, name, bit),
                            "the event list of the block lacks " + name);
            });
        });
    }

    // Unlike always_comb, a block with events does not run by itself at the start. Inputs, clocks,
    // wires and combinational results change at time 0, but a register with a first value does not.
    // The results would be unknown until it changes, although the value is known here.
    void starts(const TimingControl &tc, const Statement &block, const Drives &own) {
        bool changes = false, any = false, known = false;
        auto check = [&](const Expression &e) {
            auto value = memoryOf(rootOf(e));
            if (!value && !isSignal(e)) return;
            if (!value) value = rootOf(e).as_if<ValueExpressionBase>();
            const auto &symbol = frontend::Hierarchy::signal(value->symbol);
            const auto name = nameOf(*value);
            if (auto it = own.find(name); it != own.end()) {
                // Another process can drive the other bits.
                const auto first = placeOf(e);
                const auto width = typeOf(*e.type).width;
                for (unsigned bit = 0; bit < it->second.size(); ++bit)
                    if (!first || (bit >= *first && bit < *first + width))
                        changes = changes || !it->second[bit];
                return;
            }
            any = true;
            // A signal of --stable can already have its value from the declaration.
            const bool starts = hasFirstValue(hierarchy.name(symbol));
            changes = changes || hierarchy.inputs.contains(&symbol) ||
                      hierarchy.isClock(symbol) || hierarchy.childOutputs.contains(&symbol) ||
                      model.definitions.contains(name) || parts.contains(name) ||
                      (model.stable.contains(name) && !starts);
            known = known || starts ||
                    (isLarge(name) ? model.large.at(name).initial.has_value()
                                   : memories.contains(name) &&
                                         std::ranges::any_of(wordsOf(name), [&](const auto &word) {
                                             return hasFirstValue(word);
                                         }));
        };
        if (tc.kind == TimingControlKind::ImplicitEvent)
            eachRead(block, check);
        else
            eachEvent(tc, check);
        Place place(block.sourceRange);
        require(changes || (any && !known),
                "expected always_comb for a block that nothing starts at time 0");
    }

    // Read one statement of a block or of a function.
    void execute(const Statement &s) {
        if (frame.path.ended) return;
        if (frame.initial && s.kind != StatementKind::VariableDeclaration && idle(s)) {
            forgetOptions(s);
            return;
        }
        Place place(s.sourceRange);
        if (auto block = s.as_if<BlockStatement>()) {
            require(block->blockKind == StatementBlockKind::Sequential, "parallel block");
            if (auto a = block->body.as_if<ImmediateAssertionStatement>();
                a && (frame.process || frame.holds) && !frame.function && labels(*block))
                immediate(*a, block);
            else
                execute(block->body);
        } else if (auto list = s.as_if<StatementList>()) {
            if (auto loop = declaredLoop(*list)) return execute(*loop);
            for (auto child : list->list)
                execute(*child);
        } else if (auto declaration = s.as_if<VariableDeclStatement>()) {
            const auto &symbol = declaration->symbol;
            Place name(symbol.location);
            auto init = symbol.getInitializer();
            require(!init || symbol.lifetime == VariableLifetime::Automatic,
                    "expected an automatic variable with an initializer");
            declare(symbol, init ? std::optional(expression(*init)) : std::nullopt);
        } else if (auto branch = s.as_if<ConditionalStatement>()) {
            conditional(*branch);
        } else if (auto cs = s.as_if<CaseStatement>()) {
            choose(*cs);
        } else if (s.kind == StatementKind::ForLoop || s.kind == StatementKind::ForeachLoop ||
                   s.kind == StatementKind::RepeatLoop) {
            repeat(s);
        } else if (s.kind == StatementKind::Break) {
            leave(Exit::Break);
        } else if (s.kind == StatementKind::Continue) {
            leave(Exit::Continue);
        } else if (auto end = s.as_if<ReturnStatement>(); end && frame.task) {
            leave(Exit::Return);
        } else if (end) {
            require(frame.function && end->expr, "expected a return with a value");
            const auto value = expression(*end->expr);
            const auto &name = variables.at(frame.function->returnValVar);
            frame.path.locals.at(name).assign(0, typeOfValue(name).width, value);
            leave(Exit::Return);
        } else if (auto st = s.as_if<ExpressionStatement>()) {
            assignment(st->expr);
        } else if (auto check = s.as_if<ImmediateAssertionStatement>(); check && frame.initial) {
            startCheck(*check);
        } else if (check && (frame.process || frame.holds) && !frame.function) {
            immediate(*check, nullptr);
        } else
            require(s.kind == StatementKind::Empty,
                    check && !frame.function
                        ? "assertions in a latch that a clock opens are not supported"
                    : frame.task     ? "unsupported statement in a task"
                    : frame.function ? "unsupported statement in a function"
                    : frame.initial ? "unsupported statement in an initial block"
                    : frame.process ? "unsupported sequential statement"
                                    : "unsupported combinational statement");
    }

    // Whether to skip a statement that a constant condition excludes. The report has a check
    // there unless the variable of a loop decides, because then it has the other passes.
    bool skips(const Expression &condition, const Statement *other) {
        if (!other) return true;
        if (!ASTContext(*top, LookupLocation::max).tryEval(condition).isInteger()) return true;
        bool checks = false;
        auto visitor =
            makeVisitor([&](auto &, const ImmediateAssertionStatement &) { checks = true; },
                        [&](auto &, const ConcurrentAssertionStatement &) { checks = true; });
        other->visit(visitor);
        if (!checks && frame.process) findAssigned(*other, neverAssigned);
        return !checks;
    }

    // The only alternative that constants leave, or null if that is empty.
    std::optional<const Statement *> decidedBranch(const ConditionalStatement &branch) {
        if (branch.conditions.size() != 1 || branch.conditions[0].pattern) return std::nullopt;
        const auto &test = *branch.conditions[0].expr;
        const auto known = knownValue(test);
        if (!known || !skips(test, known->isTrue() ? branch.ifFalse : &branch.ifTrue))
            return std::nullopt;
        return known->isTrue() ? &branch.ifTrue : branch.ifFalse;
    }
    std::optional<const Statement *> decidedItem(const CaseStatement &s) {
        const auto known = knownChoice(s);
        if (!known) return std::nullopt;
        bool alone = skips(s.expr, *known == s.defaultCase ? nullptr : s.defaultCase);
        for (const auto &item : s.items)
            alone = alone && (&*item.stmt == *known || skips(s.expr, &*item.stmt));
        return alone ? known : std::nullopt;
    }

    void conditional(const ConditionalStatement &branch) {
        require(branch.conditions.size() == 1 && !branch.conditions[0].pattern,
                "unsupported conditional");
        const auto &test = *branch.conditions[0].expr;
        auto other = [&] {
            if (branch.ifFalse) execute(*branch.ifFalse);
        };
        if (const auto only = decidedBranch(branch)) {
            noteDecided(test);
            if (*only) execute(**only);
            return;
        }
        // Checks under this branch may use $past. Registers may not depend on it.
        const auto count = sampledCalls;
        const auto condition = expression(test, frame.process && !frame.function);
        const bool outer = std::exchange(sampledBranch, sampledBranch || sampledCalls != count);
        const auto start = frame.path;
        auto yes = alternative(start, both(start.guard, condition),
                               [&] { execute(branch.ifTrue); });
        auto no = alternative(start, both(start.guard, negated(condition)), other);
        resume(start, either(condition, std::move(yes), std::move(no)));
        sampledBranch = outer;
    }

    void choose(const CaseStatement &s) {
        if (const auto only = decidedItem(s)) {
            if (*only) execute(**only);
            return;
        }
        const auto start = frame.path;
        const auto arms = cases(s);
        std::vector<Path> ends;
        auto remaining = start.guard;
        for (auto [match, body] : arms) {
            ends.push_back(alternative(start, both(remaining, match), [&] { execute(*body); }));
            remaining = both(remaining, negated(match));
        }
        ends.push_back(alternative(start, remaining, [&] {
            frame.path.idle = frame.path.idle || coversAll(s);
            if (s.defaultCase) execute(*s.defaultCase);
        }));
        auto end = std::move(ends.back());
        for (auto i = ends.size() - 1; i-- > 0;)
            end = either(arms[i].first, std::move(ends[i]), std::move(end));
        resume(start, std::move(end));
    }

    void repeat(const Statement &loop) {
        const auto guard = frame.path.guard;
        const bool left = frame.path.left;
        const auto returned = frame.exits[Exit::Return].size();
        auto breaks = std::exchange(frame.exits[Exit::Break], {});
        auto continues = std::exchange(frame.exits[Exit::Continue], {});
        unroll(loop, [&](const Statement &body) {
            execute(body);
            join(Exit::Continue);
        });
        join(Exit::Break);
        frame.exits[Exit::Break] = std::move(breaks);
        frame.exits[Exit::Continue] = std::move(continues);
        if (frame.exits[Exit::Return].size() != returned) return;
        // Every path is back.
        frame.path.guard = guard;
        frame.path.left = left;
    }

    // A clocked process assigns registers without blocking and its own variables with.
    bool writesVariables(const Expression &left) const {
        return std::ranges::all_of(targets(left), [&](const Target &target) {
            auto n = rootOf(target.expr).as_if<NamedValueExpression>();
            return n && variables.contains(&n->symbol);
        });
    }

    // Whether the action of a property only prints. It may also end the simulation if the report
    // can tell when it runs, see endOf.
    static bool reports(const Statement &s, bool ends = false) {
        if (auto block = s.as_if<BlockStatement>())
            return block->blockKind == StatementBlockKind::Sequential &&
                   reports(block->body, ends);
        if (auto list = s.as_if<StatementList>())
            return std::ranges::all_of(list->list,
                                       [&](auto child) { return reports(*child, ends); });
        auto st = s.as_if<ExpressionStatement>();
        if (!st) return s.kind == StatementKind::Empty;
        if (isCallOf(st->expr, "$finish") || isCallOf(st->expr, "$fatal")) return ends;
        return prints(st->expr) || prints(st->expr, messages);
    }

    // The first call in the action of a property that ends the simulation.
    static const CallExpression *endOf(const Statement *action) {
        const CallExpression *result = nullptr;
        auto visitor = makeVisitor([&](auto &, const CallExpression &c) {
            if (!result && (isCallOf(c, "$finish") || isCallOf(c, "$fatal"))) result = &c;
        });
        if (action) action->visit(visitor);
        return result;
    }

    // Note a call that ends the simulation, which goes on in the model. Without a property the
    // condition of the present path tells when it runs.
    void addEnding(const CallExpression &call, std::optional<Property> reached,
                   const string &property = {}) {
        model.endings.push_back({string(call.getSubroutineName()),
                                 position(call.sourceRange.start()), std::move(reached),
                                 property, {}});
        ranBefore.push_back(ran.size());
    }

    void finish(const CallExpression &call) {
        if (isUnreached()) return;
        require(!frame.function || frame.task, "unsupported call of $finish in a function");
        require(frame.process, "unsupported call of $finish outside a clocked process");
        require(!resetBranch, "unsupported call of $finish in an asynchronous reset branch");
        const auto guard = frame.path.guard;
        if (sampledBranch) checkSampled(guard, call.sourceRange.start());
        // As in a check, $past needs a sample before.
        Property reached{Property::Cover, {}, {}, {{sampledBranch ? 1 : 0, guard}}};
        reached.clock = blockClock;
        reached.readsBefore = sampledBranch && model.readsBefore(guard);
        addEnding(call, std::move(reached));
    }

    // Whether no value of 0 and 1 leads to the statement that is being read.
    bool isUnreached() { return frame.path.idle || decided(frame.path.guard) == false; }

    // A check in a process that depends on a sampled function.
    void checkSampled(ExprId guard, slang::SourceLocation start) {
        // The process does not tell whether its clock had an edge before.
        require(!model.hasSeveralClocks() && !blockGated,
                clockKind() + "only a concurrent property can use sampled functions");
        require(!resetBlock, "sampled functions in a block with an asynchronous reset");
        sampledGuards.emplace_back(guard, start, current);
    }
    static inline const std::set<std::string_view> messages{"$error", "$warning", "$info",
                                                            "$fatal"};

    // Whether an expression only calls this task of the system.
    static bool isCallOf(const Expression &e, std::string_view task) {
        auto call = e.as_if<CallExpression>();
        return call && call->isSystemCall() && call->getSubroutineName() == task &&
               changesNothing(e);
    }

    // Whether a statement only prints. Its arguments must not change anything.
    // After $stop the simulation can go on.
    static bool prints(const Expression &e,
                       const std::set<std::string_view> &tasks = {
                           "$display", "$write", "$strobe", "$monitor", "$stop"}) {
        auto call = e.as_if<CallExpression>();
        if (!call) return false;
        if (call->isSystemCall())
            return tasks.contains(call->getSubroutineName()) && changesNothing(e);
        // A C function changes nothing in the design either, except through its outputs.
        return isImported(*std::get<const SubroutineSymbol *>(call->subroutine)) &&
               std::ranges::all_of(call->arguments(), [](auto a) { return changesNothing(*a); });
    }

    // Whether the body is a C function, which the checker cannot read. One with "context" could
    // change signals of the design. Of a pure one the results for equal arguments are equal.
    static bool isImported(const SubroutineSymbol &f) {
        if (!f.flags.has(MethodFlags::DPIImport)) return false;
        const auto name = string(f.name);
        require(f.subroutineKind == SubroutineKind::Function, "unsupported task: " + name);
        require(!f.flags.has(MethodFlags::DPIContext),
                "unsupported C function with context: " + name);
        require(!f.flags.has(MethodFlags::Pure), "unsupported pure C function: " + name);
        return true;
    }

    // The result of a call of a C function, which can be anything each time.
    ExprId resultOf(const CallExpression &e, const Type &returned, std::string_view argument = {}) {
        const auto &f = *std::get<const SubroutineSymbol *>(e.subroutine);
        const auto name = string(nameInC(f));
        const bool clocked = frame.process || frame.clocked;
        require(!frame.sampling,
                "a sampled function cannot read the result of a C function: " + name);
        // Several attempts would call it at the same sample.
        require(clocked || current.empty(), "unsupported C function in a property: " + name);
        noteImported(f);
        const auto type = typeOf(returned);
        callsOfC.emplace_back(model.outsideReads.size(), e.sourceRange);
        const auto any = model.add(type, Unknown{model.outsideReads.size()});
        model.outsideReads.push_back({.memory = {},
                                      .literal = {},
                                      .processes = {},
                                      .value = any,
                                      .condition = model.add({1, false}, true),
                                      .firstSample = 0,
                                      .call = position(e.sourceRange.start()),
                                      .function = name,
                                      .argument = string(argument),
                                      .canBeX = returned.isFourState(),
                                      .combinational = !clocked});
        return any;
    }

    // A type of an argument in the way that C sees it. A packed structure is a vector there, and
    // an enumeration is its base type.
    static string typeInC(const Type &type) {
        const auto &real = type.getCanonicalType();
        if (auto choice = real.as_if<EnumType>()) return typeInC(choice->baseType);
        if (real.isIntegral() && !real.isPredefinedInteger() && !real.isScalar())
            return string(real.isFourState() ? "logic[" : "bit[") +
                   std::to_string(real.getBitWidth() - 1) + ":0]";
        return real.toString();
    }

    static std::string_view nameInC(const SubroutineSymbol &f) {
        const auto &syntax = f.getSyntax()->as<slang::syntax::DPIImportSyntax>();
        return syntax.c_identifier ? syntax.c_identifier.valueText() : f.name;
    }

    // The declaration without names of types.
    static string declarationInC(const SubroutineSymbol &f) {
        auto text = typeInC(f.getReturnType()) + " " + string(nameInC(f)) + "(";
        for (std::string_view next; auto formal : f.getArguments())
            text += string(std::exchange(next, ", ")) +
                    (formal->direction == ArgumentDirection::In    ? "input "
                     : formal->direction == ArgumentDirection::Out ? "output "
                                                                   : "inout ") +
                    typeInC(formal->getType()) + " " + string(formal->name);
        return text + ")";
    }

    void noteImported(const SubroutineSymbol &f) {
        model.imported.emplace(string(nameInC(f)), declarationInC(f));
    }

    // Simulation also calls functions in what the checker leaves out, such as the action of an
    // assertion, so whoever runs the design has to have them.
    void noteCalls(const InstanceBodySymbol &design) {
        design.visit(makeVisitor(
            [&](auto &self, const CallExpression &c) {
                auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine);
                if (called && (*called)->flags.has(MethodFlags::DPIImport) &&
                    (*called)->subroutineKind == SubroutineKind::Function)
                    noteImported(**called);
                self.visitDefault(c);
            },
            [&](auto &self, const GenerateBlockSymbol &block) {
                if (!block.isUninstantiated) self.visitDefault(block);
            }));
    }

    // Its arguments do not matter as long as they change nothing.
    void passArgument(const Expression &argument) {
        if (!changesNothing(argument)) expression(argument);
    }

    static bool callsC(const auto &e) {
        bool result = false;
        e.visit(makeVisitor([&](auto &self, const CallExpression &c) {
            auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine);
            result = result || (called && isImported(**called));
            self.visitDefault(c);
        }));
        return result;
    }

    // Whether something gives the register a value at the start.
    bool hasFirstValue(const string &name) const {
        return model.initial.contains(name) || model.started.contains(name);
    }

    static bool hasCalls(const Expression &e) {
        bool result = false;
        auto visitor = makeVisitor([&](auto &, const CallExpression &) { result = true; });
        e.visit(visitor);
        return result;
    }

    static bool changesNothing(const Expression &e) {
        bool changes = false;
        auto visitor = makeVisitor(
            [&](auto &, const AssignmentExpression &) { changes = true; },
            [&](auto &self, const UnaryExpression &u) {
                changes = changes || increment(u);
                self.visitDefault(u);
            },
            [&](auto &self, const CallExpression &c) {
                changes = changes || !c.isSystemCall();
                self.visitDefault(c);
            });
        e.visit(visitor);
        return !changes;
    }

    void assignment(const Expression &e) {
        if (prints(e)) return;
        // A message in a branch that the parameters exclude, or that only an X can reach.
        if (prints(e, messages) && isUnreached()) return;
        if (isCallOf(e, "$finish")) return finish(e.as<CallExpression>());
        if (auto called = e.as_if<CallExpression>()) {
            require(!called->isSystemCall(),
                    "unsupported call of " + string(called->getSubroutineName()));
            if (called->type->isVoid()) return call(*called);
            // Nothing uses the value, and a function with one changes nothing else.
            function(*called, false);
            return;
        }
        auto a = e.as_if<AssignmentExpression>();
        auto step = increment(e);
        if (frame.process) {
            auto left = a ? &a->left() : step ? &step->operand() : nullptr;
            if (!left || !writesVariables(*left)) {
                require(a && a->isNonBlocking() && !a->isCompound() &&
                            (!a->timingControl ||
                             a->timingControl->kind == TimingControlKind::Delay),
                        "expected nonblocking assignment");
                return nonblocking(*a);
            }
            require(!sampledBranch, "sampled functions cannot control an assignment");
        }
        if (step)
            return blocking(step->operand(), [&] {
                const auto type = typeOf(*step->type);
                const bool up = step->op == UnaryOperator::Preincrement ||
                                step->op == UnaryOperator::Postincrement;
                return model.add(type, Binary{up ? Binary::Add : Binary::Subtract,
                                              expression(step->operand()), number(type.width, 1)});
            });
        require(a && !a->timingControl && a->isNonBlocking() == isPostponed(a->left()),
                "expected a blocking assignment without delay");
        blocking(a->left(), [&] {
            auto outer = std::exchange(frame.modified, a->isCompound() ? &a->left() : nullptr);
            const auto value = frame.initial ? start(a->right()) : expression(a->right());
            frame.modified = outer;
            return value;
        });
    }

    template <typename Value> void blocking(const Expression &left, Value value) {
        const auto parts = targets(left);
        std::vector<std::pair<string, Destination>> places;
        Written written;
        for (const auto &target : parts) {
            Place part(target.expr.sourceRange);
            auto dest = destination(target.expr);
            const bool word = memoryOf(dest.base) != nullptr;
            string name;
            if (word) {
                require(frame.initial, "invalid combinational assignment target");
                if (isLarge(nameOf(*memoryOf(dest.base)))) {
                    const auto [access, inside] = largeMemory(dest.base, 0);
                    name = access.memory;
                    for (const auto &index : access.indices) {
                        const auto i = std::get_if<int>(&index);
                        require(i, "expected a constant index in an initial block");
                        name = frontend::Words::name(name, *i);
                    }
                    require(frame.path.locals.contains(name),
                            "an initial block cannot assign a memory with more than 65536 words: " +
                                access.memory);
                } else {
                    auto words = memory(dest.base, 0);
                    require(words.names.size() == 1,
                            "expected a constant index in an initial block");
                    name = std::move(words.names.front());
                }
            } else
                name = nameOf(dest.base, true);
            if (auto it = model.free.find(name); it != model.free.end())
                throw std::invalid_argument(onlyUndriven + it->second);
            require((isMemory(dest.base) ? frame.initial : frame.path.locals.contains(name)) &&
                        !loopVariables.contains(name) &&
                        (word || !bindings ||
                         !bindings->findLocal(&dest.base.as<ValueExpressionBase>().symbol)),
                    frame.initial ? "an initial block can only assign registers"
                                  : "invalid combinational assignment target");
            if (parts.size() > 1) {
                require(dest.fixed || !indexDependsOn(target.expr, parts),
                        "a concatenation cannot assign what an index in it reads");
                once(written, name, dest);
            }
            places.emplace_back(std::move(name), std::move(dest));
        }
        const auto rhs = value();
        for (std::size_t i = 0; i < parts.size(); ++i) {
            const auto &[name, dest] = places[i];
            auto part = valueFor(parts[i], rhs, parts.size() > 1);
            require(model.expressions.at(part).type.width == dest.width,
                    "blocking assignment width mismatch");
            if (isMemory(dest.base)) {
                eachWord(name, dest, [&](const string &word, const Part &place) {
                    require(!place.condition, "expected a constant index in an initial block");
                    frame.starts.insert(word);
                    frame.path.locals.at(word).assign(
                        place.offset, place.width, this->part(part, place.from, place.width));
                });
                continue;
            }
            if (frame.initial) frame.starts.insert(name);
            auto &bits = frame.path.locals.at(name);
            if (dest.fixed) {
                if (&dest.base == &parts[i].expr)
                    part = model.add(typeOfValue(name), Unary{Unary::Convert, part});
                bits.assign(dest.parts.front().offset, dest.width, part);
                continue;
            }
            for (const auto &place : dest.parts) assignIf(bits, place, part);
        }
    }

    // Assign the bits that an index selects in a block of combinational logic.
    void assignIf(frontend::Bits &bits, const Part &place, ExprId value) {
        if (!place.moving) {
            bits.assign(model, place.offset, place.width, *place.condition,
                        part(value, place.from, place.width), frame.holds);
            return;
        }
        const int width = static_cast<int>(place.moving->width);
        for (int at : place.moving->touching()) {
            const int first = std::max(at, 0);
            const int end = std::min(at + width, static_cast<int>(place.moving->size));
            const auto selected = place.moving->at(model, at);
            const auto count = static_cast<unsigned>(end - first);
            bits.assign(model, place.offset + static_cast<unsigned>(first), count,
                        place.condition ? both(*place.condition, selected) : selected,
                        part(value, static_cast<unsigned>(first - at), count), frame.holds);
        }
    }

    // In an initial block slang can compute what loop variables and constants decide.
    ExprId start(const Expression &e) {
        const auto value = constant(e);
        if (!value.isInteger() || value.integer().hasUnknown()) return expression(e);
        return literal(typeOf(*e.type), value.integer());
    }

    // Give registers their first values, as an initializer does. Nothing else runs before.
    // A check of parameters or a message has no influence on the design.
    bool idle(const Statement &s) const {
        auto known = [&](const Expression &e) {
            auto value = constant(e);
            return value.isInteger() && !value.integer().hasUnknown() ? std::optional(value)
                                                                      : std::nullopt;
        };
        if (auto block = s.as_if<BlockStatement>())
            return block->blockKind == StatementBlockKind::Sequential && idle(block->body);
        if (auto list = s.as_if<StatementList>())
            return std::ranges::all_of(list->list, [&](auto child) { return idle(*child); });
        if (auto check = s.as_if<ImmediateAssertionStatement>()) {
            auto holds = known(check->cond);
            if (!holds || (check->assertionKind != AssertionKind::Assert &&
                           check->assertionKind != AssertionKind::Assume))
                return false;
            Place place(check->sourceRange);
            require(holds->isTrue(), "a check in an initial block fails");
            return !check->ifTrue || idle(*check->ifTrue);
        }
        if (auto branch = s.as_if<ConditionalStatement>();
            branch && branch->conditions.size() == 1 && !branch->conditions[0].pattern) {
            const auto &test = *branch->conditions[0].expr;
            auto holds = known(test);
            auto passes = [&](const Statement *taken) { return !taken || idle(*taken); };
            if (holds) return passes(holds->isTrue() ? &branch->ifTrue : branch->ifFalse);
            return changesNothing(test) && idle(branch->ifTrue) && passes(branch->ifFalse);
        }
        if (auto st = s.as_if<ExpressionStatement>()) return prints(st->expr) || asksUser(st->expr);
        if (auto declaration = s.as_if<VariableDeclStatement>()) {
            auto init = declaration->symbol.getInitializer();
            return !init || changesNothing(*init);
        }
        return s.kind == StatementKind::Empty;
    }

    // The variable of a block that an option on the command line of the simulator sets.
    static const Symbol *asksUser(const Expression &e) {
        if (auto cast = e.as_if<ConversionExpression>()) return asksUser(cast->operand());
        auto call = e.as_if<CallExpression>();
        if (!call || !call->isSystemCall() || call->arguments().size() != 2 ||
            call->getSubroutineName() != "$value$plusargs")
            return nullptr;
        auto to = call->arguments()[1]->as_if<AssignmentExpression>();
        auto name = (to ? &to->left() : call->arguments()[1])->as_if<NamedValueExpression>();
        return name && isLocal(name->symbol) ? &name->symbol : nullptr;
    }

    // Nobody knows the options, so such a variable has no value afterwards.
    void forgetOptions(const Statement &s) {
        s.visit(makeVisitor([&](auto &, const ExpressionStatement &st) {
            const auto symbol = asksUser(st.expr);
            const auto name = symbol ? variables.find(symbol) : variables.end();
            if (name == variables.end()) return;
            const auto width = typeOfValue(name->second).width;
            frame.path.locals.insert_or_assign(name->second, frontend::Bits(width));
        }));
    }

    // A final block runs after the end of the simulation, so all that matters are its checks.
    static void checkFinal(const Statement &body) {
        auto refuse = [](const auto &range) {
            Place place(range);
            throw std::invalid_argument("unsupported check in a final block");
        };
        std::set<const SubroutineSymbol *> known;
        body.visit(makeVisitor(
            [&](auto &, const ImmediateAssertionStatement &a) { refuse(a.sourceRange); },
            [&](auto &, const ConcurrentAssertionStatement &a) { refuse(a.sourceRange); },
            [&](auto &self, const CallExpression &c) {
                if (auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine)) {
                    if (known.insert(*called).second) (*called)->getBody().visit(self);
                } else if (messages.contains(c.getSubroutineName()) &&
                           c.getSubroutineName() != "$info") {
                    refuse(c.sourceRange);
                }
                self.visitDefault(c);
            }));
    }

    // The checks of a block "#1ps; a: assert (w);", which look at the nets once they are driven.
    // Nothing if the block has other statements or no delay.
    std::vector<const ImmediateAssertionStatement *> lateChecks(const Statement &body) const {
        std::vector<const ImmediateAssertionStatement *> found;
        bool late = false;
        auto visit = [&](auto &self, const Statement &s) -> bool {
            if (auto block = s.as_if<BlockStatement>())
                return block->blockKind == StatementBlockKind::Sequential &&
                       self(self, block->body);
            if (auto list = s.as_if<StatementList>())
                return std::ranges::all_of(list->list,
                                           [&](auto child) { return self(self, *child); });
            if (auto timed = s.as_if<TimedStatement>()) {
                late = late || timed->timing.kind == TimingControlKind::Delay;
                return timed->timing.kind == TimingControlKind::Delay && self(self, timed->stmt);
            }
            if (auto check = s.as_if<ImmediateAssertionStatement>(); check && late) {
                found.push_back(check);
                return check->assertionKind == AssertionKind::Assert ||
                       check->assertionKind == AssertionKind::Assume;
            }
            return s.kind == StatementKind::Empty || idle(s);
        };
        if (!visit(visit, body)) found.clear();
        return found;
    }

    // Only constants have the same value at all times.
    void lateCheck(const ImmediateAssertionStatement &check) {
        Place place(check.sourceRange);
        const auto id = expression(check.cond);
        auto signals = model.statesOf(id);
        signals.merge(model.inputsOf(id));
        const string only = "a check after a delay in an initial block can only read constants";
        for (const auto &name : signals)
            throw std::invalid_argument(undriven.contains(name) ? "undriven signal: " + name
                                                                : only + ", not " + name);
        require(!model.readsUnknown(id), only);
        for (auto action : {check.ifTrue, check.ifFalse})
            require(!action || reports(*action, action == check.ifFalse), onlyPrints);
        const auto value = model.valueAtStart(id);
        require(value.has_value(), "expected a check of constants in an initial block");
        require(*value != 0, "a check in an initial block fails");
    }

    // A check of what the same initial block has assigned before.
    void startCheck(const ImmediateAssertionStatement &check) {
        if (decided(frame.path.guard) == false) return;
        const auto holds = decided(expression(check.cond));
        const bool asserts = check.assertionKind == AssertionKind::Assert ||
                             check.assertionKind == AssertionKind::Assume;
        require(asserts && holds && decided(frame.path.guard),
                "expected a check of constants in an initial block");
        for (auto action : {check.ifTrue, check.ifFalse})
            require(!action || reports(*action, action == check.ifFalse), onlyPrints);
        require(*holds, "a check in an initial block fails");
    }

    // The truth of a condition if it is a constant.
    std::optional<bool> decided(ExprId id) const {
        const auto bits = model.constantBits(id);
        return bits ? std::optional(std::ranges::contains(*bits, true)) : std::nullopt;
    }

    // The large memories in an initial block. A loop cannot reach the words of a larger one.
    std::set<string> largeIn(const Statement &body) const {
        std::set<string> result;
        body.visit(makeVisitor([&](auto &, const ValueExpressionBase &value) {
            if (!value.type->isUnpackedArray() || isLocal(value.symbol)) return;
            const auto name = hierarchy.name(frontend::Hierarchy::signal(value.symbol));
            if (!isLarge(name)) return;
            std::uint64_t count = 1;
            for (const auto &range : memories.at(name))
                count *= range.fullWidth();
            if (count <= maxIterations) result.insert(name);
        }));
        return result;
    }

    // Take the first value of the words from what an initial block has assigned.
    void startLarge(const string &name, const Statement &body) {
        auto &memory = model.large.at(name);
        std::optional<std::vector<bool>> first;
        std::size_t assigned = 0;
        const auto words = allWords(name);
        for (const auto &word : words) {
            const auto &value = frame.path.locals.at(word);
            unsigned known = 0;
            for (unsigned i = 0; i < memory.type.width; ++i)
                known += value.known(i, 1);
            if (!known) {
                if (frame.starts.contains(word)) uncertainStarts.emplace(name, body.sourceRange);
                continue;
            }
            const auto bits = known == memory.type.width
                                  ? model.constantBits(value.read(model, memory.type, 0))
                                  : std::nullopt;
            require(bits.has_value(), "an initial block can only assign constants: " + word);
            require(!first || first == bits, differentWords + name);
            first = bits;
            ++assigned;
        }
        if (!assigned) return;
        require(assigned == words.size(), differentWords + name);
        require(initialized.emplace(name, body.sourceRange).second,
                "several initial blocks assign " + name);
        memory.initial = literal(memory.type, wordOf(*first));
    }

    void initialize(const Statement &body) {
        Place place(body.sourceRange);
        begin(nullptr, model.add({1, false}, true));
        frame.initial = true;
        const auto large = largeIn(body);
        for (const auto &[name, drivers] : driver) {
            const auto bits = static_cast<unsigned>(drivers.size());
            if (!isLarge(name)) frame.path.locals.emplace(name, bits);
            if (large.contains(name))
                for (const auto &word : allWords(name))
                    frame.path.locals.emplace(word, bits);
        }
        execute(body);
        Results results;
        for (const auto &name : large)
            startLarge(name, body);
        for (const auto &[name, value] : frame.path.locals) {
            if (!driver.contains(name)) continue;
            const auto type = model.states.at(name);
            unsigned known = 0;
            for (unsigned i = 0; i < type.width; ++i)
                known += value.known(i, 1);
            if (known == 0) {
                if (frame.starts.contains(name)) uncertainStarts.emplace(name, body.sourceRange);
                continue;
            }
            require(known == type.width, "an initial block must assign every bit of " + name);
            const auto start = value.read(model, type, 0);
            const auto bits = model.constantBits(start);
            const bool any = isAny(start, results) && (!canBeX(start) || fourState.contains(name));
            require(bits || any, functionIn(start).empty()
                                     ? "an initial block can only assign constants: " + name
                                     : "a C function has to give the whole first value of " + name);
            require(initialized.emplace(name, body.sourceRange).second,
                    "several initial blocks assign " + name);
            if (auto old = model.initial.find(name); old != model.initial.end())
                replaced.insert(*old);
            model.started.erase(name);
            if (any) {
                model.initial.erase(name);
                startWith(name, start);
                continue;
            }
            model.initial.insert_or_assign(name, literal(type, wordOf(*bits)));
        }
        frame = {};
    }

    // The bits of the results of C functions that a first value has used.
    using Results = std::map<std::size_t, std::vector<bool>>;

    // True if all bits are X or come from C functions. A register that starts so is like one
    // without a first value. No two bits may come from the same one of a result, because they
    // would always be equal.
    bool isAny(ExprId id, Results &results) const {
        return isAny(id, 0, model.expressions.at(id).type.width, results);
    }
    bool isAny(ExprId id, unsigned offset, unsigned width, Results &results) const {
        const auto &[type, value] = model.expressions.at(id);
        if (offset + width > type.width) return false;
        if (auto unknown = std::get_if<Unknown>(&value)) {
            const auto &read = model.outsideReads.at(unknown->read);
            if (read.call.empty()) return true;
            auto &used = results.try_emplace(unknown->read, type.width).first->second;
            const auto first = used.begin() + offset;
            if (std::find(first, first + width, true) != first + width) return false;
            std::fill(first, first + width, true);
            return true;
        }
        if (auto s = std::get_if<Select>(&value); s && !s->index)
            return isAny(s->operand, s->offset + offset, width, results);
        if (auto u = std::get_if<Unary>(&value);
            u && (u->op == Unary::Convert || u->op == Unary::SignExtend))
            return isAny(u->operand, offset, width, results);
        auto c = std::get_if<Concat>(&value);
        if (!c) return false;
        unsigned at = 0;
        for (unsigned copy = 0; copy < c->repeat; ++copy)
            for (auto part : c->parts | std::views::reverse) {
                const auto size = model.expressions.at(part).type.width;
                const auto first = std::max(at, offset), end = std::min(at + size, offset + width);
                if (first < end && !isAny(part, first - at, end - first, results)) return false;
                at += size;
            }
        return true;
    }

    // Whether some bit of such a value can be X.
    bool canBeX(ExprId id) const {
        const auto &expr = model.expressions.at(id);
        if (auto unknown = std::get_if<Unknown>(&expr.value)) {
            const auto &read = model.outsideReads.at(unknown->read);
            return read.call.empty() || read.canBeX;
        }
        bool result = false;
        eachOperand(expr, [&](ExprId operand) { result = result || canBeX(operand); });
        return result;
    }

    // The name of a C function on which the value depends, if there is one.
    string functionIn(ExprId id) const {
        const auto &expr = model.expressions.at(id);
        auto unknown = std::get_if<Unknown>(&expr.value);
        auto result = unknown ? model.outsideReads.at(unknown->read).function : string();
        eachOperand(expr, [&](ExprId operand) {
            if (result.empty()) result = functionIn(operand);
        });
        return result;
    }

    // Note where the first value of a register comes from.
    void startWith(const string &name, ExprId start) {
        if (auto function = functionIn(start); !function.empty())
            model.started.insert_or_assign(name, Model::Start{std::move(function), canBeX(start)});
    }

    static slang::SVInt wordOf(const std::vector<bool> &bits) {
        std::vector<std::byte> bytes((bits.size() + 7) / 8);
        for (std::size_t i = 0; i < bits.size(); ++i)
            if (bits[i]) bytes[i / 8] |= std::byte{1} << (i % 8);
        return slang::SVInt(static_cast<slang::bitwidth_t>(bits.size()), bytes, false);
    }

    // A signal keeps its value on the paths that do not assign it. This can be any value that it
    // had at some moment before, also between two samples. The model leaves it open. The result
    // tells whether there is such a path.
    bool keep(const string &name, frontend::Bits &value, unsigned offset, unsigned width) {
        const auto gaps = value.gaps(offset, width);
        for (const auto &gap : gaps) {
            const BitType type{gap.width, false, static_cast<int>(gap.width) - 1, 0};
            const auto any = model.add(type, Unknown{model.outsideReads.size()});
            model.outsideReads.push_back(
                {.memory = {},
                 .literal = {},
                 .processes = {},
                 .value = any,
                 .condition = gap.only ? negated(*gap.only) : model.add({1, false}, true),
                 .firstSample = 0,
                 .holding = name});
            value.assign(gap.offset, gap.width,
                         gap.only ? model.add(type, Mux{*gap.only,
                                                        value.read(model, type, gap.offset), any})
                                  : any);
        }
        return !gaps.empty();
    }

    // An always_comb should assign its signals on every path. The user may want to know.
    void breaksPromise(const string &name, const ProceduralBlockSymbol &block) {
        model.incomplete.emplace(name, position(block.location));
    }

    void lowerCombinational(const Statement &block, bool follows, const Drives &driven,
                            bool holds = false,
                            const ProceduralBlockSymbol *promise = nullptr) {
        Place place(block.sourceRange);
        drives = driven;
        postponed = assignedLater(block);
        begin(nullptr, model.add({1, false}, true));
        frame.follows = follows;
        frame.holds = holds;
        ownChecks = model.properties.size();
        for (const auto &[name, bits] : drives)
            frame.path.locals.emplace(name, static_cast<unsigned>(bits.size()));
        execute(block);
        for (const auto &[name, bits] : drives) {
            auto &value = frame.path.locals.at(name);
            runs(bits, [&](unsigned offset, unsigned width) {
                if (holds && keep(name, value, offset, width) && promise)
                    breaksPromise(name, *promise);
                require(value.known(offset, width),
                        "incomplete combinational assignment to " + name);
            });
            defineBits(name, bits, value);
            auto others = bits;
            others.flip();
            runs(others, [&](unsigned offset, unsigned width) {
                if (!value.empty(offset, width))
                    throw std::logic_error("unexpected assignment to " + name);
            });
        }
        frame = {};
        postponed.clear();
    }

    std::optional<Transparent> transparent(const frontend::Latch &latch) const {
        auto clock = hierarchy.clockOf(latch.signal);
        if (clock) clock = hierarchy.edgeOf(*clock, !latch.value);
        if (!clock) return std::nullopt;
        const auto gate = hierarchy.gates.find(*clock);
        const frontend::Bit bit{&frontend::Hierarchy::signal(*latch.signal.symbol),
                                latch.signal.place};
        return Transparent{*clock, latch.body, gate != hierarchy.gates.end() &&
                                                   gate->second.state == bit};
    }

    // Leave out a latch without a value here, such as that of a gate whose clock only goes to an
    // output. It may do nothing else.
    void hold(const ProceduralBlockSymbol &block, const string &reason = {}) {
        const auto &latch = block.getBody();
        Place place(latch.sourceRange);
        const auto found = frontend::latchOf(block);
        const bool named = block.procedureKind == ProceduralBlockKind::AlwaysLatch ||
                           (found && hierarchy.clockOf(found->signal));
        latch.visit(makeVisitor(
            [&](auto &self, const AssignmentExpression &a) {
                for (const auto &target : targets(a.left())) {
                    const auto &signal = rootOf(target.expr);
                    if (auto n = signal.as_if<NamedValueExpression>(); n && isLocal(n->symbol))
                        continue;
                    const auto name = nameOf(signal, true);
                    require(model.states.contains(name) || held.contains(name), openLatch);
                    held.emplace(name, Held{latch.sourceRange,
                                            !reason.empty() ? reason
                                            : named         ? openLatch
                                                    : "incomplete combinational assignment to " +
                                                          name});
                    if (block.procedureKind == ProceduralBlockKind::AlwaysComb)
                        breaksPromise(name, block);
                    forget(name);
                }
                self.visitDefault(a);
            },
            [&](auto &self, const UnaryExpression &u) {
                require(!increment(u), openLatch);
                self.visitDefault(u);
            },
            [&](auto &, const CallExpression &) { throw std::invalid_argument(openLatch); },
            [&](auto &, const ImmediateAssertionStatement &) {
                throw std::invalid_argument(openLatch);
            }));
    }

    void forget(const string &name) {
        model.states.erase(name);
        model.storage.erase(name);
        driver.erase(name);
    }

    // The signals that a block of combinational logic assigns without blocking, also in a task.
    std::set<string> assignedLater(const Statement &block) const {
        std::map<string, slang::SourceRange> result;
        std::set<string> others;
        std::vector<const Statement *> bodies{&block};
        std::set<const SubroutineSymbol *> known;
        auto visitor = makeVisitor(
            [&](auto &self, const AssignmentExpression &a) {
                for (const auto &target : targets(a.left())) {
                    const auto &root = rootOf(target.expr);
                    const auto word = memoryOf(root);
                    auto value = (word ? *word : root).template as_if<ValueExpressionBase>();
                    if (!value || isLocal(value->symbol)) continue;
                    const auto name = hierarchy.name(value->symbol);
                    if (a.isNonBlocking())
                        result.emplace(name, a.sourceRange);
                    else
                        others.insert(name);
                }
                self.visitDefault(a);
            },
            [&](auto &self, const CallExpression &c) {
                if (auto called = std::get_if<const SubroutineSymbol *>(&c.subroutine))
                    if (known.insert(*called).second) bodies.push_back(&(*called)->getBody());
                self.visitDefault(c);
            });
        while (!bodies.empty()) {
            const auto body = bodies.back();
            bodies.pop_back();
            body->visit(visitor);
        }
        for (const auto &[name, range] : result) {
            Place place(range);
            require(!others.contains(name), "expected one kind of assignment to " + name);
        }
        const auto names = result | std::views::keys;
        return {names.begin(), names.end()};
    }

    bool isPostponed(const Expression &left) const {
        const auto parts = targets(left);
        return !postponed.empty() && std::ranges::all_of(parts, [&](const Target &target) {
            auto value = rootOf(target.expr).as_if<ValueExpressionBase>();
            return value && !isLocal(value->symbol) &&
                   postponed.contains(hierarchy.name(value->symbol));
        });
    }

    void lowerLatch(const Transparent &latch, bool follows, const Drives &own) {
        Place place(latch.body->sourceRange);
        lowerCombinational(*latch.body, follows, own);
        auto enter = [&](const string &name) {
            latches.emplace(name, latch);
            if (!isJoined(latch.clock)) return;
            // Between two pulses at one moment the latch is open for no time. It can keep its
            // value or take the new one.
            const auto [it, isNew] = glitches.try_emplace(latch.clock);
            if (isNew) it->second = model.add({1, false}, false);
            auto &value = model.definitions.at(name);
            const auto type = model.expressions.at(value).type;
            const auto kept = model.add(type, Unknown{model.outsideReads.size()});
            model.outsideReads.push_back({.memory = {}, .literal = {}, .processes = {},
                                          .value = kept, .condition = it->second,
                                          .firstSample = 0, .holding = name});
            value = model.add(type, Mux{it->second, kept, value});
        };
        for (const auto &[name, bits] : own) {
            if (!parts.contains(name)) {
                enter(name);
                continue;
            }
            runs(bits, [&](unsigned offset, unsigned width) {
                enter(partName(name, offset, width));
            });
        }
    }

    // One bit of an enable. The others can have other drivers.
    ExprId bitOf(const frontend::Term &term) {
        const auto &expr = *term.expr;
        const auto bit = static_cast<unsigned>(term.place);
        if (typeOf(*expr.type).width == 1) return expression(expr);
        if (const auto place = placeOf(expr))
            return bitsAt(rootOf(expr), {1, false}, *place + bit, 0);
        return bitsOf(expression(expr), bit, 1);
    }

    // Whether the inputs that select the clocks have one of the values in a part of this table.
    ExprId choose(const std::vector<bool> &table, std::size_t first, std::size_t count,
                  std::size_t select) {
        const auto part = table | std::views::drop(first) | std::views::take(count);
        if (std::ranges::adjacent_find(part, std::ranges::not_equal_to{}) == part.end())
            return model.add({1, false}, bool{part.front()});
        const auto half = count / 2;
        if (std::ranges::equal(part | std::views::take(half), part | std::views::drop(half)))
            return choose(table, first, half, select + 1);
        const auto &[symbol, place] = hierarchy.selects.at(select);
        const auto name = hierarchy.readAs(*symbol);
        const auto bit = this->part(model.add(model.states.at(name), name),
                                    static_cast<unsigned>(place), 1);
        const auto low = choose(table, first, half, select + 1);
        const auto high = choose(table, first + half, half, select + 1);
        return model.add({1, false}, Mux{bit, high, low});
    }

    // Whether a clock has this source. Two sources of one clock exclude each other in a way that
    // later checks can see, also if one of them belongs to the other edge of the clock.
    std::optional<ExprId> isSelected(std::size_t clock) {
        if (hierarchy.modesOf(clock).size() == hierarchy.modeCount) return std::nullopt;
        auto single = [&](std::size_t one) {
            std::vector<bool> table;
            const auto own = hierarchy.modesOf(one);
            for (auto mode : hierarchy.modes)
                table.push_back(own.contains(mode));
            const auto [it, isNew] = selected.try_emplace(table);
            if (isNew) it->second = choose(table, 0, table.size(), 0);
            return it->second;
        };
        auto result = single(clock);
        // Clocks that logic joins in one mode exclude each other in another way.
        for (auto other : hierarchy.variantsOf(clock))
            if (hierarchy.modesOf(other) != hierarchy.modesOf(clock))
                result = both(result, negated(single(other)));
        return result;
    }

    // The sources of a gate that are at the level before their edge whenever the last one is. A
    // register that is a clock can be active while its own source is not.
    std::vector<std::size_t> sourcesOf(std::size_t clock) const {
        std::vector<std::size_t> result;
        for (auto at = clock; result.empty() || hierarchy.baseOf(at) != at; result.push_back(at))
            at = hierarchy.gates.at(at).source;
        return result;
    }

    // Two pulses of a joined clock can follow each other at once. What is assigned without blocking
    // in between changes only during the second one.
    static inline const string endsInPulse =
        "behind a clock that logic joins from several ones, expected blocking assignments to ";

    // The enable must not change while its clock is at the level after the edge. A latch that is
    // closed for all of this time is sure to hold it, and so is an input that never changes. A
    // register can do so as well, and checkEnables() looks at its processes once they are read.
    const Enable &enableOf(std::size_t clock) {
        const auto [it, isNew] = enables.try_emplace(clock);
        if (isNew)
            for (const auto &term : hierarchy.gates.at(clock).enables)
                addEnable(clock, term, it->second);
        return it->second;
    }

    void addEnable(std::size_t clock, const frontend::Term &term, Enable &own) {
        const auto &gate = hierarchy.gates.at(clock);
        const auto &name = hierarchy.clocks[clock].name;
        Place place(gate.logic->sourceRange);
        const auto sources = sourcesOf(clock);
        const auto result = bitOf(term);
        bool latched = false;
        std::set<std::pair<string, unsigned>> registers;
        std::set<std::pair<ExprId, unsigned>> seen;
        // Follow each bit alone, because the bits of a vector can come from different clocks.
        auto holds = [&](auto &self, ExprId whole, unsigned place) -> void {
            // A block assigns each latch, so this stops there.
            const auto bit = model.source(whole, place, false);
            if (!bit || !seen.emplace(bit->id, bit->offset).second) return;
            const auto [id, offset] = *bit;
            const auto &value = model.expressions.at(id).value;
            require(!std::holds_alternative<Unknown>(value) &&
                        !std::holds_alternative<Access>(value),
                    frontend::needsLatch(name, gate.hint));
            if (auto signal = std::get_if<string>(&value)) {
                if (model.stable.contains(*signal)) return;
                if (auto it = latches.find(*signal); it != latches.end()) {
                    latched = true;
                    own.latch = *signal;
                    require(!later.contains(*signal) || !isJoined(gate.source), endsInPulse +
                                                                                    *signal);
                    for (auto mode : gate.modes)
                        require(std::ranges::any_of(hierarchy.inMode(it->second.clock, mode),
                                                    [&](std::size_t closing) {
                                                        return std::ranges::contains(sources,
                                                                                     closing);
                                                    }),
                                frontend::needsLatch(name, gate.hint));
                    return;
                }
                if (auto wire = model.definitions.find(*signal); wire != model.definitions.end()) {
                    require(!later.contains(*signal) || !isJoined(gate.source), endsInPulse +
                                                                                    *signal);
                    return self(self, wire->second, offset);
                }
                require(model.states.contains(*signal) && !memories.contains(storeOf(*signal)),
                        frontend::needsLatch(name, gate.hint));
                registers.emplace(*signal, offset);
            }
            const auto unary = std::get_if<Unary>(&value);
            const auto binary = std::get_if<Binary>(&value);
            const bool single = (unary && unary->op == Unary::Invert) ||
                                (binary && (binary->op == Binary::BitAnd ||
                                            binary->op == Binary::BitOr ||
                                            binary->op == Binary::BitXor));
            eachOperand(model.expressions.at(id), [&](ExprId operand) {
                const auto width = model.expressions.at(operand).type.width;
                for (unsigned i = single ? offset : 0; i < (single ? offset + 1 : width); ++i)
                    self(self, operand, i);
            });
        };
        holds(holds, result, 0);
        own.registers.insert(registers.begin(), registers.end());
        own.terms.push_back({result, term.value, latched, !registers.empty()});
    }

    // The condition for an edge of the clock behind a gate or a register, at an edge of the
    // input. For a joined clock this is an edge of one source that the gate lets through.
    ExprId passes(std::vector<LateReads> &reads, std::size_t clock) {
        if (const auto known = passed.find(clock); known != passed.end()) return known->second;
        const auto &gate = hierarchy.gates.at(clock);
        auto &late = reads.at(*gate.modes.begin());
        const auto chosen = isSelected(clock);
        const bool gated = hierarchy.gates.contains(gate.source);
        auto result = model.clocks[clock].gate->enable;
        if (gate.never) {
            result = model.add({1, false}, false);
        } else if (gate.state) {
            // Several sources of a joined clock can write the register.
            const auto edge = changes(late, clock);
            result = chosen ? both(*chosen, edge) : edge;
            if (isJoined(gate.source)) result = both(enabled(reads, gate.source), result);
        } else {
            Place place(gate.logic->sourceRange);
            LateReads::Reader reader{hierarchy.stepsOf(clock)};
            if (gated) result = enabled(reads, gate.source);
            if (chosen) result = both(result, *chosen);
            for (const auto &term : enableOf(clock).terms) {
                const auto found = late.value(reader, term.expr);
                result = both(result, term.value ? found : negated(found));
            }
            // Nothing has changed the level of the clock since the last sample.
            if (gate.pulse) result = both(result, isActive(*gate.pulse));
        }
        passed.emplace(clock, result);
        return result;
    }

    // Whether logic joins a clock from several ones, also in front of other gates or registers.
    bool isJoined(std::size_t clock) const {
        return hierarchy.inMode(clock, *hierarchy.modesOf(clock).begin()).size() > 1;
    }

    // The same for a whole clock. A joined one has an edge only if all other sources are low.
    ExprId enabled(std::vector<LateReads> &reads, std::size_t clock) {
        const auto [it, isNew] = finished.try_emplace(clock);
        if (!isNew) return it->second;
        auto result = passes(reads, clock);
        if (const auto &gate = hierarchy.gates.at(clock); gate.joins)
            result = alone(reads, clock, *gate.modes.begin());
        finished.at(clock) = model.clocks[clock].gate->enable = result;
        return result;
    }

    // At one moment one source can end its pulse and another one start its own. The joined clock
    // then has an edge or not, which depends on the order.
    ExprId alone(std::vector<LateReads> &reads, std::size_t clock, std::size_t mode) {
        const int step = hierarchy.stepsOf(clock);
        const auto open = model.add({1, false}, Unknown{model.outsideReads.size()});
        model.outsideReads.push_back({});
        auto condition = model.add({1, false}, false);
        const auto pulse = begins(reads, clock);
        auto result = pulse;
        for (const auto other : hierarchy.inMode(clock, mode)) {
            if (other == clock) continue;
            auto &late = reads.at(mode);
            const int from = hierarchy.stepsOf(other);
            const auto before = isActive(other);
            // Without delays a register changes a little later than its clock. In hardware with
            // a balanced clock tree both changes come at the same moment.
            auto free = open;
            if (from > step) free = both(open, late.balanced());
            if (from < step) free = either(open, negated(late.balanced()));
            // How a later register changes is not known yet, so assume the worst.
            if (from <= step) free = both(ends(late, other), free);
            condition = either(condition, both(before, from > step ? late.balanced()
                                                                   : ends(late, other)));
            result = both(result, negated(both(before, negated(free))));
            // Two sources that start together make one edge.
            if (from < step || (from == step && other < clock))
                result = both(result, negated(begins(reads, other)));
        }
        const auto place = std::get<Unknown>(model.expressions.at(open).value).read;
        auto &read = model.outsideReads.at(place);
        read.value = open;
        read.condition = both(pulse, condition);
        read.glitch = clockName(clock);
        glitch.emplace(clock, both(read.condition, open));
        return result;
    }

    // Whether a source of a joined clock starts a pulse. The sources share this expression, so that
    // later checks see that they exclude each other.
    ExprId begins(std::vector<LateReads> &reads, std::size_t clock) {
        if (const auto it = pulses.find(clock); it != pulses.end()) return it->second;
        const auto result = both(happens(hierarchy.inputOf(clock)), passes(reads, clock));
        return pulses.emplace(clock, result).first->second;
    }

    ExprId either(ExprId a, ExprId b) { return model.add({1, false}, Binary{Binary::Or, a, b}); }
    ExprId happens(std::size_t input) const { return model.clocks.at(input).now.value(); }

    // Whether a clock is at the level after its edge, just before the sample.
    ExprId isActive(std::size_t clock) {
        const bool rises = hierarchy.clocks[clock].rising;
        const auto found = hierarchy.gates.find(clock);
        if (found == hierarchy.gates.end()) {
            const auto &name = hierarchy.clocks[clock].name;
            model.states.emplace(name, BitType{1, false});
            model.levelsOfClocks.insert(name);
            const auto level = model.add({1, false}, name);
            return rises ? level : negated(level);
        }
        const auto &gate = found->second;
        if (gate.state) {
            const auto name = hierarchy.name(*gate.state->symbol);
            const auto level = part(model.add(model.states.at(name), name),
                                    static_cast<unsigned>(gate.state->place), 1);
            return rises ? level : negated(level);
        }
        auto result = isActive(gate.source);
        std::optional<ExprId> held;
        for (const auto &term : enableOf(clock).terms) {
            const auto one = term.value ? term.expr : negated(term.expr);
            if (term.latched)
                held = held ? both(*held, one) : one;
            else
                result = both(result, one);
        }
        if (!held) return result;
        // The latch has taken another value since then if its clock has gone back.
        auto open = std::ranges::find(model.openGates, clock, &std::pair<const string,
                                                                         std::size_t>::second);
        if (open == model.openGates.end()) {
            const auto name = newName(model, clockName(clock), "_open");
            open = model.openGates.emplace(name, clock).first;
            model.states.emplace(name, BitType{1, false});
            opening.emplace_back(name, *held);
            // The source can be high from the start, before the latch was ever open.
            const auto first = model.add({1, false}, Unknown{model.outsideReads.size()});
            model.outsideReads.push_back({.memory = {}, .literal = {}, .processes = {},
                                          .value = first, .condition = isActive(gate.source),
                                          .firstSample = 0, .holding = enableOf(clock).latch});
            model.initial.emplace(name, first);
        }
        return both(result, model.add({1, false}, open->first));
    }

    // Whether the source of a clock takes it back to the level before its edge.
    ExprId ends(LateReads &late, std::size_t clock) {
        const auto base = sourcesOf(clock).back();
        const auto found = hierarchy.gates.find(base);
        if (found == hierarchy.gates.end())
            return happens(hierarchy.edgeOf(base, !hierarchy.clocks[base].rising).value());
        const auto after = part(late.after(hierarchy.name(*found->second.state->symbol),
                                           hierarchy.stepsOf(base)),
                                static_cast<unsigned>(found->second.state->place), 1);
        return hierarchy.clocks[base].rising ? negated(after) : after;
    }

    void enableGates(std::vector<LateReads> &reads, int step) {
        for (const auto &[clock, gate] : hierarchy.gates)
            if (hierarchy.stepsOf(clock) == step) enabled(reads, clock);
        if (step) return;
        for (const auto &[clock, happens] : glitches) {
            std::optional<ExprId> any;
            for (auto one : hierarchy.variantsOf(clock))
                for (auto source : hierarchy.gatesOf(one))
                    if (auto it = glitch.find(source); it != glitch.end())
                        any = any ? either(*any, it->second) : it->second;
            model.expressions.at(happens).value = model.expressions.at(any.value()).value;
        }
        // These expressions are older than the last search.
        if (!glitches.empty()) findLatchReads();
    }

    // Tell what the latches of a gate have let through since the last edge of its source.
    void rememberGates() {
        for (const auto &[name, open] : opening) {
            const auto source = hierarchy.gates.at(model.openGates.at(name)).source;
            const auto &gate = model.clocks[source].gate;
            Update update{name, gate ? gate->enable : model.add({1, false}, true), open, 0};
            update.clock = source;
            update.process = processes.size();
            model.updates.push_back(std::move(update));
        }
    }

    // The registers that enable a gate must change only when its source goes back, and a reset may
    // only turn the gate off. Otherwise the clock has an edge between two samples.
    void checkEnables() {
        // A reset can also end a pulse.
        for (const auto &[clock, gate] : hierarchy.gates) {
            if (!gate.pulse) continue;
            Place place(gate.logic->sourceRange);
            for (auto begin : hierarchy.gatesOf(*gate.pulse))
                for (const auto &reset : model.resets)
                    if (const auto own = enables.find(begin);
                        own != enables.end() &&
                        std::ranges::any_of(reset.updates, [&](const Update &update) {
                            return readsBit(own->second, update);
                        }))
                        clear(clock, reset);
        }
        for (const auto &[clock, own] : enables) {
            const auto &gate = hierarchy.gates.at(clock);
            Place place(gate.logic->sourceRange);
            const auto sources = sourcesOf(clock);
            auto isBack = [&](std::size_t other) {
                return std::ranges::any_of(sources, [&](std::size_t source) {
                    const auto back = hierarchy.edgeOf(source, !hierarchy.clocks[source].rising);
                    return back && std::ranges::contains(hierarchy.variantsOf(*back), other);
                });
            };
            for (const auto &update : model.updates)
                require(!readsBit(own, update) || isBack(processClocks.at(update.process)),
                        frontend::needsLatch(clockName(clock), gate.hint));
            for (const auto &reset : model.resets) {
                for (const auto &term : own.terms)
                    require(!term.latched || !term.direct ||
                                std::ranges::none_of(reset.updates, [&](const Update &update) {
                                    return model.statesOf(term.expr).contains(update.state);
                                }),
                            frontend::needsLatch(clockName(clock), gate.hint));
                if (std::ranges::any_of(reset.updates, [&](const Update &update) {
                        return readsBit(own, update) && !turnsOff(own.terms, update);
                    }))
                    clear(clock, reset);
            }
        }
    }

    // Whether an assignment can change a register that enables a gate.
    bool readsBit(const Enable &own, const Update &update) const {
        return std::ranges::any_of(own.registers, [&](const auto &one) {
            return writes(update, one.first, one.second);
        });
    }

    // A reset can make an edge of a gate. The processes there must have the same reset.
    void clear(std::size_t clock, const AsyncReset &reset) {
        const string edge = (hierarchy.clocks[clock].rising ? "posedge " : "negedge ") +
                            clockName(clock);
        cleared[clock].push_back({edge, reset});
        for (std::size_t i = 0; i < processes.size(); ++i)
            require(!std::ranges::contains(hierarchy.gatesOf(processClocks[i]), clock) ||
                        covers(processResets[i], reset), makesEdge(edge));
    }

    // Whether a reset gives each enable that reads the register a value that closes the gate.
    bool turnsOff(const std::vector<Enable::Term> &terms, const Update &reset) const {
        return std::ranges::all_of(terms, [&](const Enable::Term &term) {
            if (!term.direct || !model.statesOf(term.expr).contains(reset.state)) return true;
            // Follow the bit through inverters. The reset must decide a single bit, so a NOT of a
            // whole vector ends this.
            bool value = term.value;
            auto bit = model.source(term.expr, 0);
            while (bit) {
                const auto unary = std::get_if<Unary>(&model.expressions.at(bit->id).value);
                if (!unary ||
                    (unary->op != Unary::Invert &&
                     (unary->op != Unary::Not ||
                      model.expressions.at(unary->operand).type.width != 1)))
                    break;
                value = !value;
                bit = model.source(unary->operand, bit->offset);
            }
            if (!bit) return false;
            const auto name = std::get_if<string>(&model.expressions.at(bit->id).value);
            const auto width = model.expressions.at(reset.rhs).type.width;
            if (!name || reset.index) return false;
            if (*name != reset.state) return true;
            if (bit->offset < reset.offset || bit->offset >= reset.offset + width) return true;
            return model.constantBits(reset.rhs).value().at(bit->offset - reset.offset) != value;
        });
    }

    // Whether nothing can tell that a clock has an edge from a reset. The disable condition cancels
    // every attempt that is open then, and none can start. So only a function that reads a sample
    // from before the start of its attempt would count this edge.
    bool isHarmless(const ResetEdge &made, ExprId disable, std::size_t read) const {
        const auto canceling = model.levels(disable, true);
        return canceling && made.reset.products.empty() &&
               std::ranges::all_of(made.reset.sources, [&](const BitLevel &source) {
                   return std::ranges::contains(*canceling, source);
               }) &&
               std::ranges::none_of(model.expressions | std::views::drop(read), [](const Expr &e) {
                   return std::holds_alternative<Early>(e.value);
               });
    }

    static string makesEdge(const string &edge) {
        return "a reset makes an edge between two samples, and not all processes at @(" + edge +
               ") have the same reset";
    }

    // Whether the source of a register makes it change to the level of the clock.
    ExprId changes(LateReads &late, std::size_t clock) {
        const auto &gate = hierarchy.gates.at(clock);
        const auto name = hierarchy.name(*gate.state->symbol);
        const auto bit = static_cast<unsigned>(gate.state->place);
        Place place(declared.at(name));
        for (const auto &update : model.updates)
            if (writes(update, name, bit))
                require(std::ranges::contains(hierarchy.variantsOf(gate.source),
                                              processClocks.at(update.process)),
                        "expected one process that assigns the clock " + clockName(clock));
        for (const bool level : {false, true})
            require(model.writtenOnce(name, BitLevel{name, bit, level}),
                    "two assignments at one edge could pulse the clock " + clockName(clock));
        const auto before = model.add(model.states.at(name), name);
        const auto after = late.after(name, hierarchy.stepsOf(clock));
        const auto was = part(before, bit, 1), is = part(after, bit, 1);
        return model.clocks[clock].rising ? both(negated(was), is) : both(was, negated(is));
    }

    bool writes(const Update &update, const string &name, unsigned bit) const {
        const auto width = model.expressions.at(update.rhs).type.width;
        return update.state == name &&
               (update.index || (update.offset <= bit && bit < update.offset + width));
    }

    string clockName(std::size_t clock) const { return hierarchy.clocks[clock].name; }

    // Resets and first values act without an edge of the source. They may not make a register
    // change to the level that starts processes and checks, unless this has no effect.
    void checkStates() {
        for (const auto &[clock, gate] : hierarchy.gates) {
            if (!gate.state) continue;
            const auto name = hierarchy.name(*gate.state->symbol);
            const auto bit = static_cast<unsigned>(gate.state->place);
            const bool level = model.clocks[clock].rising;
            const string edge = (level ? "posedge " : "negedge ") + clockName(clock);
            Place place(declared.at(name));
            require(times.size() <= 1 && std::ranges::all_of(delayed, [&](const auto &one) {
                        return delays.contains(one);
                    }), "with a clock from a register all assignments to registers need the same "
                        "delay, and wires none");
            require(!model.started.contains(name),
                    "the first value could make an edge at the start: " + edge);
            // A variable has its first value before any process waits for an edge, a wire not.
            const auto first = model.initial.find(name);
            const bool starts = first == model.initial.end()
                                    ? !level && !fourState.contains(name)
                                    : model.constantBits(first->second).value().at(bit) == level;
            require(!starts || (!gate.passes && !initialized.contains(name)),
                    "the first value could make an edge at the start: " + edge);
            for (const auto &reset : model.resets) {
                if (std::ranges::none_of(reset.updates, [&](const Update &update) {
                        return writes(update, name, bit) &&
                               (update.index || model.constantBits(update.rhs)
                                                        .value().at(bit - update.offset) == level);
                    }))
                    continue;
                cleared[clock].push_back({edge, reset});
                for (std::size_t i = 0; i < processes.size(); ++i)
                    require(hierarchy.baseOf(processClocks[i]) != clock ||
                                covers(processResets[i], reset), makesEdge(edge));
            }
        }
    }

    // Whether the first reset is active whenever the second one is.
    static bool covers(const std::optional<AsyncReset> &reset, const AsyncReset &other) {
        if (!reset || reset->products.empty() != other.products.empty()) return false;
        if (!other.products.empty()) return reset->products == other.products;
        return std::ranges::all_of(other.sources, [&](const BitLevel &source) {
            return std::ranges::contains(reset->sources, source);
        });
    }

    // Without an enable, as behind an inverter, a clock has every edge of its input.
    bool isGated(std::size_t clock) const {
        const auto &gate = model.clocks[clock].gate;
        return gate && !(model.isConstant(gate->enable) &&
                         model.valueAtStart(gate->enable).value_or(0));
    }

    // Find all expressions that read a latch, also through wires. A large design has many gates,
    // and following everything again for each read would take minutes.
    void findLatchReads() {
        const auto count = model.expressions.size();
        readsLatch.assign(count, false);
        if (latches.empty()) return;
        std::vector<std::vector<ExprId>> readers(count);
        std::map<string, std::vector<ExprId>> places;
        for (ExprId id = 0; id < count; ++id) {
            const auto &expr = model.expressions[id];
            if (auto name = std::get_if<string>(&expr.value)) places[*name].push_back(id);
            eachOperand(expr, [&](ExprId operand) { readers[operand].push_back(id); });
        }
        std::multimap<ExprId, string> wires;
        for (const auto &[name, id] : model.definitions)
            wires.emplace(id, name);
        std::vector<ExprId> open;
        auto add = [&](const std::vector<ExprId> &ids) {
            for (auto id : ids)
                if (!readsLatch[id]) {
                    readsLatch[id] = true;
                    open.push_back(id);
                }
        };
        for (const auto &name : latches | std::views::keys)
            add(places[name]);
        while (!open.empty()) {
            const auto id = open.back();
            open.pop_back();
            add(readers[id]);
            const auto [first, last] = wires.equal_range(id);
            for (auto it = first; it != last; ++it)
                add(places[it->second]);
        }
    }

    // At the edges of another clock a latch can be closed and hold an earlier value.
    void checkLatch(ExprId id, const std::vector<std::size_t> &clocks) const {
        if (latches.empty()) return;
        auto agrees = [&](const Transparent &latch, std::size_t clock) {
            return std::ranges::all_of(hierarchy.modesOf(clock), [&](std::size_t mode) {
                return std::ranges::any_of(
                    hierarchy.inMode(latch.clock, mode), [&](std::size_t closing) {
                        return hierarchy.comesFrom(clock, hierarchy.baseOf(closing));
                    });
            });
        };
        // The conditions of the gates have checked their own latches. That of a joined clock also
        // reads those of its other sources, but only at their edges.
        std::set<string> read;
        std::set<ExprId> seen, behind;
        // Expressions can be new since the last search.
        auto isOther = [&](ExprId at) { return at < readsLatch.size() && !readsLatch[at]; };
        auto follow = [&](auto &self, ExprId at) -> void {
            if (isOther(at) || !behind.insert(at).second) return;
            const auto &expr = model.expressions.at(at);
            if (auto name = std::get_if<string>(&expr.value)) {
                if (latches.contains(*name)) read.insert(*name);
                const auto wire = model.definitions.find(*name);
                if (wire != model.definitions.end()) self(self, wire->second);
            }
            eachOperand(expr, [&](ExprId operand) { self(self, operand); });
        };
        auto visit = [&](auto &self, ExprId at) -> void {
            if (isOther(at) || std::ranges::contains(finished | std::views::values, at) ||
                !seen.insert(at).second)
                return;
            const auto &expr = model.expressions.at(at);
            if (std::holds_alternative<string>(expr.value)) follow(follow, at);
            eachOperand(expr, [&](ExprId operand) { self(self, operand); });
        };
        visit(visit, id);
        for (const auto &name : read) {
            const auto latch = latches.find(name);
            Place place(declared.at(name));
            require(!clocks.empty() && std::ranges::all_of(clocks, [&](std::size_t clock) {
                        return agrees(latch->second, clock);
                    }),
                    "expected reads of a latch only at the edges of its clock: " + name);
        }
    }

    void checkLatches() {
        findLatchReads();
        // The processes at later clocks were checked before their expressions changed.
        auto update = [&](const Update &one) {
            if (model.openGates.contains(one.state)) return;
            const auto clock = processClocks.at(one.process);
            if (hierarchy.stepsOf(clock)) return;
            checkLatch(one.guard, {clock});
            checkLatch(one.rhs, {clock});
            if (one.index) checkLatch(one.index->selector, {clock});
        };
        std::ranges::for_each(model.updates, update);
        for (const auto &[name, memory] : model.memories)
            for (const auto &write : memory.writes)
                update(write.update);
        for (std::size_t i = 0; i < model.properties.size(); ++i)
            for (std::size_t j = 0; auto attempt : model.properties[i].attempts()) {
                const auto check = immediates.find({i, j++});
                if (check != immediates.end() && !check->second) continue;
                const auto own = check == immediates.end() ? attempt->clock : *check->second;
                const auto &sources = model.clocks.at(own).sources;
                for (auto *sequence : {&attempt->lhs, &attempt->rhs})
                    for (const auto &term : *sequence)
                        checkLatch(term.test, sources.empty() ? std::vector{own} : sources);
                if (attempt->disable) checkLatch(*attempt->disable, {});
            }
        for (const auto &[position, clock] : endClocks)
            if (const auto &reached = model.endings[position].reached)
                checkLatch(reached->rhs.front().test, {clock});
    }

    // A clock for what counts at every sample.
    std::size_t anyClock() {
        std::vector<std::size_t> edges;
        for (std::size_t i = 0; i < hierarchy.clocks.size(); ++i)
            if (!hierarchy.gates.contains(i)) edges.push_back(i);
        return clockOfProperty(edges);
    }

    // The clock of a property has the edges of all sources that the clock can have. If the
    // property uses both edges, it has all of these.
    std::size_t clockOfProperty(const std::vector<std::size_t> &edges) {
        std::vector<std::size_t> all;
        for (auto edge : edges)
            for (auto one : hierarchy.variantsOf(edge))
                all.push_back(isGated(one) ? one : hierarchy.inputOf(one));
        if (all.size() == 1) return all[0];
        const auto [it, isNew] = joined.try_emplace(all, model.clocks.size());
        if (isNew) {
            const auto &one = hierarchy.clocks[edges[0]];
            Clock result{one.name, one.rising, edges.size() == 1 ? one.other : std::nullopt};
            result.sources = all;
            model.clocks.push_back(std::move(result));
        }
        return it->second;
    }

    void begin(const Statement *process, ExprId guard) {
        frame = {};
        frame.process = process;
        frame.follows = process != nullptr;
        frame.path.guard = guard;
    }

    void write(const string &key, unsigned offset, unsigned width, ExprId guard, ExprId rhs,
               std::optional<BitIndex> index = std::nullopt) {
        require(!wireArrays.contains(key), tooManyWords);
        if (auto it = held.find(key); it != held.end())
            throw std::invalid_argument(it->second.reason);
        if (auto it = registerParts.find(key); it != registerParts.end()) {
            // Combinational logic must not assign any of the bits.
            const Span all{offset, offset + width};
            unsigned count = 0;
            for (const auto &[name, bits] : it->second) {
                if (!bits.overlaps(all)) continue;
                const auto from = std::max(bits.first, all.first);
                const auto to = std::min(bits.last, all.last);
                write(name, from - bits.first, to - from, guard,
                      part(rhs, from - offset, to - from));
                count += to - from;
            }
            if (count == width) return;
        }
        if (auto it = model.free.find(key); it != model.free.end())
            throw std::invalid_argument(onlyUndriven + it->second);
        require(!parts.contains(key),
                "combinational and clocked logic assign the same bits of " + key);
        require((model.states.contains(key) || isLarge(key)) &&
                    !model.definitions.contains(key) && !model.stable.contains(key),
                "assignment to non-state signal");
        auto &drivers = driver.at(key);
        for (unsigned i = offset; i < offset + width; ++i) {
            auto &owner = drivers.at(i);
            if (owner && owner != frame.process) {
                // Only "always" allows a second process.
                require(!exclusive.contains(owner) && !exclusive.contains(frame.process),
                        "multiple drivers for " + key);
                shared.insert(key);
            }
            owner = frame.process;
        }
        model.updates.push_back({key, guard, rhs, offset, index, blockClock, processes.size()});
    }

    // Write one part of a register. Each index gets the bits that it selects, whole selections
    // with one shift and those that stick out of the declared range one by one.
    void write(const string &key, const Part &place, ExprId guard, ExprId value) {
        if (place.condition) guard = both(guard, *place.condition);
        if (!place.moving) {
            write(key, place.offset, place.width, guard, part(value, place.from, place.width));
            return;
        }
        const auto &bits = *place.moving;
        const auto places = bits.touching();
        if (places.empty()) return;
        const int width = static_cast<int>(bits.width), size = static_cast<int>(bits.size);
        const auto wholly = bits.wholly(model);
        const bool single = registerParts.contains(key);
        if (!single && (bits.inside() || !model.isConstant(wholly))) {
            const int first = std::max(places.front(), 0);
            const int end = std::min(places.back() + width, size);
            auto index = bits.index;
            const int origin = static_cast<int>(place.offset);
            index.right += index.ascending ? origin : -origin;
            const auto enabled = bits.inside() ? guard : both(guard, wholly);
            if (width == size)
                write(key, place.offset, place.width, enabled, value);
            else
                write(key, place.offset + static_cast<unsigned>(first),
                      static_cast<unsigned>(end - first), enabled, value, index);
        }
        for (int at : single ? places : bits.partial()) {
            const int first = std::max(at, 0), end = std::min(at + width, size);
            const auto count = static_cast<unsigned>(end - first);
            write(key, place.offset + static_cast<unsigned>(first), count,
                  both(guard, bits.at(model, at)),
                  part(value, static_cast<unsigned>(first - at), count));
        }
    }

    // Record a write to a memory with its indices, in addition to those to its words.
    void follow(const frontend::Words &words, const Destination &dest, ExprId guard,
                ExprId value) {
        if (words.names.empty()) return;
        const auto start = model.updates.size();
        for (const auto &place : dest.parts)
            write(words.names.front(), place, guard, value);
        auto &writes = model.memories[words.access.memory].writes;
        for (auto &update : model.updates | std::views::drop(start)) {
            update.state = words.access.memory;
            writes.push_back({words.access, std::move(update)});
        }
        model.updates.erase(model.updates.begin() + static_cast<std::ptrdiff_t>(start),
                            model.updates.end());
    }

    // The accesses can stand for the words of a memory only if nothing else touches these.
    void keepAccesses() {
        std::map<string, string> owners;
        for (auto &[name, memory] : model.memories) {
            memory.words = {name};
            for (const auto &range : memories.at(name)) {
                memory.ranges.emplace_back(range.lower(), range.upper());
                std::vector<string> next;
                for (const auto &prefix : memory.words)
                    for (int i = range.lower(); i <= range.upper(); ++i)
                        next.push_back(frontend::Words::name(prefix, i));
                memory.words = std::move(next);
            }
            for (const auto &word : memory.words)
                owners.emplace(word, name);
        }
        auto drop = [&](const string &word) {
            if (auto owner = owners.find(word); owner != owners.end())
                model.memories.erase(owner->second);
        };
        // A word without a driver can change at every sample.
        for (const auto &[word, name] : model.free)
            drop(word);
        for (const auto &update : model.updates)
            if (auto owner = owners.find(update.state); owner != owners.end())
                --followed.at(owner->second);
        for (const auto &[name, left] : followed)
            if (left) model.memories.erase(name);
        for (const auto &reset : model.resets) {
            for (const auto &source : reset.sources)
                drop(source.signal);
            for (const auto &update : reset.updates)
                drop(update.state);
        }
        // Such a condition also counts between two samples, with values that no sample shows.
        for (const auto &p : model.properties)
            for (auto attempt : p.attempts())
                if (attempt->disable)
                    for (const auto &state : model.statesOf(*attempt->disable))
                        drop(state);
        // All words start with the same value or with any.
        std::erase_if(model.memories, [&](const auto &item) {
            std::set<std::optional<std::vector<bool>>> values;
            for (const auto &word : item.second.words) {
                std::optional<std::vector<bool>> value;
                if (auto start = model.initial.find(word); start != model.initial.end()) {
                    value = model.constantBits(start->second);
                    if (!value) return true;
                }
                values.insert(std::move(value));
                if (values.size() > 1) return true;
            }
            return false;
        });
    }

    // Every right-hand side sees the registers before the edge. Later assignments override
    // earlier ones only under their guard.
    void nonblocking(const AssignmentExpression &a) {
        require(!sampledBranch, "sampled functions cannot control an assignment");
        const auto guard = frame.path.guard;
        const auto first = model.updates.size();
        const auto parts = targets(a.left());
        std::vector<Destination> places;
        for (const auto &target : parts) {
            Place part(target.expr.sourceRange);
            places.push_back(destination(target.expr));
        }
        const auto rhs = expression(a.right());
        Written written;
        for (std::size_t i = 0; i < parts.size(); ++i) {
            Place target(parts[i].expr.sourceRange);
            const auto &dest = places[i];
            const auto value = valueFor(parts[i], rhs, parts.size() > 1);
            require(model.expressions.at(value).type.width == dest.width,
                    "assignment width mismatch");
            auto put = [&](const string &name, ExprId enabled) {
                if (parts.size() > 1) once(written, name, dest);
                for (const auto &place : dest.parts)
                    write(name, place, enabled, value);
            };
            if (auto array = memoryOf(dest.base); array && isLarge(nameOf(*array))) {
                const auto [access, inside] = largeMemory(dest.base, false);
                require(!resetBranch,
                        "asynchronous reset of a memory with more than 16384 words: " +
                            access.memory);
                const auto start = model.updates.size();
                put(access.memory, inside ? both(guard, *inside) : guard);
                for (auto &update : model.updates | std::views::drop(start))
                    update.word = access.indices;
            } else if (array) {
                auto words = memory(dest.base, false);
                follow(words, dest, guard, value);
                const auto start = model.updates.size();
                for (unsigned j = 0; j < words.names.size(); ++j)
                    put(words.names[j], words.enable(model, guard, j));
                followed[words.access.memory] += model.updates.size() - start;
            } else if (isMemory(dest.base)) {
                eachWord(nameOf(dest.base, true), dest, [&](const string &word, const Part &place) {
                    write(word, place, guard, value);
                });
            } else {
                put(nameOf(dest.base, true), guard);
            }
        }
        checkReset(first);
        delay(a, first);
    }

    // Nothing else is taken to happen until a delay is over, so it only moves the change of a
    // register. The last assignment still wins unless it overtakes an earlier one.
    void delay(const AssignmentExpression &a, std::size_t first) {
        double time = 0;
        if (a.timingControl) {
            const auto &expr = a.timingControl->as<DelayControl>().expr;
            Place place(expr.sourceRange);
            const auto real = constant(expr).convertToReal();
            require(real && real.real() >= 0, "expected a constant delay");
            time = real.real();
        }
        times.insert(time);
        for (const auto &update : model.updates | std::views::drop(first)) {
            const auto &name = update.state;
            auto &before = frame.path.delays;
            const auto last = before.find(name);
            require(last == before.end() || last->second <= time,
                    "an earlier assignment with a longer delay would win: " + name);
            if (time) {
                before.insert_or_assign(name, time);
                delayed.insert(name);
            } else if (!resetBranch) {
                continue;
            }
            auto &all = delays[name];
            all.longest = std::max(all.longest, time);
            if (resetBranch) all.reset = std::min(all.reset, time);
        }
    }

    // After an edge a register that drives a reset changes some time before the reset acts. The
    // assignments of that edge must be over by then, and they must not come at the same time if
    // the register that they change drives another reset.
    void checkDelays(const AsyncReset &reset) const {
        for (const auto &update : reset.updates) {
            const auto &name = update.state;
            const auto found = delays.find(name);
            if (found == delays.end() || !found->second.longest) continue;
            Place place(declared.at(name));
            require(found->second.longest <= found->second.reset,
                    "a reset from a register needs a delay as long as that of other assignments: " +
                        name);
            require(std::ranges::none_of(model.resets,
                                         [&](const AsyncReset &other) {
                                             return std::ranges::any_of(
                                                 other.sources, [&](const BitLevel &source) {
                                                     return source.signal == name;
                                                 });
                                         }),
                    "a register with a delay cannot pass on a reset from a register: " + name);
        }
    }

    // Whether an expression reads nothing but wires with a constant value.
    bool isFixed(ExprId id) const {
        const auto &expr = model.expressions.at(id);
        if (auto name = std::get_if<string>(&expr.value)) {
            const auto it = model.definitions.find(*name);
            return it != model.definitions.end() && isFixed(it->second);
        }
        if (std::holds_alternative<Unknown>(expr.value) ||
            std::holds_alternative<Access>(expr.value) ||
            std::holds_alternative<Early>(expr.value))
            return false;
        bool fixed = true;
        eachOperand(expr, [&](ExprId operand) { fixed = fixed && isFixed(operand); });
        return fixed;
    }

    void checkReset(std::size_t first) const {
        if (!resetBranch) return;
        for (const auto &update : model.updates | std::views::drop(first))
            require(model.isConstant(update.guard) && model.valueAtStart(update.guard) &&
                        isFixed(update.rhs) &&
                        (!update.index || model.isConstant(update.index->selector)),
                    "asynchronous reset values must be constant");
    }

    void lowerClocked(const Statement &body, const Edges &edges, std::size_t clock,
                      ExprId enabled, LateReads &late) {
        const auto gate = model.clocks[clock].gate;
        const int step = hierarchy.stepsOf(clock);
        blockGated = isGated(clock);
        processResets.emplace_back();
        const auto original = std::ranges::find(processes, &body, &Process::body);
        originals.push_back(static_cast<std::size_t>(original - processes.begin()));
        const bool isCopy = original != processes.end();
        // The reset does not depend on the source of the clock.
        if (edges.reset && isCopy) {
            processResets.back() = processResets.at(originals.back());
        } else if (edges.reset) {
            begin(&body, enabled);
            asyncReset(body, *edges.reset);
            if (blockGated || model.hasSeveralClocks())
                for (const auto &update : model.resets.back().updates)
                    waiting.insert(update.state);
            processResets.back() = model.resets.back();
        }
        resetBlock = edges.reset != nullptr;
        blockClock = hierarchy.inputOf(clock);
        const auto updates = model.updates.size(), checks = model.properties.size();
        const auto ends = model.endings.size();
        ran.clear();
        ranBefore.clear();
        std::map<string, std::size_t> writes;
        for (const auto &[name, memory] : model.memories)
            writes.emplace(name, memory.writes.size());
        begin(&body, gate && !step ? gate->enable : enabled);
        if (const auto bit = hierarchy.bitOf(*edges.signal); bit && edges.clocks.size() > 1)
            frame.level = {*bit, hierarchy.clocks[clock].rising};
        copied = isCopy;
        ownChecks = checks;
        execute(body);
        copied = false;
        frame = {};
        resetBlock = false;
        processClocks.push_back(clock);
        if (step) readLate(body, clock, late, updates, checks, writes, ends);
        for (auto i = ends; i < model.endings.size(); ++i) {
            if (!step) endClocks.emplace(i, clock);
            // In a loop a check can come before the call and after it.
            const auto passed = static_cast<std::ptrdiff_t>(ranBefore[i - ends]);
            auto &before = model.endings[i].after;
            before.insert(ran.begin(), ran.begin() + passed);
            for (const auto &id : ran | std::views::drop(passed))
                before.erase(id);
        }
        const auto known = step ? std::nullopt : std::optional(clock);
        for (auto i = checks; i < model.properties.size(); ++i) {
            if (!isCopy) {
                immediates.emplace(std::pair{i, 0}, known);
                continue;
            }
            // Another source or edge of the clock gives the same check once more.
            auto &one = model.properties[i];
            const auto same = std::ranges::find(model.properties, one.id, &Property::id);
            const auto place = static_cast<std::size_t>(same - model.properties.begin());
            immediates.emplace(std::pair{place, same->others.size() + 1}, known);
            same->others.push_back(std::move(one));
        }
        if (!isCopy) return;
        model.properties.erase(model.properties.begin() + static_cast<std::ptrdiff_t>(checks),
                               model.properties.end());
    }

    // Replace what a process at a clock from a register reads by the values at its later edge.
    void readLate(const Statement &body, std::size_t clock, LateReads &late,
                  std::size_t updates, std::size_t checks,
                  std::map<string, std::size_t> &writes, std::size_t ends) {
        const auto gate = model.clocks[clock].gate;
        const int step = hierarchy.stepsOf(clock);
        // The enable describes the present sample, but the process runs a little later.
        Place place(body.sourceRange);
        LateReads::Reader reader{step};
        auto read = [&](ExprId &id) {
            checkLatch(id, {clock});
            id = late.value(reader, id);
        };
        auto word = [&](std::vector<std::variant<int, ExprId>> &indices) {
            for (auto &index : indices)
                if (auto id = std::get_if<ExprId>(&index)) read(*id);
        };
        auto change = [&](Update &update) {
            read(update.guard);
            update.guard = both(gate->enable, update.guard);
            read(update.rhs);
            if (update.index) read(update.index->selector);
            word(update.word);
        };
        std::ranges::for_each(model.updates | std::views::drop(updates), change);
        for (auto &[name, memory] : model.memories)
            for (auto &write : memory.writes | std::views::drop(writes[name])) {
                change(write.update);
                word(write.indices);
            }
        for (auto i = checks; i < model.properties.size(); ++i) {
            auto &check = model.properties[i];
            auto &first = (check.lhs.empty() ? check.rhs : check.lhs).front().test;
            for (auto *sequence : {&check.lhs, &check.rhs})
                for (auto &term : *sequence)
                    read(term.test);
            first = both(gate->enable, first);
        }
        for (auto &ending : model.endings | std::views::drop(ends)) {
            if (!ending.reached) continue;
            auto &test = ending.reached->rhs.front().test;
            read(test);
            test = both(gate->enable, test);
        }
    }

    // Nothing reads what drives the signals that --stable names, so take it out of the model.
    void dropDrivers() {
        if (hierarchy.fixed.empty()) return;
        auto drop = [](auto &table) {
            std::erase_if(table, [](const auto &one) {
                if constexpr (requires { one.state; })
                    return one.state.contains(frontend::Hierarchy::driver);
                else if constexpr (requires { one.first; })
                    return one.first.contains(frontend::Hierarchy::driver);
                else
                    return one.contains(frontend::Hierarchy::driver);
            });
        };
        drop(model.updates);
        for (auto &reset : model.resets)
            drop(reset.updates);
        std::erase_if(model.resets, [](const auto &reset) { return reset.updates.empty(); });
        drop(model.definitions);
        drop(model.states);
        drop(model.initial);
        drop(model.storage);
        drop(model.shapes);
        drop(model.partOf);
        drop(model.blocks);
        drop(model.incomplete);
        drop(model.started);
        drop(undriven);
    }

    // The memory of a word, or the register itself.
    static string storeOf(const string &key) {
        const auto name = key.rfind('.');
        return key.substr(0, key.find('[', name == string::npos ? 0 : name));
    }

    // The name that --free needs: the array if no element of it has a driver.
    string withoutDriver(const string &name) const {
        const auto store = storeOf(name);
        const bool whole = memories.contains(store) && !isLarge(store) &&
                           std::ranges::all_of(wordsOf(store), [&](const string &word) {
                               return undriven.contains(word);
                           });
        return whole ? store : name;
    }

    // Simulation runs the processes of one edge in any order, so either of two can have the last
    // word. Repeat the assignments of the first one if a value says so that is open at every
    // sample. With more processes some orders would be missing.
    void interleave() {
        std::map<string, std::set<std::size_t>> writers;
        for (const auto &update : model.updates)
            writers[storeOf(update.state)].insert(originals.at(update.process));
        std::map<std::pair<std::size_t, std::size_t>, std::set<string>> pairs;
        for (const auto &key : shared) {
            Place place(declared.at(key));
            const auto &both = writers.at(storeOf(key));
            require(both.size() == 2, "more than two processes assign " + key);
            require(std::ranges::none_of(std::views::iota(std::size_t{0}, processes.size()),
                                         [&](std::size_t i) {
                                             return both.contains(originals[i]) &&
                                                    hierarchy.stepsOf(processClocks[i]);
                                         }),
                    "two processes assign " + key + ", one of them at a clock from a register");
            require(!delayed.contains(key), "two processes with delays assign " + key);
            require(std::ranges::none_of(model.resets,
                                         [&](const AsyncReset &reset) {
                                             return std::ranges::contains(reset.updates, key,
                                                                          &Update::state);
                                         }),
                    "two processes with an asynchronous reset assign " + key);
            pairs[{*both.begin(), *both.rbegin()}].insert(storeOf(key));
        }
        // Without a circle of pairs every combination of their orders is possible.
        std::vector<std::size_t> group;
        for (std::size_t i = 0; i < processes.size(); ++i)
            group.push_back(i);
        for (const auto &[pair, names] : pairs) {
            const auto [first, second] = pair;
            const auto from = group[first], to = group[second];
            Place place(processes[second].symbol->location);
            require(from != to, "more than two processes assign " + *names.begin() +
                                    " and other registers in a circle");
            std::ranges::replace(group, from, to);
            const auto last = model.add({1, false}, Unknown{model.outsideReads.size()});
            model.outsideReads.push_back({.memory = {},
                                          .literal = {},
                                          .processes = {nameOf(processes[second]),
                                                        nameOf(processes[first])},
                                          .value = last,
                                          .condition = model.add({1, false}, true),
                                          .firstSample = 0});
            auto again = [&](Update update) {
                update.guard = both(update.guard, last);
                return update;
            };
            const auto count = model.updates.size();
            for (std::size_t i = 0; i < count; ++i)
                if (const auto &update = model.updates[i];
                    originals.at(update.process) == first &&
                    names.contains(storeOf(update.state))) {
                    if (auto it = followed.find(storeOf(update.state)); it != followed.end())
                        ++it->second;
                    model.updates.push_back(again(update));
                }
            for (const auto &name : names)
                if (auto it = model.memories.find(name); it != model.memories.end()) {
                    auto &writes = it->second.writes;
                    const auto size = writes.size();
                    for (std::size_t i = 0; i < size; ++i)
                        if (originals.at(writes[i].update.process) == first) {
                            auto write = writes[i];
                            write.update = again(std::move(write.update));
                            writes.push_back(std::move(write));
                        }
                }
        }
    }

    // Processes of a loop or of several instances have the same place.
    string nameOf(const Process &process) const {
        const auto place = position(process.symbol->location);
        if (std::ranges::none_of(processes, [&](const Process &other) {
                return other.symbol != process.symbol &&
                       position(other.symbol->location) == place;
            }))
            return place;
        const auto scope = hierarchy.scopeOf(*process.symbol);
        return scope.empty() ? place : place + " in " + scope;
    }

    // The reset branch runs at the reset edge as well as at each clock edge.
    // Constant values make the result independent of the order of input changes.
    // Only inputs with one bit can change for a moment between two samples. If that matters for
    // bits of a vector, make each bit of the vector such an input.
    void splitInputs(const std::set<string> &names) {
        for (const auto &name : names) {
            const auto type = model.inputs.at(name);
            if (type.width == 1) continue;
            Model::SplitInput split{type, {}};
            Concat word;
            for (unsigned i = 0; i < type.width; ++i)
                split.bits.push_back(model.bitName(name, i));
            model.inputs.erase(name);
            for (const auto &bit : split.bits | std::views::reverse) {
                word.parts.push_back(model.add({1, false}, bit));
                require(model.inputs.emplace(bit, BitType{1, false}).second,
                        "duplicate input: " + bit);
                declared.emplace(bit, declared.at(name));
            }
            model.definitions.emplace(name, model.add(type, std::move(word)));
            model.splitInputs.emplace(name, std::move(split));
        }
    }

    // A pulse between edges releases the environment from a pending obligation. Without it the
    // search would miss legal input histories, so every input in such a condition has pulses.
    void splitReleases() {
        std::set<string> vectors;
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume && p.disable && p.isDelayed())
                for (const auto &name : model.inputsOfTerms(*p.disable))
                    if (model.inputs.at(name).width > 1) vectors.insert(name);
        if (vectors.empty()) return;
        splitInputs(vectors);
        for (const auto &p : model.properties)
            if (p.kind == Property::Assume && p.disable && p.isDelayed() &&
                !model.mixedTerms(*p.disable).empty())
                p.reject(needsSingleSignals);
    }

    void asyncReset(const Statement &body, const SignalEventControl &event) {
        Place place(event.sourceRange);
        const bool high = event.edge == EdgeKind::PosEdge;
        auto signal = expression(event.expr);
        for (const auto &name : model.wiresOf(signal))
            require(!sharedNets.contains(name),
                    "asynchronous reset cannot come from a net that several drivers share: " +
                        name);
        auto sources = model.levels(signal, high);
        std::optional<ResetFunction> function;
        if (!sources) {
            function.emplace(model, model.products(signal, high));
            sources = function->levels();
        }
        require(!sources->empty() && model.expressions.at(signal).type.width == 1,
                "asynchronous reset must combine bits of inputs and registers with and, or, not "
                "and ?:");
        require(std::ranges::none_of(model.wiresOf(signal),
                                     [&](auto &name) { return model.blocks.contains(name); }),
                "asynchronous reset cannot come from always_comb logic");
        for (const auto &name : model.wiresOf(signal))
            require(!delayed.contains(name),
                    "asynchronous reset cannot come through a net with a delay: " + name);

        auto inner = &body;
        while (true) {
            if (auto block = inner->as_if<BlockStatement>();
                block && block->blockKind == StatementBlockKind::Sequential)
                inner = &block->body;
            else if (auto list = inner->as_if<StatementList>(); list && list->list.size() == 1)
                inner = list->list[0];
            else
                break;
        }
        Place statement(inner->sourceRange);
        auto branch = inner->as_if<ConditionalStatement>();
        require(branch && branch->conditions.size() == 1 && !branch->conditions[0].pattern,
                "expected one if statement on the asynchronous reset");
        const auto test = expression(*branch->conditions[0].expr);
        const auto tested = function ? model.products(test, true) : std::nullopt;
        require(function ? tested && function->equals(*tested)
                         : model.levels(test, true) == sources,
                "the first branch must test the active level of the asynchronous reset");
        // The process can run before a wire that follows its event has the new value.
        const auto settled = model.wiresOf(signal);
        for (const auto &name : model.wiresOf(test))
            require(settled.contains(name), "the first branch can run before " + name +
                                                " follows the asynchronous reset");

        auto updates = std::move(model.updates);
        model.updates.clear();
        resetBranch = true;
        execute(branch->ifTrue);
        resetBranch = false;
        std::swap(updates, model.updates);
        // The branches that a constant condition skips assign nothing.
        std::erase_if(updates, [&](const Update &update) {
            return model.valueAtStart(update.guard) == 0;
        });
        auto &reset = model.resets.emplace_back(std::move(*sources), std::move(updates));
        reset.signal = signal;
        if (function) reset.products = function->possible();
    }

    // A register that is active from its declaration on makes no edge at time zero.
    // A wire behind it makes one or none, depending on the simulator. The initial
    // values of the other registers hide the difference only if no reset changes them.
    void keepsInitialValues(const AsyncReset &reset) {
        std::map<string, std::vector<bool>> words;
        for (const auto &update : reset.updates) {
            auto initial = model.initial.find(update.state);
            if (initial == model.initial.end()) {
                // Until the first edge of its own clock nothing gives the register a value.
                Place place(declared.at(update.state));
                require(!waiting.contains(update.state),
                        clockKind() + "an asynchronous reset that starts active requires "
                                      "an initial value of " + update.state);
                continue;
            }
            auto word = words.try_emplace(update.state,
                                          model.constantBits(initial->second).value()).first;
            auto bits = model.constantBits(update.rhs);
            require(bits && !update.index, "unsupported reset value of " + update.state);
            std::ranges::copy(*bits, word->second.begin() + update.offset);
        }
        for (const auto &[name, word] : words) {
            Place place(declared.at(name));
            require(word == model.constantBits(model.initial.at(name)),
                    "an asynchronous reset that starts active requires equal initial and reset "
                    "values of " + name);
        }
    }

    // A register that drives a reset settles after the edge and may be reset itself.
    void registerResets() {
        auto isRegister = [&](const BitLevel &source) {
            return model.states.contains(source.signal) && !model.stable.contains(source.signal);
        };
        auto drives = [&](const AsyncReset &reset, const BitLevel &source) {
            return std::ranges::any_of(reset.updates, [&](const Update &update) {
                auto width = model.expressions.at(update.rhs).type.width;
                return update.state == source.signal &&
                       (update.index || (update.offset <= source.bit &&
                                         source.bit < update.offset + width));
            });
        };
        for (const auto &reset : model.resets)
            if (std::ranges::any_of(reset.sources, isRegister)) checkDelays(reset);
        // Many processes can have the same reset.
        std::set<BitLevel> once;
        for (auto &reset : model.resets)
            for (const auto &source : reset.sources | std::views::filter(isRegister)) {
                // The process would run twice after one edge, the second time without a reset.
                Place place(declared.at(source.signal));
                require(!once.insert(source).second || model.writtenOnce(source.signal, source),
                        "two assignments at one edge could pulse the asynchronous reset from " +
                            source.signal);
                require(!model.started.contains(source.signal),
                        "the first value of a signal of an asynchronous reset cannot come from a "
                        "C function: " + source.signal);
                auto initial = model.initial.find(source.signal);
                if (reset.products.empty() && initial != model.initial.end() &&
                    model.constantBits(initial->second).value().at(source.bit) == source.level)
                    reset.startsActive = true;
            }
        for (auto &reset : model.resets)
            if (!reset.products.empty())
                reset.startsActive = ResetFunction(model, reset.products).startsActive(model);
        for (const auto &reset : model.resets)
            if (reset.startsActive) keepsInitialValues(reset);

        // Each reset follows those that change its sources.
        auto &resets = model.resets;
        std::map<string, std::set<std::size_t>> writers;
        for (std::size_t i = 0; i < resets.size(); ++i)
            for (const auto &update : resets[i].updates)
                writers[update.state].insert(i);
        std::vector<std::size_t> waits(resets.size());
        std::vector<std::vector<std::size_t>> followers(resets.size());
        std::set<std::size_t> ready;
        for (std::size_t i = 0; i < resets.size(); ++i) {
            std::set<std::size_t> before;
            for (const auto &source : resets[i].sources)
                if (const auto all = writers.find(source.signal); all != writers.end())
                    std::ranges::copy_if(all->second, std::inserter(before, before.end()),
                                         [&](auto other) { return drives(resets[other], source); });
            for (auto other : before)
                followers[other].push_back(i);
            waits[i] = before.size();
            if (before.empty()) ready.insert(i);
        }
        std::vector<AsyncReset> ordered;
        while (!ready.empty()) {
            const auto next = *ready.begin();
            ready.erase(ready.begin());
            ordered.push_back(std::move(resets[next]));
            for (auto other : followers[next])
                if (!--waits[other]) ready.insert(other);
        }
        if (ordered.size() < resets.size()) {
            // Each of the remaining resets has a register among its sources.
            const auto left = std::ranges::find_if(waits, [](auto count) { return count > 0; });
            const auto &sources = resets[static_cast<std::size_t>(left - waits.begin())].sources;
            Place place(declared.at(std::ranges::find_if(sources, isRegister)->signal));
            throw std::invalid_argument(
                "an asynchronous reset cannot depend on a register that it resets");
        }
        model.resets = std::move(ordered);
    }

    // A label is a block around the statement. A named begin/end block is not, even if it has only
    // the assertion.
    static bool labels(const BlockStatement &block) {
        return block.blockSymbol && block.syntax && block.syntax == block.body.syntax;
    }

    // Assertions without a label get a number, one count for each kind in the order of the source.
    // Every instance and every generate block starts at 1, so what stands elsewhere in the design
    // does not change the names.
    void numberChecks() {
        std::map<std::pair<const Scope *, string>, int> counts;
        for (auto member : hierarchy.members) {
            const auto process = member->as_if<ProceduralBlockSymbol>();
            if (!process || process->procedureKind == ProceduralBlockKind::Initial) continue;
            const bool below = requested.checkBelowTop &&
                               process->getParentScope()->getContainingInstance() != top;
            auto number = [&](const Statement &s, AssertionKind kind) {
                if (below && kind == AssertionKind::Assume) childChecks.insert(&s);
                const string name = kind == AssertionKind::Assert     ? "_assert_"
                                    : kind == AssertionKind::Assume ||
                                            kind == AssertionKind::Restrict
                                        ? "_assume_"
                                        : "_cover_";
                const auto count = ++counts[{process->getParentScope(), name}];
                const auto scope = hierarchy.scopeOf(*process);
                numbered.emplace(&s, (scope.empty() ? scope : scope + ".") + name +
                                         std::to_string(count));
            };
            process->getBody().visit(makeVisitor(
                [&](auto &self, const BlockStatement &block) {
                    const auto kind = block.body.kind;
                    if ((kind != StatementKind::ImmediateAssertion &&
                         kind != StatementKind::ConcurrentAssertion) ||
                        !labels(block))
                        self.visitDefault(block);
                    else if (below)
                        childChecks.insert(&block.body);
                },
                [&](auto &, const ImmediateAssertionStatement &a) { number(a, a.assertionKind); },
                [&](auto &, const ConcurrentAssertionStatement &a) {
                    number(a, a.assertionKind);
                }));
        }
    }

    // The name of an assertion in the report.
    string labelOf(const Statement &a, const BlockStatement *label) const {
        if (label) return hierarchy.label(*label->blockSymbol);
        const auto it = numbered.find(&a);
        require(it != numbered.end(), "assertions in a task or a function are not supported");
        return it->second;
    }

    std::pair<Property::Kind, string> propertyInfo(const Statement &a, const BlockStatement *label,
                                                   AssertionKind kind, const Statement *pass,
                                                   const Statement *fail) {
        const bool covers =
            kind == AssertionKind::CoverProperty || kind == AssertionKind::CoverSequence;
        const auto *seen = covers ? pass : fail;
        for (auto action : {pass, fail}) {
            if (!action) continue;
            Place place(action->sourceRange);
            require(reports(*action, action == seen), onlyPrints);
        }
        if (label) {
            const auto name = ident(label->blockSymbol->name);
            require(!name.starts_with("_assert_") && !name.starts_with("_cover_") &&
                        !name.starts_with("_assume_"),
                    "reserved property label");
        }
        const auto id = labelOf(a, label);
        const auto [known, isNew] = labelled.emplace(id, &a);
        require(isNew || (known->second == &a && (copied || sameCheck(id))),
                "duplicate property label");
        if (!label) model.unlabelled.emplace(id, position(a.sourceRange.start()));
        // Change the kind before building the property. This also gives a promoted assume the
        // disable conditions, failure actions and temporal semantics of the same source assert.
        if (kind == AssertionKind::Assume) {
            const bool below = childChecks.contains(&a);
            if (below && requested.keepAssumptions.contains(id)) {
                keptAssumptions.insert(id);
            } else if (below || requested.checkAssumptions.contains(id)) {
                kind = AssertionKind::Assert;
                model.checkedAssumptions.insert(id);
            }
        }
        // An assumption never fails on a legal path.
        if (const auto call = endOf(seen);
            call && (covers || kind == AssertionKind::Assert) &&
            !std::ranges::contains(model.endings, id, &Model::Ending::property)) {
            const auto check = a.as_if<ImmediateAssertionStatement>();
            if (!check || (check->isDeferred && frame.process))
                endsLate.push_back(model.endings.size());
            addEnding(*call, std::nullopt, id);
        }
        switch (kind) {
            case AssertionKind::Assert:
                return {Property::Assert, id};
            case AssertionKind::Assume:
            case AssertionKind::Restrict:
                return {Property::Assume, id};
            case AssertionKind::CoverProperty:
            case AssertionKind::CoverSequence:
                return {Property::Cover, id};
            default:
                throw std::invalid_argument("unsupported property kind");
        }
    }

    // What an earlier pass of a loop has made of the same check in a process.
    Property *sameCheck(const string &id) {
        const auto own = model.properties | std::views::drop(ownChecks);
        const auto it = std::ranges::find(own, id, &Property::id);
        return it == own.end() ? nullptr : &*it;
    }

    // Leave out an assertion or a cover by name or kind. Its text can have anything that
    // slang accepts as long as it only looks at the design. Its clock still counts as one of the
    // design. In a loop the label stands for the check of every pass.
    template <typename T> bool leavesOut(const T &a, const BlockStatement *label) {
        const bool byKind =
            (requested.goals == Property::Cover && a.assertionKind == AssertionKind::Assert) ||
            (requested.goals == Property::Assert &&
             (a.assertionKind == AssertionKind::CoverProperty ||
              a.assertionKind == AssertionKind::CoverSequence));
        if (!byKind && unwanted.empty()) return false;
        const auto id = labelOf(a, label);
        if (!byKind && !unwanted.contains(id)) return false;
        require(a.assertionKind != AssertionKind::Assume &&
                    a.assertionKind != AssertionKind::Restrict,
                "--skip cannot leave out an assumption: " + id);
        Changes changes;
        a.visit(changes);
        require(!changes.found, (byKind ? "--goals" : "--skip") +
                                    string(" cannot leave out what can change the design: ") + id);
        model.skipped.insert(id);
        if (a.syntax) skipped.insert(a.syntax);
        return true;
    }

    void immediate(const ImmediateAssertionStatement &a, const BlockStatement *label) {
        if (leavesOut(a, label)) return;
        const auto outer = std::exchange(current, labelOf(a, label));
        const auto start = (label ? label->sourceRange : a.sourceRange).start();
        const auto guard = frame.path.guard;
        require(!resetBranch, "assertions in an asynchronous reset branch are not supported");
        // A process runs once at an edge, so a deferred assertion has nothing to wait for. In
        // combinational logic only the values count that a sample sees after all have settled.
        if (!frame.process) blockClock = anyClock();
        auto [kind, id] = propertyInfo(a, label, a.assertionKind, a.ifTrue, a.ifFalse);
        auto calls = sampledCalls;
        auto condition = expression(a.cond, true);
        bool sampled = sampledBranch || sampledCalls != calls;
        require(!sampled || frame.process,
                "sampled functions such as $past need a clock, so use a concurrent assertion");
        if (sampled) checkSampled(guard, start);
        // The guard is false at sample 0, so begin one sample earlier and let the
        // check start at sample 1, where $past has a sample to read.
        int from = sampled ? 1 : 0;
        // A skipped check is vacuously satisfied, but a skipped cover is a miss.
        auto lhs = kind == Property::Cover ? Sequence{} : Sequence{{from, guard}};
        auto rhs = Sequence{{0, condition}};
        if (kind == Property::Cover) rhs = {{from, both(guard, condition)}};
        if (auto same = sameCheck(id)) {
            // In a loop the check of each pass counts.
            const auto earlier = same->rhs.front().test;
            if (kind == Property::Cover) {
                require(same->rhs.front().offset == from, onlySomeSampled);
                same->rhs.front().test = either(earlier, rhs.front().test);
            } else {
                auto &reached = same->lhs.front();
                require(reached.offset == from, onlySomeSampled);
                same->rhs.front().test = both(either(negated(reached.test), earlier),
                                              either(negated(guard), condition));
                reached.test = either(reached.test, guard);
            }
        } else {
            model.properties.push_back({kind, id, std::move(lhs), std::move(rhs)});
            model.properties.back().position = position(start);
            model.properties.back().clock = blockClock;
        }
        for (auto test : {guard, condition})
            if (sampled && model.readsBefore(test)) sameCheck(id)->readsBefore = true;
        if (!frame.process) {
            model.settled.insert(id);
        } else if (!a.isDeferred) {
            ran.push_back(id);
            direct.insert(id);
        }
        current = outer;
    }

    // The conditions of one property. Terms can share an expression. It is read once, with the
    // history that it has in all of them.
    struct Conditions {
        std::map<const Expression *, int> history;
        std::map<const Expression *, ExprId> read;
        std::map<std::pair<ExprId, int>, ExprId> earlier;
    };

    // Every attempt has at least "origin" samples before the start of these terms.
    static void collect(Conditions &all, const std::vector<frontend::SequenceTerm> &terms,
                        int origin) {
        for (const auto &term : terms) {
            for (auto e : {term.expression, term.item}) {
                if (!e) continue;
                auto known = all.history.try_emplace(e, origin + term.offset).first;
                known->second = std::min(known->second, origin + term.offset);
            }
            collect(all, term.unless, origin);
        }
    }

    static void collect(Conditions &all, const std::vector<frontend::Clause> &clauses, int origin) {
        for (const auto &clause : clauses) {
            collect(all, clause.before.terms, origin);
            for (const auto &way : clause.ways)
                collect(all, way.terms, origin);
        }
    }

    static void collect(Conditions &all, const frontend::Automaton &sequence) {
        const auto distances = sequence.distances();
        for (std::size_t i = 0; i < distances.size(); ++i)
            collect(all, sequence.states[i].terms, distances[i]);
    }

    // Whether some attempt matches the whole sequence at the current sample. Each state gets a
    // value that depends on the previous sample, in the way of a register.
    ExprId matchesNow(Conditions &all, const frontend::Automaton &sequence, const Property &p) {
        const BitType bit{1, false};
        const auto distances = sequence.distances();
        const auto base = model.definitions.size();
        auto name = [&](std::size_t i) { return "!" + p.id + "!" + std::to_string(base + i); };
        auto any = [&](std::optional<ExprId> &some, ExprId id) {
            some = some ? model.add(bit, Binary{Binary::Or, *some, id}) : id;
        };
        auto calm = [&](ExprId id, bool start) {
            if (!p.disable) return id;
            return both(id, model.add(bit, Calm{*p.disable, p.disableReadsState, start}));
        };
        std::vector<std::optional<ExprId>> before(distances.size());
        for (std::size_t i = 0; i < distances.size(); ++i)
            for (auto next : sequence.states[i].next)
                any(before[next], model.add(bit, Since{model.add(bit, name(i)), 1, 1}));
        std::optional<ExprId> result;
        for (std::size_t i = 0; i < distances.size(); ++i) {
            const auto &state = sequence.states[i];
            std::optional<ExprId> here;
            if (before[i]) here = calm(*before[i], false);
            if (state.first) any(here, calm(model.add(bit, true), true));
            const auto now = both(matched(all, state.terms, 0), here.value());
            // Its conditions can read that many samples back.
            model.definitions.emplace(name(i), model.add(bit, Since{now, 0, distances[i]}));
            if (state.last) any(result, model.add(bit, name(i)));
        }
        return result.value();
    }

    ExprId conditionOf(Conditions &all, const frontend::SequenceTerm &term) {
        if (!term.expression) return negated(matched(all, term.unless, term.offset));
        auto read = [&](const Expression &e) {
            auto known = all.read.find(&e);
            if (known == all.read.end()) {
                frame.check = true;
                known = all.read.emplace(&e, expression(e, all.history.at(&e))).first;
                frame.check = false;
            }
            return known->second;
        };
        const auto id = read(*term.expression);
        Place place(term.expression->sourceRange);
        require(!term.counted || !model.readsUnknown(id),
                "a repetition [->n] or [=n] cannot read with an index that may lie outside the "
                "declared range, or an X literal, or a value that a latch holds, or a net that can "
                "be Z, or a result of a C function");
        if (!term.item) return id;
        return model.add({1, false}, Binary{Binary::Equal, id, read(*term.item)});
    }

    // Whether all terms up to the sample "now" hold, seen from there.
    ExprId matched(Conditions &all, const std::vector<frontend::SequenceTerm> &terms, int now) {
        std::optional<ExprId> result;
        for (const auto &term : terms) {
            if (term.offset > now) break;
            const auto id = past(all, truth(conditionOf(all, term)), now - term.offset);
            result = result ? both(*result, id) : id;
        }
        return result ? *result : model.add({1, false}, true);
    }

    ExprId past(Conditions &all, ExprId id, int count) {
        if (count == 0) return id;
        auto known = all.earlier.find({id, count});
        if (known == all.earlier.end()) {
            const auto next = model.add({1, false}, Unary{Unary::Past, past(all, id, count - 1)});
            known = all.earlier.emplace(std::pair{id, count}, next).first;
        }
        return known->second;
    }

    // Matches from the start of an attempt.
    std::vector<Sequence> sequencesOf(Conditions &all, const frontend::Matches &ways) {
        for (const auto &way : ways)
            collect(all, way.terms, 0);
        std::vector<Sequence> result;
        for (const auto &way : ways) {
            auto &sequence = result.emplace_back();
            for (const auto &term : way.terms)
                sequence.push_back({term.offset, conditionOf(all, term)});
            // The last term is at the end of the match.
            if (sequence.empty() || sequence.back().offset < way.end)
                sequence.push_back({way.end, model.add({1, false}, true)});
        }
        return result;
    }

    // What must hold at which sample. A clause has failed at the first sample at which its
    // condition has matched and each way has broken a term, so at each sample from the end of
    // the condition on some way must have all of its terms so far.
    Sequence checks(Conditions &all, const std::vector<frontend::Clause> &clauses) {
        const BitType bit{1, false};
        Sequence result;
        for (const auto &clause : clauses) {
            if (clause.open) continue;
            const auto &[before, ways] = std::tie(clause.before, clause.ways);
            if (before.end < 0 && ways.size() == 1) {
                for (const auto &term : ways.front().terms)
                    result.push_back({term.offset, conditionOf(all, term)});
                continue;
            }
            std::set<int> samples;
            if (ways.empty()) samples.insert(before.end);
            for (const auto &way : ways)
                for (const auto &term : way.terms)
                    samples.insert(std::max(term.offset, before.end));
            for (int now : samples) {
                if (std::ranges::any_of(ways, [&](const frontend::Match &way) {
                        return way.terms.empty() || way.terms.front().offset > now;
                    }))
                    continue;
                std::optional<ExprId> some;
                if (before.end >= 0) some = negated(matched(all, before.terms, now));
                for (const auto &way : ways) {
                    const auto id = matched(all, way.terms, now);
                    some = some ? model.add(bit, Binary{Binary::Or, *some, id}) : id;
                }
                result.push_back({now, *some});
            }
        }
        if (result.empty()) result.push_back({0, model.add(bit, true)});
        std::ranges::stable_sort(result, {}, &TimedTest::offset);
        return result;
    }

    // A condition of more than one bit holds if some bit is set.
    ExprId truth(ExprId id) {
        if (model.expressions.at(id).type.width == 1) return id;
        return model.add({1, false}, Unary{Unary::ReduceOr, id});
    }

    std::optional<ExprId> disableOf(const Expression &e, bool assumed) {
        Place place(e.sourceRange);
        auto id = expression(e);
        auto constant = std::get_if<bool>(&model.expressions.at(id).value);
        if (constant && !*constant) return std::nullopt;
        // At the last sample the condition would still have its old value.
        auto signals = model.wiresOf(id);
        signals.merge(model.statesOf(id));
        for (const auto &name : signals)
            require(!delayed.contains(name), "disable iff cannot read a signal with a delay: " +
                                                 name);
        for (const auto &name : signals)
            require(!sharedNets.contains(name),
                    "disable iff cannot read a net that several drivers share: " + name);
        // After an edge the address can differ from its sampled value, but the model
        // has one unknown value per read and sample.
        require(!model.readsUnknown(id),
                "disable iff cannot read with an index that may lie outside the declared range, "
                "or an X literal, or a value that a latch holds, or a net that can be Z, or a "
                "result of a C function");
        // Inputs reach the design one at a time. With rst && x a step from
        // (0, 1) to (1, 0) may pass through (1, 1) and cancel, depending on the
        // order. An OR of single-input terms that is false before and after the
        // step stays false in between. Registers must also not take a third value, and a block
        // may write one whenever any of its inputs change. A moment that the search does not
        // see could release an assumption. For an assertion the report tells that it is possible.
        require(!assumed || model.mixedTerms(id).empty(), needsSingleSignals);
        return id;
    }

    // The process that slang makes for a property at module level.
    void property(const ProceduralBlockSymbol &process) {
        const auto &whole = process.getBody();
        Place place(whole.sourceRange);
        const auto label = whole.as_if<BlockStatement>();
        const auto a = (label ? label->body : whole).as_if<ConcurrentAssertionStatement>();
        require(a, "expected a concurrent assertion");
        if (leavesOut(*a, label)) return;
        current = labelOf(*a, label);
        auto [kind, id] = propertyInfo(*a, label, a->assertionKind, a->ifTrue, a->ifFalse);
        auto &scope = *process.getParentScope();
        // A named property may have a clock and a condition of its own.
        const Expression *condition = nullptr;
        std::vector<std::size_t> ticks;
        const frontend::CheckClock clock = [&](const TimingControl &tc) {
            auto next = clockOf(tc);
            Place place(tc.sourceRange);
            require(ticks.empty() || ticks == next, "expected one clock in a property");
            ticks = std::move(next);
        };
        auto body = &a->propertySpec;
        while (true) {
            if (auto c = body->as_if<ClockingAssertionExpr>()) {
                clock(c->clocking);
                body = &c->expr;
            } else if (auto d = body->as_if<DisableIffAssertionExpr>()) {
                require(!condition, "expected one disable condition");
                condition = &d->condition;
                body = &d->expr;
            } else if (auto use = frontend::instance(*body);
                       use && !body->as<SimpleAssertionExpr>().repetition)
                body = &use->body;
            // An attempt starts at each sample, so this asks for the same at all of them.
            else if (auto every = body->as_if<UnaryAssertionExpr>();
                     every && every->op == UnaryAssertionOperator::Always && !every->range &&
                     kind != Property::Cover)
                body = &every->expr;
            else
                break;
        }
        if (ticks.empty()) {
            auto clocking = scope.getCompilation().getDefaultClocking(scope);
            require(clocking, "explicit property clock required");
            clock(clocking->as<ClockingBlockSymbol>().getEvent());
        }
        Property result{kind, id, {}, {}};
        result.clock = clockOfProperty(ticks);
        // An explicit condition replaces the default of the enclosing scope.
        auto disable = condition ? condition : scope.getCompilation().getDefaultDisable(scope);
        std::vector<const ResetEdge *> edges;
        for (auto edge : ticks)
            for (auto one : hierarchy.variantsOf(edge)) {
                auto all = hierarchy.gatesOf(one);
                all.push_back(hierarchy.baseOf(one));
                for (auto source : all)
                    if (auto it = cleared.find(source); it != cleared.end())
                        for (const auto &made : it->second)
                            edges.push_back(&made);
            }
        auto refuse = [&](const ResetEdge &made) {
            throw std::invalid_argument("a reset makes an edge between two samples: " + made.edge);
        };
        if (!disable && !edges.empty()) refuse(*edges.front());
        result.position = position(whole.sourceRange.start());
        Conditions conditions;
        const auto known = model.outsideReads.size();
        const auto read = model.expressions.size();
        std::vector<Sequence> lhs(1), rhs;
        auto negation = body->as_if<UnaryAssertionExpr>();
        auto b = body->as_if<BinaryAssertionExpr>();
        const bool next = b && b->op == BinaryAssertionOperator::NonOverlappedImplication;
        // What has no upper bound: the antecedent of all checks in "rhs", the sequence of a cover,
        // or sequences that must never match.
        std::optional<frontend::Automaton> open;
        int first = 0; // Samples that every attempt has behind it at the end of "open".
        std::vector<frontend::Automaton> never;
        auto addNever = [&](const std::vector<frontend::Clause> &clauses, auto change) {
            for (const auto &clause : clauses)
                if (clause.open) {
                    Place place(clause.place);
                    never.push_back(change(failure(clause)));
                    require(never.back().matches(), "no number of samples can break this "
                                                    "property, so it needs an upper bound");
                    collect(conditions, never.back());
                }
        };
        if (kind == Property::Cover && frontend::isOpen(*body)) {
            open = frontend::openCover(*body, clock);
            collect(conditions, *open);
            rhs.emplace_back();
        } else if (kind == Property::Cover) {
            rhs = sequencesOf(conditions, frontend::cover(*body, clock));
        } else if ((next || (b && b->op == BinaryAssertionOperator::OverlappedImplication)) &&
                   frontend::isOpen(b->left)) {
            open = frontend::openSequence(b->left, clock, next);
            const auto clauses = frontend::property(b->right, clock);
            collect(conditions, *open);
            const auto distances = open->distances();
            first = frontend::maxSamples;
            for (std::size_t i = 0; i < distances.size(); ++i)
                if (open->states[i].last) first = std::min(first, distances[i]);
            collect(conditions, clauses, first + next);
            addNever(clauses, [&](const auto &rest) {
                return frontend::follow(*open, {next, next}, rest);
            });
            rhs = {checks(conditions, clauses)};
            for (auto &check : rhs.front())
                check.offset += next;
        } else if (next || (b && b->op == BinaryAssertionOperator::OverlappedImplication)) {
            const auto ways = frontend::sequence(b->left, clock, next);
            const auto clauses = frontend::property(b->right, clock);
            addNever(clauses, [&](const auto &rest) {
                return frontend::follow(frontend::automaton(ways), {next, next}, rest);
            });
            const auto [first, last] = std::ranges::minmax(
                ways | std::views::transform([](const auto &way) { return way.end; }));
            collect(conditions, clauses, first + next);
            lhs = sequencesOf(conditions, ways);
            auto due = checks(conditions, clauses);
            for (auto &check : due)
                check.offset += next;
            require(last + due.back().offset < frontend::maxSamples,
                    "property spans more than 256 samples");
            rhs = {std::move(due)};
        } else if (negation && negation->op == UnaryAssertionOperator::Not &&
                   frontend::isSequence(negation->expr) && !frontend::isOpen(negation->expr)) {
            lhs = sequencesOf(conditions, frontend::sequence(negation->expr, clock));
            rhs = {{{0, model.add({1, false}, false)}}};
            result.negated = true;
        } else {
            const auto clauses = frontend::property(*body, clock);
            addNever(clauses, std::identity{});
            collect(conditions, clauses, 0);
            rhs = {checks(conditions, clauses)};
        }
        result.lhs = lhs.front();
        result.rhs = rhs.front();
        int duration = open || !never.empty();
        std::vector<Property> others;
        for (const auto &left : lhs)
            for (const auto &right : rhs) {
                others.push_back(result);
                others.back().lhs = left;
                others.back().rhs = right;
                if (!right.empty()) duration = std::max(duration, others.back().duration());
            }
        if (disable) result.disable = disableOf(*disable, kind == Property::Assume && duration > 0);
        result.disableReadsState = result.disable && model.readsState(*result.disable);
        for (auto made : edges)
            if (!isHarmless(*made, *result.disable, read)) refuse(*made);
        if (open) {
            result.open = true;
            (kind == Property::Cover ? result.rhs : result.lhs) =
                Sequence{{first, matchesNow(conditions, *open, result)}};
        }
        for (const auto &sequence : never) {
            others.push_back(result);
            others.back().open = true;
            others.back().lhs.clear();
            others.back().rhs = {{0, negated(matchesNow(conditions, sequence, result))}};
        }
        for (auto &other : others | std::views::drop(1)) {
            other.disable = result.disable;
            other.disableReadsState = result.disableReadsState;
            result.others.push_back(std::move(other));
        }
        result.readsBefore = std::ranges::any_of(
            model.expressions | std::views::drop(read),
            [](const Expr &expr) { return std::holds_alternative<Early>(expr.value); });
        // The earlier edge can be any number of samples back.
        require((!model.hasSeveralClocks() && !model.isGated(result)) ||
                    std::ranges::none_of(model.outsideReads | std::views::drop(known),
                                         [](const auto &read) { return read.firstSample > 0; }),
                clockKind() + "an index with $past must lie in the declared range");
        model.properties.push_back(std::move(result));
    }

    // A block of combinational logic.
    struct Combinational {
        const Statement *body;
        // Only always_comb runs again when a signal changes that a function in it reads.
        bool follows;
        const TimingControl *events = nullptr;
        std::optional<Transparent> latch = std::nullopt;
        // Whether a signal keeps its value on a path that does not assign it.
        bool holds = false;
        // The process if that is all it is for, as in a latch that data opens.
        const ProceduralBlockSymbol *holding = nullptr;
        // The process if its keyword promises that there is no such path.
        const ProceduralBlockSymbol *promise = nullptr;
    };

    // An assignment such as "assign unused = clk_i;" tells other tools that an input is not
    // used, and nothing may use the output of a gate. Such a signal has no value here, so whatever
    // reads it is rejected.
    void ignoreClock(std::vector<Continuous> &assigns, std::map<string, const Expression *> &nets,
                     std::vector<Combinational> &blocks) {
        std::set<string> copies;
        // The signal in held that the last copy leads to, or nothing if that is a clock.
        std::optional<string> source;
        auto follow = [&](const string &name) {
            source.reset();
            if (auto it = behindHeld.find(name); it != behindHeld.end())
                source = it->second;
            else if (held.contains(name))
                source = name;
            return source || copies.contains(name);
        };
        auto isCopy = [&](const Symbol &symbol) {
            const auto &signal = frontend::Hierarchy::signal(symbol);
            if (hierarchy.isFixed(signal)) return false;
            if (hierarchy.isClock(signal)) {
                source.reset();
                return true;
            }
            if ((signal.kind != SymbolKind::Net && signal.kind != SymbolKind::Variable) ||
                isLocal(signal))
                return false;
            return follow(hierarchy.name(signal));
        };
        // Everything behind a register counts as settled two steps later. A signal that such a
        // block assigns without blocking would still change then.
        const bool hasSteps = std::ranges::any_of(hierarchy.gates, [&](const auto &gate) {
            return hierarchy.stepsOf(gate.first) > 0;
        });
        auto isLate = [&](const Statement &body) {
            bool found = false;
            body.visit(makeVisitor([&](auto &self, const AssignmentExpression &a) {
                found = found || a.isNonBlocking();
                self.visitDefault(a);
            }));
            return found;
        };
        auto reads = [&](const Expression *e) {
            bool found = false;
            auto visitor = makeVisitor(
                [&](auto &, const NamedValueExpression &value) {
                    found = found || isCopy(value.symbol);
                },
                [&](auto &, const HierarchicalValueExpression &value) {
                    found = found || isCopy(value.symbol);
                });
            if (e) e->visit(visitor);
            return found;
        };
        auto drop = [&](const string &name) {
            if (copies.insert(name).second && source) behindHeld.emplace(name, *source);
            forget(name);
            nets.erase(name);
        };
        // Return whether the value goes to a signal that has no value. A signal has none either if
        // it takes one of its bits from here.
        auto passesTo = [&](const Expression &left, bool copied) {
            const auto &root = rootOf(left);
            const auto word = memoryOf(root);
            auto to = (word ? *word : root).as_if<NamedValueExpression>();
            if (!to || isLocal(to->symbol)) return false;
            const auto name = nameOf(*to, true);
            if (copied && isMemory(*to)) becomeWire(name);
            if (!copies.contains(name) && !(copied && model.states.contains(name))) return false;
            if (!copied) follow(name);
            drop(name);
            return true;
        };
        auto passes = [&](const Expression &left, bool copied) {
            if (!copied && copies.empty()) return false;
            if (!left.as_if<ConcatenationExpression>()) return passesTo(left, copied);
            // Without one of its parts the assignment gives no value to the others either.
            const auto parts = targets(left);
            if (std::ranges::none_of(parts, [&](auto &one) { return passesTo(one.expr, copied); }))
                return false;
            for (const auto &one : parts)
                passesTo(one.expr, true);
            return true;
        };
        // A block with a single assignment is the same as a continuous one here.
        auto single = [](const Statement &body) {
            auto inner = &body;
            while (auto block = inner->as_if<BlockStatement>()) {
                if (block->blockKind != StatementBlockKind::Sequential) break;
                inner = &block->body;
            }
            auto statement = inner->as_if<ExpressionStatement>();
            auto a = statement ? statement->expr.as_if<AssignmentExpression>() : nullptr;
            return a && !a->isCompound() && !a->timingControl ? a : nullptr;
        };
        // A copy can pass through several signals in any order.
        auto known = [&] { return copies.size() + held.size(); };
        for (auto before = known() + 1; before != known();) {
            before = known();
            for (const auto &[name, init] : std::map(nets))
                if (reads(init)) drop(name);
            std::vector<Continuous> others;
            for (const auto &one : assigns)
                if (!passes(one.assignment.left(), reads(&one.assignment.right())))
                    others.push_back(one);
            assigns.swap(others);
            std::erase_if(hierarchy.connections, [&](const auto &one) {
                return passes(one.second->left(), isCopy(*one.first));
            });
            std::erase_if(hierarchy.inouts, [&](const auto &one) {
                return passes(one.second->left(), isCopy(*one.first));
            });
            std::erase_if(hierarchy.childInputs, [&](const auto &one) {
                if (!reads(one.second)) return false;
                drop(hierarchy.name(*one.first));
                return true;
            });
            std::erase_if(blocks, [&](const Combinational &one) {
                if (!one.holding) {
                    auto a = single(*one.body);
                    return a && passes(a->left(), reads(&a->right()));
                }
                if (hasSteps && isLate(*one.body)) {
                    hold(*one.holding, "with a clock from a register, expected blocking "
                                       "assignments in a latch that data opens");
                    return true;
                }
                bool copied = false;
                eachRead(*one.body, [&](const Expression &e) { copied = copied || reads(&e); });
                if (copied) hold(*one.holding);
                return copied;
            });
        }
    }

    void read(const InstanceBodySymbol &body) {
        top = &body;
        hierarchy.read(body);
        model.clocks = hierarchy.clocks;
        for (const auto &[name, port] : hierarchy.interfaces) {
            auto &interface = model.interfaces[name];
            interface = {ident(port->interfaceDef->name), ident(port->modport), {}};
            const auto ranges = port->getDeclaredRange().value();
            for (const auto &range : ranges)
                interface.ranges.emplace_back(range.left, range.right);
        }
        // The conditions follow once the latches have values.
        for (const auto &[clock, gate] : hierarchy.gates)
            model.clocks[clock].gate = {hierarchy.inputOf(clock), model.add({1, false}, true)};
        for (auto &clock : model.clocks)
            if (!clock.gate) clock.now = model.add({1, false}, true);
        for (const auto &[name, period] : model.periods)
            require(std::ranges::any_of(model.clocks, [&](const auto &clock) {
                        return clock.isInput() && clock.name == name;
                    }),
                    "--period expects an input that is a clock of the design, not " + name);
        require(model.periods.size() != 1, "--period needs the periods of at least two clocks");
        std::vector<const Statement *> initials;
        std::vector<Combinational> comb;
        std::vector<std::pair<Process, Edges>> clocked;
        std::vector<Continuous> assigns;
        std::map<string, const Expression *> nets;
        std::vector<const ProceduralBlockSymbol *> properties;
        numberChecks();
        for (auto member : hierarchy.members) {
            const auto &s = *member;
            Place place(s.location);
            // The type is checked where a signal uses it. slang resolves imported names.
            // Functions, sequences and properties are read where they are used.
            if (s.kind == SymbolKind::TypeAlias || s.kind == SymbolKind::ExplicitImport ||
                s.kind == SymbolKind::WildcardImport || s.kind == SymbolKind::Subroutine ||
                s.kind == SymbolKind::Sequence || s.kind == SymbolKind::Property ||
                s.kind == SymbolKind::TypeParameter || s.kind == SymbolKind::ElabSystemTask ||
                s.kind == SymbolKind::EmptyMember)
                continue;
            // The clock is checked where a property takes it from the block. The signals in it
            // have no value here, so whatever reads or drives them is rejected.
            if (s.kind == SymbolKind::ClockingBlock) continue;
            if (auto item = s.as_if<TransparentMemberSymbol>()) {
                require(item->wrapped.kind == SymbolKind::EnumValue, "expected an enum item");
                continue;
            }
            if (s.kind == SymbolKind::EnumValue) continue;
            if (auto param = s.as_if<ParameterSymbol>()) {
                // Others, such as the name of a file, are rejected where an expression uses them.
                if (!param->getType().isIntegral() && !param->getType().isUnpackedArray()) continue;
                typeOf(param->getType());
                const auto &value = param->getValue();
                require((value.isInteger() && (!value.hasUnknown() || namesX(s))) ||
                            value.isUnpacked(),
                        "expected a known integral parameter");
                continue;
            }
            if (s.kind == SymbolKind::Net || s.kind == SymbolKind::Variable) {
                auto &v = s.as<ValueSymbol>();
                if (hierarchy.isClock(s)) {
                    require(!hierarchy.inputs.contains(&s) || !v.getInitializer(),
                            "input initializer");
                    continue;
                }
                if (hierarchy.isFixed(s)) {
                    const auto path = hierarchy.path(s);
                    model.states.emplace(path, typeOf(v.getType()));
                    model.stable.insert(path);
                    model.fixed.insert(path);
                    shape(path, dimensionsOf(v.getType()));
                    declared.emplace(path, s.location);
                    origins.emplace(path, &v);
                }
                if (!hierarchy.childOutputs.contains(&s)) origins.emplace(hierarchy.name(s), &v);
                auto array = v.getType().getCanonicalType().as_if<FixedSizeUnpackedArrayType>();
                // An output of a child has the name of the signal that it is connected to.
                const bool isFree = wanted.contains(hierarchy.name(s)) &&
                                    !hierarchy.childOutputs.contains(&s);
                if (isFree) {
                    Place place(s.location);
                    require(!v.getInitializer() && !hierarchy.inputs.contains(&s) &&
                                !hierarchy.childInputs.contains(&s),
                            onlyUndriven + hierarchy.name(s));
                    if (array) {
                        require(s.kind == SymbolKind::Variable && declareMemory(v, true, true),
                                "--free allows at most 256 words in an array: " +
                                    hierarchy.name(s));
                        continue;
                    }
                }
                if (array && hierarchy.inputs.contains(&s)) {
                    require(!v.getInitializer(), "input initializer");
                    require(declareMemory(v, true), "at most 256 words in an input");
                    continue;
                }
                if (array && s.kind == SymbolKind::Variable &&
                    !hierarchy.childInputs.contains(&s) && !hierarchy.childOutputs.contains(&s)) {
                    if (declareMemory(v)) continue;
                    // Only combinational logic can use more words.
                    require(!hierarchy.firstValueOf(v), tooManyWords);
                    wireArrays.insert(hierarchy.name(s));
                }
                auto type = typeOf(v.getType());
                auto n = hierarchy.name(s);
                declared.emplace(n, s.location);
                shape(n, dimensionsOf(v.getType()));
                if (hierarchy.childOutputs.contains(&s)) {
                    auto net = s.as_if<NetSymbol>();
                    require(!hierarchy.firstValueOf(v) &&
                                (!net || frontend::Nets::isWire(s)),
                            "invalid child output destination");
                    if (net && net->getDelay()) delayed.insert(n);
                    continue;
                }
                if (hierarchy.childInputs.contains(&s)) {
                    require(!v.getInitializer(), "child input initializer");
                    model.states.emplace(n, type);
                    continue;
                }
                if (hierarchy.inputs.contains(&s)) {
                    require(!v.getInitializer(), "input initializer");
                    if (hierarchy.outside.contains(&s))
                        model.inouts.emplace(n, Model::Inout{type, n, std::nullopt});
                    if (hierarchy.stable.contains(&s)) model.stable.insert(n);
                    (model.stable.contains(n) ? model.states : model.inputs).emplace(n, type);
                    continue;
                }
                // Classify derived values after collecting all drivers, independent of
                // the declaration order of nets, assignments and clocked processes.
                if (isFree) {
                    model.inputs.emplace(n, type);
                    model.free.emplace(n, n);
                    if (auto path = hierarchy.path(s); path != n) model.storage.emplace(n, path);
                } else {
                    model.states.emplace(n, type);
                }
                if (auto net = s.as_if<NetSymbol>()) {
                    require(frontend::Nets::isWire(s), "expected a simple wire: " + n);
                    if (hierarchy.outside.contains(&s))
                        model.inouts.emplace(n, Model::Inout{type, {}, std::nullopt});
                    if (net->getDelay()) delayed.insert(n);
                    if (!isFree) nets.emplace(n, net->getInitializer());
                    continue;
                }
                if (isFree) continue;
                driver[n].resize(type.width);
                if (auto path = hierarchy.path(s); path != n) model.storage.emplace(n, path);
                if (v.getType().isFourState()) fourState.insert(n);
                if (auto init = hierarchy.firstValueOf(v)) {
                    Results results;
                    if (fourState.contains(n) && dependsOnX(*init) &&
                        isAny(expression(*init), results))
                        continue;
                    const string reason = "constant initializer required";
                    if (callsC(*init)) {
                        const auto start = expression(*init);
                        require(isAny(start, results) && (!canBeX(start) || fourState.contains(n)),
                                "a C function has to give the whole first value of " + n);
                        startOfC.insert(n);
                        startWith(n, start);
                        continue;
                    }
                    if (!constant(*init).isInteger() && !dependsOnX(*init) && !hasCalls(*init)) {
                        // Nobody knows the value, but that matters only if something reads it.
                        held.emplace(n, Held{init->sourceRange, reason});
                        model.states.erase(n);
                        model.storage.erase(n);
                        driver.erase(n);
                        continue;
                    }
                    model.initial.emplace(n, fold(*init, type, reason));
                }
                continue;
            }
            if (auto a = s.as_if<ContinuousAssignSymbol>()) {
                assigns.push_back(assignmentOf(*a));
                if (hierarchy.drivesClocks(assigns.back().assignment.left()))
                    assigns.pop_back();
                else if (a->getDelay())
                    for (const auto &target : targets(assigns.back().assignment.left()))
                        delayed.insert(nameOf(rootOf(target.expr), true));
                continue;
            }
            auto p = s.as_if<ProceduralBlockSymbol>();
            require(p, "unsupported module member: " + string(s.name));
            auto &b = p->getBody();
            if (p->procedureKind == ProceduralBlockKind::AlwaysComb) {
                const auto latch = frontend::latchOf(*p);
                const auto open = latch ? transparent(*latch) : std::nullopt;
                comb.emplace_back(&b, true, nullptr, open, !open, latch && !open ? p : nullptr, p);
            } else if (p->procedureKind == ProceduralBlockKind::Initial) {
                initials.push_back(&b);
            } else if (p->procedureKind == ProceduralBlockKind::Final) {
                checkFinal(b);
            } else if (p->procedureKind == ProceduralBlockKind::AlwaysLatch) {
                const auto latch = frontend::latchOf(*p);
                if (auto open = latch ? transparent(*latch) : std::nullopt)
                    comb.emplace_back(&b, true, nullptr, open);
                else
                    comb.emplace_back(&b, true, nullptr, std::nullopt, true, p);
            } else if (auto st = b.as_if<TimedStatement>()) {
                if (p->procedureKind == ProceduralBlockKind::Always &&
                    isCombinational(st->timing)) {
                    const auto latch = frontend::latchOf(*p);
                    const auto open = latch ? transparent(*latch) : std::nullopt;
                    comb.emplace_back(&st->stmt, false, &st->timing, open, !open,
                                      latch && !open ? p : nullptr);
                    continue;
                }
                require(p->procedureKind == ProceduralBlockKind::AlwaysFF ||
                            p->procedureKind == ProceduralBlockKind::Always,
                        "expected always_ff or always");
                clocked.emplace_back(Process{&st->stmt, p}, edgesOf(st->timing));
                if (p->procedureKind == ProceduralBlockKind::AlwaysFF)
                    exclusive.insert(&st->stmt);
            } else if (b.kind == StatementKind::Block ||
                       b.kind == StatementKind::ConcurrentAssertion) {
                require(p->isFromAssertion, "only module-level concurrent properties");
                properties.push_back(p);
            } else
                throw std::invalid_argument("clocked RTL or SVA required");
        }

        ignoreClock(assigns, nets, comb);
        std::vector<const ImmediateAssertionStatement *> late;
        for (auto body : initials) {
            const auto checks = lateChecks(*body);
            late.insert(late.end(), checks.begin(), checks.end());
            if (checks.empty()) initialize(*body);
        }
        // On some paths such a register has another first value. Without one it can be anything.
        for (const auto &[name, range] : uncertainStarts) {
            Place place(range);
            require(isLarge(name) ? !model.large.at(name).initial : !hasFirstValue(name),
                    "an initial block must assign on every path or on none: " + name);
        }

        // Resolve every expression after collecting declarations, even on unreachable paths.
        std::vector<Driver> driven;
        auto record = [&](slang::SourceRange range, auto claims) {
            drives.clear();
            claims();
            driven.push_back({std::move(drives), range.start()});
        };
        for (auto [symbol, assignment] : hierarchy.connections)
            assigns.push_back({*assignment, symbol});
        for (const auto &[process, edges] : clocked)
            findAssigned(*process.body, clockedSignals);
        for (const auto &one : assigns)
            record(one.assignment.sourceRange, [&] { claimNets(one.assignment.left()); });
        dropRepeated(assigns, driven);
        for (const auto &one : comb) {
            record(one.body->sourceRange, [&] { outputs(*one.body, false); });
            auto written = std::move(driven.back().drives);
            driven.pop_back();
            record(one.body->sourceRange, [&] { outputs(*one.body, true); });
            driven.back().written = std::move(written);
            later.merge(assignedLater(*one.body));
        }
        iterations = 0;
        for (auto &[name, init] : nets)
            if (init) {
                std::vector<bool> all(model.states.at(name).width, true);
                if (hierarchy.nets.isShared(*origins.at(name))) {
                    contested[name] = std::exchange(sharedBits[name], std::move(all));
                    contested[name].resize(model.states.at(name).width);
                } else {
                    driven.push_back({{{name, std::move(all)}}, declared.at(name)});
                }
            }
        // Something outside drives all bits of a port of the top.
        for (const auto &[name, port] : model.inouts)
            if (nets.contains(name))
                for (auto bits : {&sharedBits, &contested})
                    (*bits)[name].assign(port.type.width, true);
        for (const auto &[name, bits] : sharedBits) {
            sharedNets.insert(name);
            driven.push_back({{{name, bits}}, declared.at(name)});
        }
        giveRest(driven);
        split(driven);
        for (auto &[symbol, rhs] : hierarchy.childInputs)
            connect(hierarchy.name(*symbol), *rhs, *symbol);
        for (auto &[name, init] : nets)
            if (init) connect(name, *init, *origins.at(name));
        for (std::size_t i = 0; i < assigns.size(); ++i)
            continuous(assigns[i], driven[i].drives);
        shareNets();
        for (std::size_t i = 0; i < comb.size(); ++i) {
            const auto &own = driven[assigns.size() + i].drives;
            const auto known = callsOfC.size();
            if (!comb[i].latch) {
                lowerCombinational(*comb[i].body, comb[i].follows, own, comb[i].holds,
                                   comb[i].promise);
            } else {
                lowerLatch(*comb[i].latch, comb[i].follows, own);
                for (const auto &name : own | std::views::keys)
                    if (comb[i].promise) breaksPromise(name, *comb[i].promise);
            }
            if (comb[i].events) coversReads(*comb[i].events, *comb[i].body, own);
            for (const auto &[name, bits] : own)
                if (parts.contains(name))
                    runs(bits, [&](unsigned offset, unsigned width) {
                        model.blocks.emplace(partName(name, offset, width), i);
                    });
                else
                    model.blocks.emplace(name, i);
            model.triggers.push_back(triggers(*comb[i].body, own));
            // The clock of a latch only starts it for the calls while the latch is open.
            noteStarts(known, comb[i].latch ? *comb[i].latch->body : *comb[i].body, own);
            Place place(comb[i].body->sourceRange);
            require(!model.triggers.back().empty() || !callsC(*comb[i].body),
                    "a block that reads no signal runs only once, so call the C function in an "
                    "initial block");
        }
        for (std::size_t i = 0; i < comb.size(); ++i)
            if (comb[i].events)
                starts(*comb[i].events, *comb[i].body, driven[assigns.size() + i].drives);
        for (auto &[name, init] : nets) {
            Place place(declared.at(name));
            if (!model.definitions.contains(name) && !parts.contains(name) &&
                !model.started.contains(name))
                undriven.insert(name);
        }
        for (auto &[name, id] : model.definitions)
            driver.erase(name);
        for (auto &[name, bits] : parts)
            driver.erase(name);
        splitCycles();
        checkCalls();
        findLatchReads();
        for (const auto &[name, latch] : latches)
            checkLatch(model.definitions.at(name), hierarchy.variantsOf(latch.clock));
        std::vector<LateReads> reads;
        for (std::size_t mode = 0; mode < hierarchy.modeCount; ++mode) {
            auto &late = reads.emplace_back(model, recomputed, later, sharedNets);
            for (const auto &[name, latch] : latches) {
                const auto closing = hierarchy.inMode(latch.clock, mode);
                Place place(declared.at(name));
                require(closing.size() < 2 || std::ranges::none_of(closing, [&](auto clock) {
                            return hierarchy.stepsOf(clock);
                        }), "the clock of a latch has several sources, one of them behind a "
                            "register: " + name);
                if (!closing.empty())
                    late.close(name, hierarchy.stepsOf(closing[0]), latch.direct);
            }
        }
        enableGates(reads, 0);

        auto enabled = model.add({1, false}, true);
        for (const auto &[process, edges] : clocked)
            if (edges.reset) splitInputs(model.inputsOf(expression(edges.reset->expr)));
        // A process at a clock from a register needs to know how the register changes.
        int last = 0;
        for (const auto &[clock, gate] : hierarchy.gates)
            last = std::max(last, hierarchy.stepsOf(clock));
        for (int step = 0; step <= last; ++step) {
            if (step) enableGates(reads, step);
            for (const auto &[process, edges] : clocked) {
                std::vector<std::size_t> all;
                for (auto edge : edges.clocks)
                    std::ranges::copy(hierarchy.variantsOf(edge), std::back_inserter(all));
                for (auto clock : all) {
                    if (hierarchy.stepsOf(clock) != step || hierarchy.isNever(clock)) continue;
                    const auto modes = hierarchy.modesOf(clock);
                    lowerClocked(*process.body, edges, clock, enabled,
                                 reads.at(*modes.begin()));
                    processes.push_back(process);
                    for (std::size_t mode = 0; mode < reads.size(); ++mode)
                        reads[mode].add(modes.contains(mode) ? std::optional(step) : std::nullopt);
                }
            }
        }
        std::vector<std::pair<ExprId, ExprId>> copies;
        for (const auto &late : reads)
            copies.insert(copies.end(), late.copies.begin(), late.copies.end());
        for (const auto &[original, copy] : copies) {
            // A copy has the same operator, but other operands.
            const auto one = std::ranges::find(comparisons, original, &Compared::result);
            if (one == comparisons.end()) continue;
            auto other = *one;
            const auto &value = std::get<Binary>(model.expressions.at(copy).value);
            other.result = copy;
            other.left = value.left;
            other.right = value.right;
            comparisons.push_back(std::move(other));
        }
        interleave();
        checkEnables();
        checkStates();
        registerResets();
        rememberGates();
        for (const auto &[guard, location, property] : sampledGuards) {
            Place place(location);
            current = property;
            require(model.valueAtStart(guard) == 0,
                    "sampled functions require a guard that is false at sample 0");
        }
        current.clear();
        // Simulation leaves the final value in the variable. The model has no such value.
        for (const auto &name : loopVariables) {
            Place place(declared.at(name));
            require(!model.definitions.contains(name) &&
                        std::ranges::none_of(driver.at(name), [](auto owner) { return owner; }),
                    "assignment to a loop variable: " + name);
            driver.erase(name);
            model.states.erase(name);
            model.storage.erase(name);
        }
        for (const auto &[name, drivers] : driver) {
            Place place(declared.at(name));
            // An excluded statement would assign it. It stays a register that never changes.
            const bool isIdle =
                std::ranges::any_of(neverAssigned, [&](const string &signal) {
                    return name == signal || isIn(name, signal);
                });
            if (std::ranges::none_of(drivers, [](auto owner) { return owner; })) {
                // Without another assignment the first value stays, as in a table.
                const auto large = model.large.find(name);
                if (isIdle || model.started.contains(name)) continue;
                if (auto first = model.initial.find(name); first != model.initial.end()) {
                    // The resets already have this variable as a register.
                    for (const auto &reset : model.resets)
                        require(!std::ranges::contains(reset.sources, name, &BitLevel::signal),
                                "expected an assignment to a signal of an asynchronous reset: " +
                                    name);
                    tables.insert(*first);
                }
                else if (large == model.large.end() || !large->second.initial)
                    undriven.insert(name);
                continue;
            }
            // A bit that nothing assigns keeps its first value.
            for (auto owner : drivers)
                require(owner || isIdle || hasFirstValue(name),
                        "undriven state bit: " + name);
            auto start = initialized.find(name);
            if (start == initialized.end()) continue;
            Place block(start->second);
            require(std::ranges::none_of(drivers,
                                         [&](auto owner) { return exclusive.contains(owner); }),
                    "an always_ff block must be the only one that assigns " + name +
                        "; use an initializer");
        }
        for (const auto &[name, value] : tables) {
            model.definitions.emplace(name, value);
            model.initial.erase(name);
        }
        for (auto block : properties) {
            property(*block);
            current.clear();
        }
        for (auto position : endsLate)
            model.endings[position].after = direct;
        // Combinational logic has settled before the edge. A call there can come before
        // anything at the same sample, and also right after the assignments of the registers.
        for (auto &ending : model.endings) {
            const bool isSettled = model.settled.contains(ending.property);
            auto &before = isSettled ? ending.afterEdge.emplace(direct) : ending.after;
            before.insert(model.settled.begin(), model.settled.end());
        }
        for (auto check : late)
            lateCheck(*check);
        for (const auto &name : wanted) {
            require(std::ranges::contains(model.free | std::views::values, name),
                    onlyUndriven + name + openIn(name));
        }
        for (const auto &label : unwanted)
            require(model.skipped.contains(label),
                    "--skip expects the label of an assertion or a cover, not " + label);
        for (const auto &label : requested.checkAssumptions)
            require(model.checkedAssumptions.contains(label),
                    "--check-assumption expects an assume label, not " + label);
        for (const auto &label : requested.keepAssumptions)
            require(keptAssumptions.contains(label),
                    "--keep-assumption expects an assume label below the top, not " + label);
        splitReleases();
        dropDrivers();
        const auto needed = model.needed();
        // Tell which property to leave out if that would help.
        auto reader = [&](ExprId id) {
            const auto label = model.onlyNeededBy(id);
            return label.empty() ? label : ", needed by property " + label;
        };
        std::vector<ExprId> signals;
        for (const auto &reset : model.resets)
            signals.push_back(reset.signal);
        const auto inReset = model.readBy(signals);
        std::vector<Comparison> open;
        // The same with those that nothing needs.
        std::vector<ExprId> doubtful;
        const Compared *first = nullptr, *resetting = nullptr;
        for (auto &one : comparisons) {
            if (!needed.at(one.result) && model.inouts.empty()) continue;
            Place place(one.range);
            if (!uncertain().reason(one.left) && !uncertain().reason(one.right)) continue;
            doubtful.push_back(one.result);
            if (!needed.at(one.result)) continue;
            one.place = position(one.range.start());
            open.push_back(one);
            if (!first) first = &one;
            // The levels that make a reset active were found as if === were ==.
            if (inReset.at(one.result)) resetting = &one;
        }
        if (resetting) first = resetting;
        if (first && (resetting || use == Use::Candidate || !followX(model, open))) {
            Place place(first->range);
            const auto why = uncertain().reason(first->left);
            throw std::invalid_argument(
                "the result of " + string(first->name) + " depends on an X: " +
                *(why ? why : uncertain().reason(first->right)) +
                (first->property.empty() ? reader(first->result)
                                         : ", in property " + first->property));
        }
        std::vector<ExprId> gaps;
        for (ExprId id = 0; id < model.expressions.size(); ++id) {
            const auto &expr = model.expressions[id];
            const auto access = std::get_if<Access>(&expr.value);
            if (auto name = access ? &access->memory : std::get_if<string>(&expr.value)) {
                const auto found = declared.find(*name);
                if (found == declared.end()) continue;
                Place place(found->second);
                require(!loopVariables.contains(*name), "loop variable read outside: " + *name);
                if (id >= needed.size() || !needed[id] || !undriven.contains(*name)) continue;
                // The flags of followX belong to whole vectors.
                if (access || !open.empty())
                    throw std::invalid_argument("undriven signal: " + withoutDriver(*name) +
                                                reader(id));
                gaps.push_back(id);
            }
        }
        if (auto bits = model.neededBits(gaps); !bits.empty()) {
            auto nameAt = [&](ExprId id) { return std::get<string>(model.expressions[id].value); };
            const auto name = nameAt(bits.front());
            std::erase_if(bits, [&](ExprId id) { return nameAt(id) != name; });
            const auto label = model.onlyNeededBits(bits);
            Place place(declared.at(name));
            throw std::invalid_argument("undriven signal: " + withoutDriver(name) +
                                        (label.empty() ? label : ", needed by property " + label));
        }
        // No bit of the others gets to a register, a clock or a property. Any value will do.
        for (auto id : gaps) {
            const auto name = std::get<string>(model.expressions[id].value);
            const auto type = model.expressions[id].type;
            model.definitions.emplace(name, type.width == 1 ? model.add(type, false)
                                                            : model.add(type, Literal{"0"}));
        }
        // Leave out a port that nothing reads if nothing can tell which bits the design drives.
        std::set<string> used;
        for (ExprId id = 0; id < needed.size(); ++id)
            if (auto name = std::get_if<string>(&model.expressions[id].value); name && needed[id])
                used.insert(*name);
        std::erase_if(model.inouts, [&](const auto &port) {
            if (!port.second.driven || used.contains(port.second.outside)) return false;
            const auto reads = model.readBy({*port.second.driven});
            bool known = std::ranges::none_of(doubtful, [&](ExprId id) { return reads.at(id); });
            for (ExprId id = 0; known && id < reads.size(); ++id)
                if (auto name = std::get_if<string>(&model.expressions[id].value);
                    name && reads[id])
                    known = !undriven.contains(*name);
            if (!known) model.inputs.erase(port.second.outside);
            return !known;
        });
        for (const auto &name : undriven) {
            model.large.erase(name);
            model.states.erase(name);
            model.storage.erase(name);
            model.initial.erase(name);
        }
        require(std::ranges::any_of(model.properties,
                                    [](const Property &p) { return p.kind != Property::Assume; }),
                "no assertions or cover goals");
        for (auto &[name, id] : model.definitions) {
            model.states.erase(name);
            // The report has a vector whose bits are inputs under its own name.
            if (!model.splitInputs.contains(name)) model.storage.erase(name);
        }
        checkLatches();
        for (const auto &p : model.properties)
            for (auto attempt : p.attempts())
                if (attempt->disable)
                    for (const auto &state : model.statesOf(*attempt->disable))
                        require(!isLarge(state),
                                "a disable condition cannot read a memory with more than 16384 "
                                "words: " + state);
        keepAccesses();
        noteCalls(body);
        model.ignoresDelays = !delayed.empty();
    }
};
// The stack of the main thread would only allow a small part of this.
constexpr std::uint32_t deepestNesting = 20'000;
} // namespace

Model readDesign(const std::string &top, const std::string &source, const Choices &choices,
                 Use use) {
    Reader reader(choices);
    reader.unwanted.insert(choices.skipped.begin(), choices.skipped.end());
    for (const auto &name : choices.stable)
        require(!std::ranges::contains(choices.free, name),
                "--stable gives a signal without a driver any value as well, so leave out --free " +
                    name);
    reader.wanted.insert(choices.free.begin(), choices.free.end());
    reader.hierarchy.held.insert(choices.stable.begin(), choices.stable.end());
    reader.model.periods = choices.periods;
    reader.use = use;
    reader.model.top = ident(top);
    slang::parsing::ParserOptions parsing;
    parsing.maxRecursionDepth = deepestNesting;
    using slang::syntax::SyntaxTree;
    std::vector<std::string> files{source};
    for (const auto &other : choices.additional) {
        require(!std::ranges::contains(files, other), "repeated source file");
        files.push_back(other);
    }
    std::vector<std::shared_ptr<SyntaxTree>> trees;
    auto &manager = SyntaxTree::getDefaultSourceManager();
    // A single tree can contain many buffers. Their order in the tree
    // does not identify which input supplied a diagnostic or a witness.
    std::vector<slang::SourceBuffer> buffers;
    for (const auto &path : files) {
        auto buffer = manager.readSource(path);
        require(bool(buffer), "cannot read source");
        buffers.push_back(*buffer);
    }
    if (choices.singleUnit) {
        trees.push_back(SyntaxTree::fromBuffers(buffers, manager, slang::Bag(parsing)));
    } else {
        for (const auto &buffer : buffers)
            trees.push_back(SyntaxTree::fromBuffer(buffer, manager, slang::Bag(parsing)));
    }
    if (files.size() > 1) {
        reader.model.sources = files;
        reader.model.singleUnit = choices.singleUnit;
    }
    // Other modules of the file need not be a part of the design.
    CompilationOptions options;
    options.topModules.insert(top);
    Compilation design{slang::Bag(options)};
    for (const auto &tree : trees) design.addSyntaxTree(tree);
    auto &root = design.getRoot();
    // hasIssuedErrors() counts semantic errors only. Parse and preprocessor errors, such as
    // a missing include file, are found by issuing every diagnostic.
    slang::DiagnosticEngine engine(*design.getSourceManager());
    auto text = std::make_shared<slang::TextDiagnosticClient>();
    engine.addClient(text);
    // slang has these as warnings, and its own driver makes them errors. With two declarations
    // of one name nobody could tell which one an assignment or a report means.
    for (auto code : {slang::diag::Redefinition, slang::diag::RedefinitionDifferentType,
                      slang::diag::DuplicateDefinition, slang::diag::ParameterDoesNotExist})
        engine.setSeverity(code, slang::DiagnosticSeverity::Error);
    const auto &diagnostics = design.getAllDiagnostics();
    engine.issue(diagnostics);
    // A syntax error can also hide the module.
    require(engine.getNumErrors() != 1 ||
                std::ranges::none_of(diagnostics,
                                     [](const auto &one) {
                                         return one.code == slang::diag::InvalidTopModule;
                                     }),
            "expected a module with the name " + top);
    if (engine.getNumErrors() > 0) std::cerr << text->getString();
    require(engine.getNumErrors() == 0 && !design.hasIssuedErrors() && !design.hasFatalErrors(),
            "slang rejected source");
    require(root.topInstances.size() == 1 && root.topInstances.front()->name == top,
            "expected a module with the name " + top);
    reader.position = [&](slang::SourceLocation location) {
        auto id = manager.getFullyExpandedLoc(location).buffer();
        for (size_t i = 0; i < buffers.size(); ++i)
            if (id == buffers[i].id) return frontend::position(manager, location, id, files[i]);
        return frontend::position(manager, location, buffers.front().id, source);
    };
    auto reject = [&](const std::invalid_argument &e, slang::SourceLocation location) {
        const auto &label = reader.current;
        // Only the checker knows this name.
        const string driver{frontend::Hierarchy::driver};
        string text = e.what();
        for (auto at = text.find(driver); at != text.npos; at = text.find(driver, at))
            text.erase(at, driver.size());
        throw std::invalid_argument(text + (label.empty() ? label : ", in property " + label) +
                                    " (" + reader.position(location) + ")");
    };
    Place::rejected.reset();
    auto unused = withoutInstance(design, *root.topInstances.front());
    reader.sourcesOfX.emplace(trees, unused);
    try {
        // Problems of the design as a whole are reported at the name of the module.
        Place place(root.topInstances.front()->body.getDefinition().location);
        reader.read(root.topInstances.front()->body);
        unused.merge(reader.unusedOperands());
        for (const auto &tree : trees)
            checkLiterals(tree->root(), unused, *reader.sourcesOfX);
    } catch (const CombinationalCycle &e) {
        reject(std::invalid_argument(string(e.what()) + " through " + reader.placeOf(e)),
               reader.declared.at(e.signal));
    } catch (const std::invalid_argument &e) {
        if (!Place::rejected) throw;
        reject(e, *Place::rejected);
    }
    return std::move(reader.model);
}
} // namespace native
