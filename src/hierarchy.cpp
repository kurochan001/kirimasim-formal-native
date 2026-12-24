// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "hierarchy.hpp"
#include "place.hpp"
#include <algorithm>
#include <slang/ast/ASTVisitor.h>
#include <slang/ast/expressions/AssignmentExpressions.h>
#include <slang/ast/expressions/ConversionExpression.h>
#include <slang/ast/expressions/MiscExpressions.h>
#include <slang/ast/expressions/OperatorExpressions.h>
#include <slang/ast/statements/ConditionalStatements.h>
#include <slang/ast/symbols/BlockSymbols.h>
#include <slang/ast/symbols/CompilationUnitSymbols.h>
#include <slang/ast/symbols/InstanceSymbols.h>
#include <slang/ast/symbols/MemberSymbols.h>
#include <slang/ast/symbols/PortSymbols.h>
#include <slang/ast/types/NetType.h>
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

std::optional<std::size_t> Hierarchy::clockOf(const Symbol &symbol) const {
    const auto it = ticks.find(&signal(symbol));
    return it == ticks.end() ? std::nullopt : std::optional(it->second);
}

std::size_t Hierarchy::inputOf(std::size_t clock) const {
    for (auto it = gates.find(clock); it != gates.end(); it = gates.find(clock))
        clock = it->second.source;
    return clock;
}

bool Hierarchy::isLogicOfClock(const Expression &expr) const {
    return std::ranges::any_of(gates, [&](const auto &gate) { return gate.second.logic == &expr; });
}

// The operands that all have to have a certain value so that the whole expression has it.
static void split(const Expression &expr, bool value, std::vector<Term> &terms) {
    auto isBit = [](const Expression &e) { return e.type->getBitWidth() == 1; };
    if (auto c = expr.as_if<ConversionExpression>(); c && isBit(expr) && isBit(c->operand()))
        return split(c->operand(), value, terms);
    if (auto u = expr.as_if<UnaryExpression>();
        u && isBit(u->operand()) &&
        (u->op == UnaryOperator::LogicalNot || u->op == UnaryOperator::BitwiseNot))
        return split(u->operand(), !value, terms);
    if (auto b = expr.as_if<BinaryExpression>(); b && isBit(b->left()) && isBit(b->right())) {
        const bool both = value ? b->op == BinaryOperator::LogicalAnd ||
                                      b->op == BinaryOperator::BinaryAnd
                                : b->op == BinaryOperator::LogicalOr ||
                                      b->op == BinaryOperator::BinaryOr;
        if (both) {
            split(b->left(), value, terms);
            return split(b->right(), value, terms);
        }
    }
    terms.push_back({&expr, value});
}

std::optional<Latch> latchOf(const ProceduralBlockSymbol &block) {
    auto body = &block.getBody();
    if (auto timed = body->as_if<TimedStatement>()) body = &timed->stmt;
    while (auto inner = body->as_if<BlockStatement>()) {
        if (inner->blockKind != StatementBlockKind::Sequential) return std::nullopt;
        body = &inner->body;
    }
    auto branch = body->as_if<ConditionalStatement>();
    if (!branch || branch->ifFalse || branch->conditions.size() != 1 ||
        branch->conditions[0].pattern)
        return std::nullopt;
    std::vector<Term> terms;
    split(*branch->conditions[0].expr, true, terms);
    auto signal = terms.size() == 1 ? terms[0].expr->as_if<ValueExpressionBase>() : nullptr;
    if (!signal || signal->type->getBitWidth() != 1) return std::nullopt;
    return Latch{&signal->symbol, terms[0].value, &branch->ifTrue};
}

namespace {
// Collects the events with an edge in all modules.
struct Events : ASTVisitor<Events, VisitFlags::AllGood> {
    struct Event {
        const Symbol *signal;
        bool rising;
    };
    struct Control {
        std::vector<Event> events;
        slang::SourceRange place;
        // The signals that the process reads if it has several events.
        std::set<const Symbol *> read = {};
        // An event with an edge of something else, such as one bit of a vector.
        std::optional<slang::SourceRange> other = std::nullopt;
    };
    std::vector<Control> controls;
    // The events of the process with several events around the present place.
    std::optional<std::size_t> process;
    // The signal that a port or a wire passes on, such as that of the parent for an input.
    std::map<const Symbol *, const Symbol *> outer;
    // The logic that drives any other wire or port of one bit.
    std::map<const Symbol *, const Expression *> logic;

    void add(const SignalEventControl &event, Control &control) {
        if (event.edge != EdgeKind::PosEdge && event.edge != EdgeKind::NegEdge) return;
        if (auto value = event.expr.as_if<ValueExpressionBase>())
            control.events.push_back({&value->symbol, event.edge == EdgeKind::PosEdge});
        else
            control.other = event.expr.sourceRange;
    }
    void passes(const Symbol &to, const Expression &from) {
        if (from.type->getBitWidth() != 1 || !isPlain(to)) return;
        if (auto value = from.as_if<ValueExpressionBase>())
            outer.emplace(&to, &value->symbol);
        else
            logic.emplace(&to, &from);
    }
    // A net with another type or strength can have another value than its driver.
    static bool isPlain(const Symbol &symbol) {
        auto net = symbol.as_if<NetSymbol>();
        return !net || (net->netType.netKind == NetType::Wire && !net->getDriveStrength().first &&
                        !net->getDriveStrength().second);
    }
    void handle(const ContinuousAssignSymbol &symbol) {
        auto assign = symbol.getAssignment().as_if<AssignmentExpression>();
        auto to = assign ? assign->left().as_if<ValueExpressionBase>() : nullptr;
        if (to && !symbol.getDelay()) passes(to->symbol, assign->right());
    }
    void handle(const NetSymbol &net) {
        if (auto init = net.getInitializer(); init && !net.getDelay()) passes(net, *init);
    }
    void handle(const SignalEventControl &event) {
        if (event.edge == EdgeKind::None) return;
        add(event, controls.emplace_back(Control{{}, event.sourceRange}));
    }
    void handle(const EventListControl &list) {
        Control control{{}, list.sourceRange};
        for (auto event : list.events)
            if (auto one = event->as_if<SignalEventControl>()) add(*one, control);
        if (!control.events.empty()) controls.push_back(std::move(control));
    }
    // A generate block that is not taken stays in the tree.
    void handle(const GenerateBlockSymbol &block) {
        if (!block.isUninstantiated) visitDefault(block);
    }
    void handle(const ClockingBlockSymbol &block) { block.getEvent().visit(*this); }
    void handle(const TimedStatement &statement) {
        const auto next = controls.size();
        statement.timing.visit(*this);
        if (statement.timing.kind == TimingControlKind::EventList && controls.size() > next)
            process = next;
        statement.stmt.visit(*this);
        process.reset();
    }
    void handle(const NamedValueExpression &value) { reads(value.symbol); }
    void handle(const HierarchicalValueExpression &value) { reads(value.symbol); }
    void reads(const Symbol &symbol) {
        if (process) controls.at(*process).read.insert(&symbol);
    }
    void handle(const InstanceSymbol &child) {
        for (auto symbol : child.body.getPortList()) {
            auto port = symbol->as_if<PortSymbol>();
            auto connection = port ? child.getPortConnection(*port) : nullptr;
            auto e = connection ? connection->getExpression() : nullptr;
            if (!e) continue;
            if (!port->internalSymbol) continue;
            auto assign = e->as_if<AssignmentExpression>();
            auto to = assign ? assign->left().as_if<ValueExpressionBase>() : nullptr;
            if (port->direction == ArgumentDirection::In)
                passes(*port->internalSymbol, *e);
            else if (to && port->getType().getBitWidth() == 1 && to->type->getBitWidth() == 1 &&
                     isPlain(to->symbol))
                outer.emplace(&to->symbol, port->internalSymbol);
        }
        child.body.visit(*this);
    }

    const Symbol *outermost(const Symbol *symbol) const {
        // Wires that form a loop lead nowhere.
        for (std::size_t steps = 0; steps <= outer.size(); ++steps) {
            symbol = &Hierarchy::signal(*symbol);
            auto it = outer.find(symbol);
            if (it == outer.end()) break;
            symbol = it->second;
        }
        return symbol;
    }

    // The clock of a process or a property. A process reads the value of its reset, but not
    // that of its clock. Nothing if this does not decide it.
    const Symbol *clockOf(const Control &control) const {
        std::set<const Symbol *> result;
        for (const auto &event : control.events)
            result.insert(outermost(event.signal));
        if (control.events.size() > 1 || control.other)
            for (auto symbol : control.read)
                result.erase(outermost(symbol));
        return result.size() == 1 ? *result.begin() : nullptr;
    }
};

// The inputs that are clocks and the gated clocks that logic makes from them.
struct ClockTree {
    struct Input {
        const Symbol *symbol;
        bool rises = false, falls = false;
    };
    struct Gated {
        const Symbol *symbol, *source;
        // The edges of the gated clock and of its source.
        bool rising, sourceRises;
        std::vector<Term> enables;
        const Expression *logic;
    };
    const Events &events;
    const std::set<const Symbol *> &inputs;
    std::vector<Input> found = {};
    std::vector<Gated> gated = {};

    // The operands of the logic behind a signal, or nothing if it is no such wire.
    std::vector<Term> termsOf(const Symbol *symbol, bool value) const {
        std::vector<Term> terms;
        if (auto it = events.logic.find(symbol); it != events.logic.end())
            split(*it->second, value, terms);
        return terms;
    }

    // Whether an edge of the signal can be that of an input.
    bool follows(const Term &term, std::set<const Symbol *> &seen) const {
        auto value = term.expr->as_if<ValueExpressionBase>();
        if (!value) return false;
        const auto symbol = events.outermost(&value->symbol);
        if (inputs.contains(symbol)) return true;
        return seen.insert(symbol).second &&
               std::ranges::any_of(termsOf(symbol, term.value),
                                   [&](const Term &next) { return follows(next, seen); });
    }

    void add(const Symbol *symbol, bool rising) {
        symbol = events.outermost(symbol);
        if (inputs.contains(symbol)) {
            auto it = std::ranges::find(found, symbol, &Input::symbol);
            if (it == found.end()) it = found.insert(found.end(), {symbol});
            (rising ? it->rises : it->falls) = true;
            return;
        }
        if (std::ranges::contains(gated, symbol, &Gated::symbol)) return;
        auto isClock = [&](const Term &term) {
            std::set<const Symbol *> seen{symbol};
            return follows(term, seen);
        };
        std::vector<Term> enables;
        std::vector<Term> clocks;
        for (const auto &term : termsOf(symbol, rising))
            (isClock(term) ? clocks : enables).push_back(term);
        // The path starts with the name of the top module.
        const auto path = symbol->getHierarchicalPath();
        const auto name = path.substr(path.find('.') + 1);
        // At its other edge the gate already takes the next enable.
        require(!clocks.empty() || std::ranges::none_of(termsOf(symbol, !rising), isClock),
                "only @(" + string(rising ? "negedge " : "posedge ") + name + ") is supported");
        require(!clocks.empty(), "expected an input of the top module as a clock: " + name);
        const auto logic = events.logic.at(symbol);
        Place place(logic->sourceRange);
        require(clocks.size() == 1, needsLatch(name));
        const auto source = &clocks[0].expr->as<ValueExpressionBase>().symbol;
        add(source, clocks[0].value);
        gated.push_back({symbol, events.outermost(source), rising, clocks[0].value,
                         std::move(enables), logic});
    }
};
} // namespace

string needsLatch(const string &clock) {
    return "expected a latch that holds the enable of the gated clock " + clock;
}

// A single clock is the input that appears in every event with an edge. An asynchronous reset
// can do so as well, but its processes also read its value. Without such an input each process
// and each property names its own clock.
void Hierarchy::findClock(const Scope &top) {
    Events events;
    top.asSymbol().visit(events);
    auto common = inputs;
    for (const auto &control : events.controls) {
        std::set<const Symbol *> here;
        for (const auto &event : control.events)
            here.insert(events.outermost(event.signal));
        std::erase_if(common, [&](auto symbol) { return !here.contains(symbol); });
    }
    auto named = [&](const std::set<const Symbol *> &symbols) {
        return std::ranges::find(symbols, "clk", &Symbol::name);
    };
    if (!events.controls.empty() && named(common) == common.end())
        for (const auto &control : events.controls)
            for (auto symbol : control.read)
                common.erase(events.outermost(symbol));
    ClockTree tree{events, inputs};
    auto use = [&](const Symbol *symbol) {
        for (const auto &control : events.controls)
            for (const auto &event : control.events)
                if (events.outermost(event.signal) == symbol) tree.add(symbol, event.rising);
    };
    if (auto it = named(common); it != common.end()) {
        use(*it);
    } else if (common.size() == 1 && !events.controls.empty()) {
        use(*common.begin());
    } else if (events.controls.empty()) {
        it = named(inputs);
        require(it != inputs.end(), "missing input clk");
        tree.add(*it, true);
    } else {
        require(common.empty(), "expected one input as the clock of all processes and properties");
        for (const auto &control : events.controls) {
            const auto symbol = events.clockOf(control);
            const bool isOther = !symbol && control.other;
            Place place(isOther ? *control.other : control.place);
            require(!isOther, "expected a signal");
            require(!control.events.empty(), "expected posedge or negedge of a clock");
            require(symbol, "expected a clock and one asynchronous reset");
            use(symbol);
        }
    }
    std::ranges::sort(tree.found, {}, [](const auto &input) { return input.symbol->name; });
    for (const auto &[symbol, rises, falls] : tree.found) {
        ticks.emplace(symbol, clocks.size());
        clocks.push_back({string(symbol->name), rises || !falls});
    }
    for (auto &[symbol, source, rising, sourceRises, enables, logic] : tree.gated) {
        Place place(logic->sourceRange);
        const auto from = ticks.at(source);
        require(clocks[from].rising == sourceRises, "expected one edge of the clock " +
                                                        string(source->name));
        gates.emplace(clocks.size(), Gate{from, std::move(enables), logic});
        ticks.emplace(symbol, clocks.size());
        clocks.push_back({"", rising});
    }
    // Another driver of such a wire is rejected later, because a clock cannot be assigned.
    for (const auto &[symbol, from] : events.outer)
        if (auto it = ticks.find(events.outermost(symbol)); it != ticks.end())
            ticks.emplace(symbol, it->second);
    // A gated clock has the shortest of its names, such as that of the wire behind an output.
    for (const auto &[symbol, clock] : ticks) {
        if (!gates.contains(clock)) continue;
        const auto path = symbol->getHierarchicalPath();
        const auto name = path.substr(path.find('.') + 1);
        auto order = [](const string &text) {
            return std::tuple(std::ranges::count(text, '.'), text.size(), text);
        };
        auto &best = clocks[clock].name;
        if (best.empty() || order(name) < order(best)) best = name;
    }
    for (const auto &[symbol, clock] : ticks)
        aliases.emplace(symbol, clocks[clock].name);
}

static void checkPort(const PortSymbol &p) {
    Place place(p.location);
    // The port of an older style has the name of a signal that the module declares separately.
    require(!p.hasInitializer() && p.internalSymbol &&
                p.internalSymbol->name == p.name &&
                (p.direction == ArgumentDirection::In || p.direction == ArgumentDirection::Out),
            "only simple input and output ports");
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
            // Every signal in an event is a clock or a reset, so any other port is data.
            if (const auto clock = clockOf(n ? n->symbol : *p->internalSymbol)) {
                require(p->getType().getBitWidth() == 1, "expected a clock port of one bit");
                ticks.emplace(p->internalSymbol, *clock);
                aliases.emplace(p->internalSymbol, clocks[*clock].name);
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
        if (isClock(*p->internalSymbol)) {
            require(dest && isClock(dest->symbol), "clock used as data: " + string(p->name));
            continue;
        }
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
    for (const auto &s : top.members()) {
        Place place(s.location);
        require(s.kind != SymbolKind::InterfacePort,
                "expected no interface as a port of the top module");
        if (auto p = s.as_if<PortSymbol>()) {
            checkPort(*p);
            if (p->direction == ArgumentDirection::In) inputs.insert(p->internalSymbol);
        }
    }
    findClock(top);
    collect(top, "");
}
} // namespace native::frontend
