// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// Scalar, single-clock BMC. All unsupported AST shapes must stop before solving.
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
#include <z3++.h>
#include <charconv>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <memory>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace slang::ast;
using std::string;
namespace fs = std::filesystem;
using Signals = std::map<string, z3::expr>;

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
    // isNullExpr only says that the expression is constant false, which eval() handles.
    auto simple = a.as_if<SimpleAssertionExpr>();
    require(simple && !simple->repetition, "unsupported property expression");
    return simple->expr;
}
struct Goal {
    string id;
    string kind;
    const Expression *lhs;
    const Expression *rhs;
    bool delayed;
    int hit = -1;
    string witness;
};

struct Model {
    z3::context ctx;
    const Scope *top = nullptr;
    std::set<string> inputs, states, labels;
    std::map<string, const Expression *> initial;
    std::vector<const Statement *> blocks;
    std::vector<Goal> goals;
    std::map<string, const Statement *> driver;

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
    z3::expr value(const string &name, int t) {
        require(t >= 0 && name != "clk" && (inputs.contains(name) || states.contains(name)),
                "unknown signal or clock used as data: " + name);
        return ctx.bool_const((name + "@" + std::to_string(t)).c_str());
    }
    z3::expr eval(const Expression &e, int t, bool past = false) {
        require(e.type->isIntegral() && e.type->getBitWidth() == 1, "only one-bit expressions");
        if (auto n = e.as_if<IntegerLiteral>()) {
            auto v = n->getValue();
            require(!v.hasUnknown() && v.getBitWidth() == 1, "X/Z or non-scalar literal");
            return ctx.bool_val(v.as<unsigned>().value() == 1);
        }
        if (e.as_if<NamedValueExpression>()) return value(nameOf(e), t);
        if (auto c = e.as_if<ConversionExpression>()) return eval(c->operand(), t, past);
        if (auto u = e.as_if<UnaryExpression>()) {
            require(u->op == UnaryOperator::LogicalNot || u->op == UnaryOperator::BitwiseNot,
                    "unsupported unary operation");
            return !eval(u->operand(), t, past);
        }
        if (auto b = e.as_if<BinaryExpression>()) {
            z3::expr a = eval(b->left(), t, past), d = eval(b->right(), t, past);
            switch (b->op) {
                case BinaryOperator::LogicalAnd:
                case BinaryOperator::BinaryAnd:
                    return a && d;
                case BinaryOperator::LogicalOr:
                case BinaryOperator::BinaryOr:
                    return a || d;
                case BinaryOperator::Equality:
                    return a == d;
                case BinaryOperator::Inequality:
                case BinaryOperator::BinaryXor:
                    return a != d;
                default:
                    break;
            }
        }
        if (auto call = e.as_if<CallExpression>()) {
            require(past && call->isSystemCall() && call->getSubroutineName() == "$past" &&
                        call->arguments().size() == 1,
                    "only $past(x) in a next-cycle consequent");
            return eval(*call->arguments()[0], t - 1);
        }
        throw std::invalid_argument("unsupported RTL expression");
    }

    // Every RHS sees the pre-edge frame. Later NBAs override only under their guard.
    void lower(const Statement &s, const Statement *process, int t, z3::expr guard, Signals &next) {
        if (auto block = s.as_if<BlockStatement>()) {
            require(block->blockKind == StatementBlockKind::Sequential, "parallel block");
            lower(block->body, process, t, guard, next);
        } else if (auto list = s.as_if<StatementList>()) {
            for (auto child : list->list)
                lower(*child, process, t, guard, next);
        } else if (auto branch = s.as_if<ConditionalStatement>()) {
            require(branch->conditions.size() == 1 && !branch->conditions[0].pattern,
                    "unsupported conditional");
            auto cond = eval(*branch->conditions[0].expr, t);
            lower(branch->ifTrue, process, t, guard && cond, next);
            if (branch->ifFalse) lower(*branch->ifFalse, process, t, guard && !cond, next);
        } else if (auto st = s.as_if<ExpressionStatement>()) {
            auto a = st->expr.as_if<AssignmentExpression>();
            require(a && a->isNonBlocking() && !a->timingControl && !a->isCompound(),
                    "expected nonblocking assignment without delay");
            auto key = nameOf(a->left());
            require(states.contains(key), "assignment to non-state signal");
            auto [it, added] = driver.emplace(key, process);
            require(added || it->second == process, "multiple drivers for " + key);
            next.at(key) = z3::ite(guard, eval(a->right(), t), next.at(key));
        } else
            throw std::invalid_argument("unsupported sequential statement");
    }
    Signals transition(int t) {
        Signals next;
        for (auto &n : states)
            next.emplace(n, value(n, t));
        for (auto p : blocks)
            lower(*p, p, t, ctx.bool_val(true), next);
        return next;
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
        string k;
        switch (a->assertionKind) {
            case AssertionKind::Assert:
                k = "assert";
                break;
            case AssertionKind::Assume:
                k = "assume";
                break;
            case AssertionKind::CoverProperty:
                k = "cover";
                break;
            default:
                throw std::invalid_argument("unsupported property kind");
        }
        if (auto b = c->expr.as_if<BinaryAssertionExpr>()) {
            bool next = b->op == BinaryAssertionOperator::NonOverlappedImplication;
            require((next && k == "assert") ||
                        (b->op == BinaryAssertionOperator::OverlappedImplication && k != "cover"),
                    "unsupported temporal operator");
            goals.push_back({id, k, &atom(b->left), &atom(b->right), next});
        } else
            goals.push_back({id, k, nullptr, &atom(c->expr), false});
    }
    z3::expr holds(const Goal &p, int t) {
        auto rhs = eval(*p.rhs, t, p.delayed);
        if (!p.lhs) return rhs;
        return z3::implies(eval(*p.lhs, t - (p.delayed ? 1 : 0)), rhs);
    }
    void read(const InstanceBodySymbol &body) {
        top = &body;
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
                    continue;
                }
                require(s.kind == SymbolKind::Variable, "only scalar registers are supported");
                states.insert(n);
                if (auto init = v.getInitializer()) {
                    while (auto c = init->as_if<ConversionExpression>())
                        init = &c->operand();
                    require(init->as_if<IntegerLiteral>() != nullptr,
                            "literal initializer required");
                    eval(*init, 0); // Reject X/Z and wide literals before any output exists.
                    initial.emplace(n, init);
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
                property(*labelled);
            } else
                throw std::invalid_argument("clocked RTL or labelled SVA required");
        }
        transition(0);
        require(driver.size() == states.size(), "undriven state");
        bool target = false;
        for (auto &p : goals) {
            holds(p, 1); // Validate even if no legal path reaches the consequent.
            if (p.kind != "assume") target = true;
        }
        require(target, "no assertions or cover goals");
    }
    string trace(z3::model model, int end) {
        std::ostringstream out;
        out << '[';
        for (int t = 0; t <= end; ++t) {
            out << (t ? ",{" : "{");
            bool first = true;
            for (auto *group : {&inputs, &states})
                for (auto &name : *group) {
                    if (name == "clk") continue;
                    out << (first ? "" : ",") << '"' << name
                        << "\":" << (model.eval(value(name, t), true).is_true() ? 1 : 0);
                    first = false;
                }
            out << '}';
        }
        return out.str() + "]";
    }
    int run(int depth, const string &top, const fs::path &dir) {
        z3::solver solver(ctx);
        solver.set("timeout", 3000u);
        for (auto &[n, v] : initial)
            solver.add(value(n, 0) == eval(*v, 0));
        int stop = -1;
        bool fail = false, pending = false;
        for (int t = 0; t < depth; ++t) {
            if (t)
                for (auto &[n, e] : transition(t - 1))
                    solver.add(value(n, t) == e);
            for (auto &p : goals)
                if (p.kind == "assume") solver.add(holds(p, t));
            auto paths = solver.check();
            if (paths == z3::unknown) {
                pending = true;
                break;
            }
            if (paths == z3::unsat) {
                stop = t;
                break;
            }
            for (auto &p : goals) {
                if (p.kind == "assume" || p.hit >= 0 || (p.delayed && !t)) continue;
                auto term = holds(p, t);
                solver.push();
                solver.add(p.kind == "assert" ? !term : term);
                auto result = solver.check();
                if (result == z3::sat) {
                    p.hit = t;
                    p.witness = trace(solver.get_model(), t);
                    if (p.kind == "assert") fail = true;
                }
                solver.pop();
                if (result == z3::unknown) pending = true;
            }
            if (pending) break;
        }
        bool incomplete = pending || stop >= 0;
        bool uncovered = false, anyAssert = false;
        std::ofstream out;
        out.exceptions(std::ios::badbit | std::ios::failbit);
        out.open(dir / "report.json");
        out << "{\"schema\":\"kirimasim-formal/1\",\"backend\":\"native\",\"top\":\"" << top
            << "\",\"depth\":" << depth << ",\"assumptions\":[";
        bool first = true;
        for (auto &p : goals)
            if (p.kind == "assume") {
                out << (first ? "" : ",") << '"' << p.id << '"';
                first = false;
            }
        out << "],\"properties\":[";
        first = true;
        for (auto &p : goals)
            if (p.kind != "assume") {
                bool check = p.kind == "assert";
                anyAssert |= check;
                uncovered |= !check && p.hit < 0;
                string state = p.hit >= 0   ? (check ? "FAILED" : "COVERED")
                               : incomplete ? "INCONCLUSIVE"
                               : check      ? "BOUNDED_SAFE"
                                            : "NOT_REACHED";
                out << (first ? "" : ",") << "{\"id\":\"" << p.id << "\",\"kind\":\"" << p.kind
                    << "\",\"status\":\"" << state << '"';
                if (p.hit >= 0) out << ",\"sample\":" << p.hit << ",\"trace\":" << p.witness;
                out << '}';
                first = false;
            }
        const char *status = stop >= 0              ? "INCONSISTENT"
                             : fail                 ? "FAILED"
                             : pending || uncovered ? "INCONCLUSIVE"
                             : anyAssert            ? "BOUNDED_SAFE"
                                                    : "COVERED";
        out << "],\"status\":\"" << status << '"';
        if (stop >= 0) out << ",\"first_illegal\":" << stop;
        out << "}\n";
        out.close();
        std::cout << status << '\n';
        return stop >= 0 ? 2 : fail ? 1 : pending || uncovered ? 4 : 0;
    }
};
} // namespace

int main(int argc, char **argv) {
    try {
        require(argc == 5, "usage: kirimasim-formal-native TOP DEPTH SOURCE.sv NEW_DIR");
        string top = ident(argv[1]), raw = argv[2];
        int depth = 0;
        auto [end, err] = std::from_chars(raw.data(), raw.data() + raw.size(), depth);
        require(err == std::errc{} && end == raw.data() + raw.size() && depth >= 2 && depth <= 256,
                "depth must be 2..256 samples");
        unsigned major, minor, patch, rev;
        Z3_get_version(&major, &minor, &patch, &rev);
        require(major == 5 && minor == 3 && patch == 3, "Z3 5.3.3 required");
        auto tree = slang::syntax::SyntaxTree::fromFile(argv[3]);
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
        Model model;
        model.read(root.topInstances.front()->body);
        require(fs::create_directory(argv[4]), "output directory already exists");
        return model.run(depth, top, argv[4]);
    } catch (const std::invalid_argument &e) {
        std::cerr << "invalid or unsupported: " << e.what() << '\n';
        return 2;
    } catch (const std::exception &e) {
        std::cerr << "error: " << e.what() << '\n';
        return 3;
    }
}
