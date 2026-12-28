// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "hierarchy.hpp"
#include "place.hpp"
#include <algorithm>
#include <functional>
#include <ranges>
#include <slang/ast/ASTVisitor.h>
#include <slang/ast/EvalContext.h>
#include <slang/ast/ValuePath.h>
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

string Hierarchy::scopeOf(const Symbol &symbol) const {
    const auto &path = paths.at(symbol.getParentScope());
    return path.empty() ? path : path.substr(0, path.size() - 1);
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

static std::uint64_t widthOf(const Type &type) { return type.getSelectableWidth(); }

// The signal that an expression selects from, or null for any other value.
static const Symbol *rootOf(const Expression &expr) {
    if (auto value = expr.as_if<ValueExpressionBase>()) return &Hierarchy::signal(value->symbol);
    if (auto element = expr.as_if<ElementSelectExpression>()) return rootOf(element->value());
    if (auto part = expr.as_if<RangeSelectExpression>()) return rootOf(part->value());
    if (auto access = expr.as_if<MemberAccessExpression>()) return rootOf(access->value());
    return nullptr;
}

// The bit of a signal at one place of an expression, if all indices are constant.
static std::optional<Bit> bitOf(const Expression &expr, std::uint64_t place,
                                const Symbol &scope) {
    const auto root = rootOf(expr);
    if (!root || place >= widthOf(*expr.type)) return std::nullopt;
    EvalContext context(scope);
    const ValuePath path(expr, context);
    if (!path.isFullyStatic()) return std::nullopt;
    return Bit{root, path.lspBounds.first + place};
}

std::optional<std::size_t> Hierarchy::clockOf(const Bit &bit) const {
    const auto it = ticks.find({&signal(*bit.symbol), bit.place});
    return it == ticks.end() ? std::nullopt : std::optional(it->second);
}

std::optional<std::size_t> Hierarchy::clockOf(const Expression &expr) const {
    const auto bit = bitOf(expr);
    return bit ? clockOf(*bit) : std::nullopt;
}

std::optional<Bit> Hierarchy::bitOf(const Expression &expr) const {
    return widthOf(*expr.type) == 1 ? frontend::bitOf(expr, 0, *root) : std::nullopt;
}

std::optional<std::size_t> Hierarchy::edgeOf(std::size_t clock, bool rising) const {
    for (std::size_t i = 0; i < clocks.size(); ++i)
        if (bits[i] == bits[clock] && clocks[i].rising == rising) return i;
    return std::nullopt;
}

std::vector<std::size_t> Hierarchy::variantsOf(std::size_t clock) const {
    std::vector<std::size_t> result;
    for (std::size_t i = 0; i < clocks.size(); ++i)
        if (bits[i] == bits[clock] && clocks[i].rising == clocks[clock].rising) result.push_back(i);
    return result;
}

std::set<std::size_t> Hierarchy::modesOf(std::size_t clock) const {
    if (auto it = gates.find(clock); it != gates.end()) return it->second.modes;
    const auto all = std::views::iota(std::size_t{0}, modeCount);
    return {all.begin(), all.end()};
}

bool Hierarchy::isNever(std::size_t clock) const {
    const auto it = gates.find(clock);
    return it != gates.end() && it->second.never;
}

std::vector<std::size_t> Hierarchy::inMode(std::size_t clock, std::size_t mode) const {
    auto result = variantsOf(clock);
    std::erase_if(result, [&](auto one) { return !modesOf(one).contains(mode); });
    return result;
}

bool Hierarchy::isClock(const Symbol &symbol) const {
    for (auto it = ticks.lower_bound({&signal(symbol)});
         it != ticks.end() && it->first.symbol == &signal(symbol); ++it)
        if (!hasValue(it->second)) return true;
    return false;
}

bool Hierarchy::drivesClocks(const Expression &left) const {
    if (auto parts = left.as_if<ConcatenationExpression>())
        return std::ranges::all_of(parts->operands(),
                                   [&](auto part) { return drivesClocks(*part); });
    const auto symbol = rootOf(left);
    return symbol && isClock(*symbol);
}

std::size_t Hierarchy::inputOf(std::size_t clock) const {
    for (auto it = gates.find(clock); it != gates.end(); it = gates.find(clock))
        clock = it->second.source;
    return clock;
}

std::size_t Hierarchy::baseOf(std::size_t clock) const {
    for (auto it = gates.find(clock);
         it != gates.end() && !it->second.state && !it->second.never && !it->second.joins;
         it = gates.find(clock))
        clock = it->second.source;
    return clock;
}

std::vector<std::size_t> Hierarchy::gatesOf(std::size_t clock) const {
    std::vector<std::size_t> result;
    for (auto it = gates.find(clock);
         it != gates.end() && !it->second.state && !it->second.never; it = gates.find(clock)) {
        result.push_back(clock);
        clock = it->second.source;
    }
    return result;
}

int Hierarchy::stepsOf(std::size_t clock) const {
    int result = 0;
    for (auto it = gates.find(clock); it != gates.end(); it = gates.find(it->second.source))
        result += it->second.state.has_value();
    return result;
}

bool Hierarchy::comesFrom(std::size_t clock, std::size_t source) const {
    for (auto it = gates.find(clock); clock != source && it != gates.end();
         it = gates.find(clock))
        clock = it->second.source;
    return clock == source;
}

bool Hierarchy::hasStates() const {
    return std::ranges::any_of(gates, [](const auto &one) { return one.second.state.has_value(); });
}

bool Hierarchy::hasValue(std::size_t clock) const {
    return std::ranges::all_of(variantsOf(clock), [&](auto one) { return chainHasValue(one); });
}

bool Hierarchy::chainHasValue(std::size_t clock) const {
    const auto it = gates.find(clock);
    return it != gates.end() && (it->second.state || (it->second.enables.empty() &&
                                                      !it->second.joins && !it->second.pulse &&
                                                      hasValue(it->second.source)));
}

static bool isBit(const Expression &e) { return widthOf(*e.type) == 1; }

// Tells the value of one bit of an expression if something decides it.
using Known = std::function<std::optional<bool>(const Expression &, std::uint64_t)>;

// The first bit that a selection with one index takes from the value, if the index is known.
static std::optional<std::uint64_t> placeOf(const ElementSelectExpression &e,
                                            const Known &known) {
    const auto &type = *e.value().type;
    const auto width = widthOf(*e.selector().type);
    if (!type.isIntegral() || !e.selector().type->isIntegral() || width > 32) return std::nullopt;
    slang::SVInt index(static_cast<slang::bitwidth_t>(width), 0, e.selector().type->isSigned());
    for (std::uint64_t i = 0; i < width; ++i) {
        const auto bit = known(e.selector(), i);
        if (!bit) return std::nullopt;
        const auto at = static_cast<std::int32_t>(i);
        index.set(at, at, slang::SVInt(1, *bit, false));
    }
    const auto value = index.as<std::int32_t>();
    const auto range = type.getFixedRange();
    if (!value || !range.containsPoint(*value)) return std::nullopt;
    return static_cast<std::uint64_t>(range.translateIndex(*value)) * widthOf(*e.type);
}

// Whether an expression of any width is not 0.
static std::optional<bool> truthOf(const Expression &expr, const Known &known) {
    bool decided = true;
    for (std::uint64_t place = 0; place < widthOf(*expr.type); ++place) {
        const auto bit = known(expr, place);
        if (bit.value_or(false)) return true;
        decided = decided && bit;
    }
    return decided ? std::optional(false) : std::nullopt;
}

// The same for one bit, also if it is a copy of the sign or a 0 in front of a shorter operand.
static std::optional<bool> valueOf(const Expression &expr, std::uint64_t place,
                                   const Known &known) {
    if (const auto value = known(expr, place)) return value;
    const auto c = expr.as_if<ConversionExpression>();
    if (!c || !c->operand().type->isIntegral()) return std::nullopt;
    const auto width = widthOf(*c->operand().type);
    if (place < width) return valueOf(c->operand(), place, known);
    return c->operand().type->isSigned() ? valueOf(c->operand(), width - 1, known) : false;
}

// The bits that all have to have a certain value so that one bit of an expression has it.
// Return false if it never has.
static bool split(const Term &whole, std::vector<Term> &terms, const Known &known) {
    const auto [expr, place, value] = whole;
    if (const auto decided = known(*expr, place)) return *decided == value;
    // The bits above the operand are 0 or copies of its sign.
    if (auto c = expr->as_if<ConversionExpression>();
        c && expr->type->isIntegral() && c->operand().type->isIntegral() &&
        place < widthOf(*c->operand().type))
        return split({&c->operand(), place, value}, terms, known);
    if (auto parts = expr->as_if<ConcatenationExpression>(); parts && expr->type->isIntegral()) {
        auto at = place;
        for (auto part : parts->operands() | std::views::reverse) {
            const auto width = widthOf(*part->type);
            if (at < width) return split({part, at, value}, terms, known);
            at -= width;
        }
    }
    if (auto copies = expr->as_if<ReplicationExpression>(); copies && expr->type->isIntegral())
        return split({&copies->concat(), place % widthOf(*copies->concat().type), value}, terms,
                     known);
    if (auto u = expr->as_if<UnaryExpression>();
        u && (u->op == UnaryOperator::BitwiseNot ||
              (u->op == UnaryOperator::LogicalNot && isBit(u->operand()))))
        return split({&u->operand(), place, !value}, terms, known);
    if (auto element = expr->as_if<ElementSelectExpression>())
        if (const auto first = placeOf(*element, known); first && place < widthOf(*expr->type))
            return split({&element->value(), *first + place, value}, terms, known);
    if (auto c = expr->as_if<ConditionalExpression>();
        c && c->conditions.size() == 1 && !c->conditions[0].pattern)
        if (const auto taken = truthOf(*c->conditions[0].expr, known))
            return split({*taken ? &c->left() : &c->right(), place, value}, terms, known);
    if (auto b = expr->as_if<BinaryExpression>()) {
        const bool single = isBit(b->left()) && isBit(b->right());
        const bool both = b->op == BinaryOperator::BinaryAnd ||
                          (b->op == BinaryOperator::LogicalAnd && single);
        const bool any = b->op == BinaryOperator::BinaryOr ||
                         (b->op == BinaryOperator::LogicalOr && single);
        if (value ? both : any)
            return split({&b->left(), place, value}, terms, known) &&
                   split({&b->right(), place, value}, terms, known);
        const bool differs = b->op == BinaryOperator::BinaryXor ||
                             (b->op == BinaryOperator::Inequality && single);
        const bool equals = b->op == BinaryOperator::BinaryXnor ||
                            (b->op == BinaryOperator::Equality && single);
        // Without the value of one side everything depends on the other.
        for (const auto &[one, other] : {std::pair{&b->left(), &b->right()},
                                         std::pair{&b->right(), &b->left()}})
            if (const auto side = both || any || differs || equals ? known(*one, place)
                                                                   : std::nullopt)
                return split({other, place, value != ((differs && *side) || (equals && !*side))},
                             terms, known);
        // In a comparison with a constant such as "clk == 0" one bit can decide everything.
        const auto &left = b->left(), &right = b->right();
        if (place == 0 && left.type->isIntegral() && right.type->isIntegral() &&
            (b->op == BinaryOperator::Equality || b->op == BinaryOperator::Inequality)) {
            const bool equal = value == (b->op == BinaryOperator::Equality);
            std::vector<Term> open;
            bool complete = true;
            for (std::uint64_t i = 0; complete && i < widthOf(*left.type); ++i) {
                const auto a = valueOf(left, i, known), c = valueOf(right, i, known);
                if (a && c && *a != *c) return !equal;
                complete = a || c;
                if (complete && !(a && c)) open.push_back({a ? &right : &left, i, a ? *a : *c});
            }
            if (complete && equal)
                return std::ranges::all_of(open, [&](const Term &term) {
                    return split(term, terms, known);
                });
            if (complete && open.size() < 2)
                return !open.empty() &&
                       split({open[0].expr, open[0].place, !open[0].value}, terms, known);
        }
    }
    terms.push_back(whole);
    return true;
}

// Both sides of an OR, or of an AND that has to be false, or all bits of a vector if a single
// operator joins them. One of them is enough for the value.
static std::vector<Term> sidesOf(const Term &term) {
    if (auto u = term.expr->as_if<UnaryExpression>()) {
        const bool any = u->op == UnaryOperator::BitwiseOr || u->op == UnaryOperator::BitwiseNor;
        const bool all = u->op == UnaryOperator::BitwiseAnd || u->op == UnaryOperator::BitwiseNand;
        const bool inverts =
            u->op == UnaryOperator::BitwiseNor || u->op == UnaryOperator::BitwiseNand;
        if ((!any && !all) || (term.value != inverts) != any) return {};
        std::vector<Term> bits;
        for (std::uint64_t place = 0; place < widthOf(*u->operand().type); ++place)
            bits.push_back({&u->operand(), place, any});
        return bits;
    }
    const auto b = term.expr->as_if<BinaryExpression>();
    if (!b) return {};
    const bool single = isBit(b->left()) && isBit(b->right());
    const bool both = b->op == BinaryOperator::BinaryAnd ||
                      (b->op == BinaryOperator::LogicalAnd && single);
    const bool any = b->op == BinaryOperator::BinaryOr ||
                     (b->op == BinaryOperator::LogicalOr && single);
    if (!(term.value ? any : both)) return {};
    return {{&b->left(), term.place, term.value}, {&b->right(), term.place, term.value}};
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
    const auto &condition = *branch->conditions[0].expr;
    if (widthOf(*condition.type) != 1) return std::nullopt;
    std::vector<Term> terms;
    const Known constant = [&](const Expression &expr, std::uint64_t place) -> std::optional<bool> {
        EvalContext context(block);
        const auto value = expr.eval(context);
        if (!value.isInteger() || value.hasUnknown()) return std::nullopt;
        return static_cast<bool>(value.integer()[static_cast<std::int32_t>(place)]);
    };
    if (!split({&condition, 0, true}, terms, constant)) return std::nullopt;
    const auto signal =
        terms.size() == 1 ? bitOf(*terms[0].expr, terms[0].place, block) : std::nullopt;
    if (!signal) return std::nullopt;
    return Latch{*signal, terms[0].value, &branch->ifTrue};
}

// Goes through an instance or all elements of an array of instances with their names.
static void eachInstance(const Symbol &symbol, const string &path,
                         const std::function<void(const InstanceSymbol &, const string &)> &use) {
    if (auto child = symbol.as_if<InstanceSymbol>()) return use(*child, path);
    // slang lists the elements from the lowest index on, whatever the declaration says.
    const auto &array = symbol.as<InstanceArraySymbol>();
    auto index = array.range.lower();
    for (auto element : array.elements)
        eachInstance(*element, path + "[" + std::to_string(index++) + "]", use);
}

// Goes through the scopes that a member of another scope makes, with their paths and the instance
// that has them. False for any other member.
static bool
eachScope(const Symbol &s, const string &path,
          const std::function<void(const Scope &, const string &, const InstanceSymbol *)> &use) {
    if (s.kind == SymbolKind::Instance || s.kind == SymbolKind::InstanceArray) {
        eachInstance(s, path + ident(s.name), [&](const InstanceSymbol &child, const string &name) {
            use(child.body, name + ".", &child);
        });
    } else if (auto block = s.as_if<GenerateBlockSymbol>()) {
        if (!block->isUninstantiated)
            use(*block, path + ident(block->getExternalName()) + ".", nullptr);
    } else if (auto array = s.as_if<GenerateBlockArraySymbol>()) {
        auto base = path + ident(array->getExternalName());
        for (auto entry : array->entries) {
            if (entry->isUninstantiated) continue;
            auto index = entry->getArrayIndex();
            require(index && index->as<int>().has_value(), "invalid generate index");
            use(*entry, base + "[" + std::to_string(*index->as<int>()) + "].", nullptr);
        }
    } else {
        return false;
    }
    return true;
}

namespace {
// Collects the events with an edge in all modules.
struct Events : ASTVisitor<Events, VisitFlags::AllGood> {
    struct Event {
        Bit signal;
        bool rising;
    };
    struct Control {
        std::vector<Event> events;
        slang::SourceRange place;
        // The signals that the process reads if it has several events.
        std::set<const Symbol *> read = {};
        // An event with an edge of something else, such as an element with a variable index.
        std::optional<slang::SourceRange> other = std::nullopt;
    };
    // What drives some bits of a signal: an expression or the port of a child, from one of their
    // bits on, or anything else.
    struct Source {
        std::uint64_t first, width, from = 0;
        const Expression *value = nullptr;
        const Symbol *port = nullptr;
    };
    const Symbol &top;
    const Nets &nets;
    std::vector<Control> controls = {};
    // The events of the process with several events around the present place, and those of any
    // process.
    std::optional<std::size_t> process = std::nullopt, running = std::nullopt;
    // The processes that assign some bits of a register.
    struct Writer {
        std::uint64_t first, width;
        std::size_t control;
    };
    std::map<const Symbol *, std::vector<Writer>> writers = {};
    std::map<const Symbol *, std::vector<Source>> sources = {};
    std::map<const InstanceBodySymbol *, string> ports = {};
    mutable std::map<Bit, Bit> origins = {};
    // The values of some inputs, and what follows from them for other bits.
    struct Choice {
        std::map<Bit, bool> values = {};
        mutable std::map<Bit, std::optional<bool>> known = {};
    };
    // Constants have their value without any choice.
    const Choice constants = {};

    Events(const Symbol &top, const std::set<const Symbol *> &inputs, const Nets &nets,
           const std::map<string, const InterfacePortSymbol *> &interfaces)
        : top(top), nets(nets) {
        // Something outside the design drives its inputs.
        for (auto input : inputs) sources[input].push_back({0, widthOf(*input)});
        // A net that several drivers can drive, or none, does not pass on a clock.
        for (auto net : nets.all())
            if (ValueSymbol::isKind(net->kind))
                sources[net].insert(sources[net].end(), 2, {0, widthOf(*net)});
        top.visit(*this);
        for (const auto &[name, port] : interfaces)
            eachInstance(*port->getConnection().first, name,
                         [&](const InstanceSymbol &one, const string &path) {
                             ports.emplace(&one.body, path);
                             one.visit(*this);
                         });
    }

    // The name of the interface at a port of the top that a signal belongs to. slang puts it
    // beside the top.
    std::optional<string> portOf(const Symbol &symbol) const {
        const InstanceBodySymbol *outermost = nullptr;
        for (auto scope = symbol.getParentScope(); scope;) {
            const auto body = scope->asSymbol().as_if<InstanceBodySymbol>();
            if (body) outermost = body;
            scope = body ? body->parentInstance->getParentScope()
                         : scope->asSymbol().getParentScope();
        }
        const auto it = ports.find(outermost);
        return it == ports.end() ? std::nullopt : std::optional(it->second);
    }

    static std::uint64_t widthOf(const Symbol &symbol) {
        return frontend::widthOf(symbol.as<ValueSymbol>().getType());
    }
    // From now on nothing in the design drives the signal.
    void fix(const Symbol &symbol) {
        writers.erase(&symbol);
        sources[&symbol].assign(1, {0, widthOf(symbol)});
        origins.clear();
        constants.known.clear();
    }
    void add(const SignalEventControl &event, Control &control) {
        if (event.edge == EdgeKind::None) return;
        const auto bit = frontend::widthOf(*event.expr.type) == 1 ? bitOf(event.expr, 0, top)
                                                                  : std::nullopt;
        if (!bit) control.other = event.expr.sourceRange;
        for (const bool rising : {true, false})
            if (bit && event.edge != (rising ? EdgeKind::NegEdge : EdgeKind::PosEdge))
                control.events.push_back({*bit, rising});
    }
    // A net with another type or strength can have another value than its driver.
    static bool isPlain(const Symbol &symbol) {
        return symbol.kind != SymbolKind::Net || Nets::isWire(symbol);
    }
    void drive(const Expression &left, const Expression *value, const Symbol *port,
               std::uint64_t from = 0) {
        if (auto parts = left.as_if<ConcatenationExpression>()) {
            for (auto part : parts->operands() | std::views::reverse) {
                drive(*part, value, port, from);
                from += frontend::widthOf(*part->type);
            }
            return;
        }
        if (const auto bit = bitOf(left, 0, top); bit && isPlain(*bit->symbol)) {
            const auto width = frontend::widthOf(*left.type);
            sources[bit->symbol].push_back({bit->place, width, from, value, port});
            return;
        }
        // This can drive any bit of the signals here.
        auto all = [&](auto &, const auto &e) {
            const auto &symbol = Hierarchy::signal(e.symbol);
            if (ValueSymbol::isKind(symbol.kind))
                sources[&symbol].push_back({0, widthOf(symbol)});
        };
        left.visit(makeVisitor([&](auto &self, const NamedValueExpression &e) { all(self, e); },
                               [&](auto &self, const HierarchicalValueExpression &e) {
                                   all(self, e);
                               }));
    }
    void handle(const ContinuousAssignSymbol &symbol) {
        auto assign = symbol.getAssignment().as_if<AssignmentExpression>();
        if (assign) drive(assign->left(), symbol.getDelay() ? nullptr : &assign->right(), nullptr);
    }
    void handle(const NetSymbol &net) {
        const auto init = net.getInitializer();
        if (!init) return;
        const auto value = net.getDelay() || !isPlain(net) ? nullptr : init;
        sources[&net].push_back({0, widthOf(net), 0, value});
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
        if (controls.size() > next) running = next;
        if (statement.timing.kind == TimingControlKind::EventList) process = running;
        statement.stmt.visit(*this);
        process.reset();
        running.reset();
    }
    void handle(const AssignmentExpression &assignment) {
        if (running && assignment.isNonBlocking()) write(assignment.left());
        visitDefault(assignment);
    }
    void write(const Expression &left) {
        if (auto parts = left.as_if<ConcatenationExpression>()) {
            for (auto part : parts->operands())
                write(*part);
            return;
        }
        const auto root = rootOf(left);
        if (!root || !ValueSymbol::isKind(root->kind)) return;
        if (const auto bit = bitOf(left, 0, top))
            writers[root].push_back({bit->place, frontend::widthOf(*left.type), *running});
        else
            writers[root].push_back({0, widthOf(*root), *running});
    }
    void handle(const NamedValueExpression &value) { reads(value.symbol); }
    void handle(const HierarchicalValueExpression &value) { reads(value.symbol); }
    void reads(const Symbol &symbol) {
        if (process) controls.at(*process).read.insert(&Hierarchy::signal(symbol));
    }
    void handle(const InstanceSymbol &child) {
        for (auto symbol : child.body.getPortList()) {
            auto port = symbol->as_if<PortSymbol>();
            auto connection = port ? child.getPortConnection(*port) : nullptr;
            auto e = connection ? connection->getExpression() : nullptr;
            if (!e || !port->internalSymbol) continue;
            const auto &inside = Hierarchy::signal(*port->internalSymbol);
            auto assign = e->as_if<AssignmentExpression>();
            const bool isInout = nets.isInout(inside) && assign;
            if (port->direction == ArgumentDirection::In || (isInout && !nets.isDriven(inside)))
                sources[&inside].push_back(
                    {0, widthOf(inside), 0,
                     !isPlain(inside) ? nullptr : isInout ? &assign->left() : e});
            else if (assign)
                drive(assign->left(), nullptr, &inside);
        }
        child.body.visit(*this);
    }

    // The process that makes a bit of a register, or nothing if it is no such bit.
    std::optional<std::size_t> writerOf(const Bit &bit) const {
        const auto found = writers.find(bit.symbol);
        if (found == writers.end() || driversOf(bit) || !bit.symbol->as_if<VariableSymbol>() ||
            !bit.symbol->as<VariableSymbol>().getType().isIntegral())
            return std::nullopt;
        std::set<std::size_t> result;
        for (const auto &[first, width, control] : found->second)
            if (bit.place - first < width) result.insert(control);
        if (result.empty()) return std::nullopt;
        require(result.size() == 1, "expected one process that assigns the clock " +
                                        string(bit.symbol->name));
        return *result.begin();
    }

    std::ptrdiff_t driversOf(const Bit &bit) const {
        const auto it = sources.find(bit.symbol);
        return it == sources.end() ? 0 : std::ranges::count_if(it->second, [&](const auto &one) {
            return bit.place - one.first < one.width;
        });
    }
    // The value of a bit if constants and the choice decide it.
    std::optional<bool> valueOf(const Bit &bit, const Choice &choice) const {
        if (auto it = choice.values.find(bit); it != choice.values.end()) return it->second;
        // Wires that form a loop have no value here.
        if (const auto [it, isNew] = choice.known.try_emplace(bit); !isNew) return it->second;
        std::optional<bool> result;
        if (driversOf(bit) == 1)
            for (const auto &one : sources.at(bit.symbol)) {
                const auto place = bit.place - one.first;
                if (place >= one.width) continue;
                if (one.value)
                    result = valueOf(*one.value, place + one.from, choice);
                else if (one.port && place + one.from < widthOf(*one.port))
                    result = valueOf(Bit{one.port, place + one.from}, choice);
            }
        choice.known.at(bit) = result;
        return result;
    }
    std::optional<bool> valueOf(const Expression &expr, std::uint64_t place,
                                const Choice &choice) const {
        const Known known = [&](const Expression &e, std::uint64_t at) {
            return valueOf(e, at, choice);
        };
        const auto width = frontend::widthOf(*expr.type);
        if (!expr.type->isIntegral() || place >= width) return std::nullopt;
        if (const auto root = rootOf(expr);
            root && (root->kind == SymbolKind::Net || root->kind == SymbolKind::Variable)) {
            if (const auto bit = bitOf(expr, place, top)) return valueOf(*bit, choice);
        }
        if (auto element = expr.as_if<ElementSelectExpression>()) {
            const auto first = placeOf(*element, known);
            return first ? known(element->value(), *first + place) : std::nullopt;
        }
        // One operand can decide the result of these while the others have no value.
        if (auto c = expr.as_if<ConversionExpression>();
            c && c->operand().type->isIntegral() &&
            place < frontend::widthOf(*c->operand().type))
            return known(c->operand(), place);
        if (auto parts = expr.as_if<ConcatenationExpression>()) {
            for (auto part : parts->operands() | std::views::reverse) {
                const auto size = frontend::widthOf(*part->type);
                if (place < size) return known(*part, place);
                place -= size;
            }
        }
        if (auto copies = expr.as_if<ReplicationExpression>())
            return known(copies->concat(), place % frontend::widthOf(*copies->concat().type));
        if (auto c = expr.as_if<ConditionalExpression>();
            c && c->conditions.size() == 1 && !c->conditions[0].pattern) {
            if (const auto taken = truthOf(*c->conditions[0].expr, known))
                return known(*taken ? c->left() : c->right(), place);
            const auto left = known(c->left(), place), right = known(c->right(), place);
            return left == right ? left : std::nullopt;
        }
        if (auto u = expr.as_if<UnaryExpression>()) {
            const bool bitwise = u->op == UnaryOperator::BitwiseNot;
            if (bitwise || (u->op == UnaryOperator::LogicalNot && !place)) {
                const auto value = bitwise ? known(u->operand(), place)
                                           : truthOf(u->operand(), known);
                return value ? std::optional(!*value) : std::nullopt;
            }
        }
        if (auto b = expr.as_if<BinaryExpression>()) {
            const bool logical = b->op == BinaryOperator::LogicalAnd ||
                                 b->op == BinaryOperator::LogicalOr;
            if (b->op == BinaryOperator::BinaryAnd || b->op == BinaryOperator::BinaryOr ||
                (logical && !place)) {
                const bool one = b->op == BinaryOperator::BinaryOr ||
                                 b->op == BinaryOperator::LogicalOr;
                const auto left = logical ? truthOf(b->left(), known) : known(b->left(), place);
                const auto right = logical ? truthOf(b->right(), known)
                                           : known(b->right(), place);
                if (left == one || right == one) return one;
                return left && right ? std::optional(!one) : std::nullopt;
            }
            if (b->op == BinaryOperator::BinaryXor || b->op == BinaryOperator::BinaryXnor) {
                const auto left = known(b->left(), place), right = known(b->right(), place);
                if (!left || !right) return std::nullopt;
                return (*left != *right) == (b->op == BinaryOperator::BinaryXor);
            }
        }
        return evaluated(expr, place, choice);
    }
    // For everything else slang computes the value, but only from signals that all have one. With
    // an X in an operand a comparison such as === would give a wrong result.
    std::optional<bool> evaluated(const Expression &expr, std::uint64_t place,
                                  const Choice &choice) const {
        bool decided = true;
        std::map<const ValueSymbol *, slang::SVInt> values;
        // A selection needs no other bits of the signal.
        auto use = [&](auto &self, const auto &e) {
            if (!decided) return;
            const auto first = bitOf(e, 0, top);
            const auto width = frontend::widthOf(*e.type);
            if (!first) return self.visitDefault(e);
            const auto kind = first->symbol->kind;
            if (kind == SymbolKind::Parameter || kind == SymbolKind::EnumValue) return;
            // slang looks for the symbol that the expression names.
            const Expression *root = &e;
            while (!root->as_if<ValueExpressionBase>())
                if (auto element = root->as_if<ElementSelectExpression>()) root = &element->value();
                else if (auto part = root->as_if<RangeSelectExpression>()) root = &part->value();
                else root = &root->as<MemberAccessExpression>().value();
            const auto variable = root->as<ValueExpressionBase>().symbol.as_if<ValueSymbol>();
            decided = root->kind == ExpressionKind::NamedValue && variable &&
                      variable->getType().isIntegral() && width <= 64;
            if (!decided) return;
            const auto size = static_cast<slang::bitwidth_t>(widthOf(*variable));
            auto &value = values.try_emplace(variable, slang::SVInt::createFillX(
                                                           size, variable->getType().isSigned()))
                              .first->second;
            for (auto place = first->place; decided && place < first->place + width; ++place) {
                const auto bit = valueOf(Bit{first->symbol, place}, choice);
                const auto at = static_cast<std::int32_t>(place);
                decided = bit.has_value();
                if (bit) value.set(at, at, slang::SVInt(1, *bit, false));
            }
        };
        expr.visit(makeVisitor(
            [&](auto &self, const NamedValueExpression &e) { use(self, e); },
            [&](auto &, const HierarchicalValueExpression &) { decided = false; },
            [&](auto &self, const ElementSelectExpression &e) { use(self, e); },
            [&](auto &self, const RangeSelectExpression &e) { use(self, e); },
            [&](auto &self, const MemberAccessExpression &e) { use(self, e); }));
        if (!decided) return std::nullopt;
        EvalContext context(top);
        for (const auto &[variable, value] : values)
            context.createLocal(variable, value);
        const auto value = expr.eval(context);
        if (!value.isInteger() || value.hasUnknown()) return std::nullopt;
        return static_cast<bool>(value.integer()[static_cast<std::int32_t>(place)]);
    }

    // The bits that all have to have a certain value so that this one has it. Without any it
    // always does. Nothing if it never does, or unless the bit has one driver, which has to be
    // an expression.
    std::optional<std::vector<Term>> termsOf(const Bit &bit, bool value,
                                             const Choice &choice) const {
        if (driversOf(bit) != 1) return std::nullopt;
        const Known known = [&](const Expression &e, std::uint64_t place) {
            return valueOf(e, place, choice);
        };
        for (const auto &one : sources.at(bit.symbol))
            if (bit.place - one.first < one.width && one.value) {
                std::vector<Term> terms;
                const Term whole{one.value, bit.place - one.first + one.from, value};
                return split(whole, terms, known) ? std::optional(terms) : std::nullopt;
            }
        return std::nullopt;
    }
    // The bit that a port or a wire passes on, such as that of the parent for an input.
    std::optional<Bit> before(const Bit &bit) const {
        if (driversOf(bit) != 1) return std::nullopt;
        for (const auto &one : sources.at(bit.symbol))
            if (const auto place = bit.place - one.first; place < one.width && one.port)
                return place + one.from < widthOf(*one.port)
                           ? std::optional(Bit{one.port, place + one.from})
                           : std::nullopt;
        const auto terms = termsOf(bit, true, constants);
        if (!terms || terms->size() != 1 || !terms->front().value) return std::nullopt;
        return bitOf(*terms->front().expr, terms->front().place, top);
    }
    // Call the function with each bit that what drives a bit reads.
    void eachRead(const Bit &bit, const std::function<void(const Bit &)> &use) const {
        const auto it = sources.find(bit.symbol);
        if (it == sources.end()) return;
        auto all = [&](const Expression &e, const Bit &first, std::uint64_t width) {
            if (e.type->isIntegral())
                for (std::uint64_t i = 0; i < width; ++i)
                    use({first.symbol, first.place + i});
        };
        // Follow the whole signal if an index is not constant.
        auto part = [&](auto &self, const auto &e) {
            const auto first = bitOf(e, 0, top);
            if (first && ValueSymbol::isKind(first->symbol->kind))
                all(e, *first, frontend::widthOf(*e.type));
            else
                self.visitDefault(e);
        };
        for (const auto &one : it->second) {
            const auto place = bit.place - one.first;
            if (place >= one.width) continue;
            if (one.port) use({one.port, place + one.from});
            if (one.value)
                one.value->visit(makeVisitor(
                    [&](auto &self, const NamedValueExpression &e) { part(self, e); },
                    [&](auto &self, const HierarchicalValueExpression &e) { part(self, e); },
                    [&](auto &self, const ElementSelectExpression &e) { part(self, e); },
                    [&](auto &self, const RangeSelectExpression &e) { part(self, e); },
                    [&](auto &self, const MemberAccessExpression &e) { part(self, e); }));
        }
    }
    // The bits of the signals in "stable" that the logic in front of a clock reads.
    void selects(const Bit &bit, const std::set<const Symbol *> &stable, std::set<Bit> &seen,
                 std::set<Bit> &found) const {
        if (stable.contains(bit.symbol)) found.insert(bit);
        if (!seen.insert(bit).second) return;
        auto next = [&](const Bit &read) { selects(read, stable, seen, found); };
        if (const auto writer = writerOf(bit))
            for (const auto &event : controls[*writer].events)
                next(event.signal);
        else
            eachRead(bit, next);
    }
    const Bit &outermost(const Bit &bit) const {
        if (auto it = origins.find(bit); it != origins.end()) return it->second;
        // Wires that form a loop lead nowhere.
        std::set<Bit> seen{bit};
        auto last = bit;
        for (auto next = before(last); next && seen.insert(*next).second; next = before(last))
            last = *next;
        return origins.emplace(bit, last).first->second;
    }
    // Whether the process reads the signal of one of its events, also under another name.
    bool isRead(const Control &control, const Bit &event) const {
        auto same = [&](const Symbol *symbol) {
            return ValueSymbol::isKind(symbol->kind) && widthOf(*symbol) == 1 &&
                   outermost({symbol}) == outermost(event);
        };
        std::set<Bit> seen;
        for (std::optional at = event; at && seen.insert(*at).second; at = before(*at))
            if (control.read.contains(at->symbol)) return true;
        return std::ranges::any_of(control.read, same);
    }

    // Whether a process or a property starts at both edges of a signal. A reset has only one.
    bool hasBothEdges(const Control &control, const Bit &signal) const {
        auto starts = [&](bool rising) {
            return std::ranges::any_of(control.events, [&](const Event &event) {
                return event.rising == rising && outermost(event.signal) == outermost(signal);
            });
        };
        return starts(true) && starts(false);
    }

    // The clock of a process or a property. A process reads the value of its reset, but not
    // that of its clock unless it has to tell the edges apart. Nothing if this does not decide it.
    std::optional<Bit> clockOf(const Control &control) const {
        const bool several = control.events.size() > 1 || control.other;
        std::set<Bit> result;
        for (const auto &event : control.events)
            if (!several || hasBothEdges(control, event.signal) ||
                !isRead(control, event.signal))
                result.insert(outermost(event.signal));
        return result.size() == 1 ? std::optional(*result.begin()) : std::nullopt;
    }

    // Call the function with each bit that takes its value from one of those bits.
    void forward(std::map<Bit, std::size_t> &ticks) const {
        std::map<const Symbol *, std::vector<std::pair<const Symbol *, const Source *>>> readers;
        for (const auto &[to, list] : sources)
            for (const auto &one : list) {
                auto add = [&](const Symbol &from) {
                    readers[&Hierarchy::signal(from)].emplace_back(to, &one);
                };
                if (one.port) add(*one.port);
                if (one.value)
                    one.value->visit(makeVisitor(
                        [&](auto &, const NamedValueExpression &e) { add(e.symbol); },
                        [&](auto &, const HierarchicalValueExpression &e) { add(e.symbol); }));
            }
        std::set<const Symbol *> seen;
        std::vector<const Symbol *> rest;
        auto visit = [&](const Symbol *symbol) {
            if (seen.insert(symbol).second) rest.push_back(symbol);
        };
        for (const auto &[bit, clock] : ticks)
            visit(bit.symbol);
        while (!rest.empty()) {
            const auto from = readers.find(rest.back());
            rest.pop_back();
            if (from == readers.end()) continue;
            for (const auto &[to, one] : from->second)
                for (auto place = one->first; place < one->first + one->width; ++place)
                    if (auto it = ticks.find(outermost({to, place})); it != ticks.end()) {
                        ticks.emplace(Bit{to, place}, it->second);
                        visit(to);
                    }
        }
    }
};

// The path of a signal without the top module.
string nameOf(const Symbol &symbol, const Events &events) {
    const auto path = symbol.getHierarchicalPath();
    const auto port = events.portOf(symbol);
    const auto name = path.substr(path.find('.') + 1);
    return port ? *port + "." + name : name;
}

// The same with the indices of a bit.
string nameOf(const Bit &bit, const Events &events) {
    auto name = nameOf(*bit.symbol, events);
    auto type = &bit.symbol->as<ValueSymbol>().getType();
    for (auto place = bit.place; widthOf(*type) > 1;) {
        const bool isArray = type->isPackedArray() || type->isUnpackedArray();
        const auto next = isArray ? type->getArrayElementType() : nullptr;
        const auto width = next ? widthOf(*next) : 1;
        const auto [left, right] = type->getFixedRange();
        const auto index = static_cast<int>(place / width);
        name += "[" +
                std::to_string(type->isUnpackedArray() ? left + (left <= right ? index : -index)
                               : left < right          ? right - index
                                                       : right + index) +
                "]";
        if (!next) break;
        place %= width;
        type = next;
    }
    return name;
}

// The inputs that are clocks and the gated clocks that logic makes from them. If inputs select
// between clocks, each choice of their values gives a tree of its own. The trees share the
// entries that are equal.
struct ClockTree {
    struct Input {
        Bit bit;
        string name;
        bool rises = false, falls = false;
    };
    // An edge of an input, or else that of an entry of "gated".
    struct Edge {
        Bit bit;
        bool rising;
        std::optional<std::size_t> gate = std::nullopt;
        bool operator==(const Edge &) const = default;
    };
    struct Gated {
        Bit bit;
        bool rising;
        Edge source;
        std::vector<Term> enables;
        const Expression *logic;
        // Whether a register makes it instead of logic.
        bool isState = false;
        // The registers between the input and this clock.
        int steps = 0;
        // The choices in which it has this source.
        std::set<std::size_t> choices = {};
        // Whether this is one of several clocks that logic joins, or comes from such a clock.
        bool joins = false, several = false;
        // Whether the source keeps its level, so that this clock never has an edge.
        bool never = false;
        // The entry whose pulses this one ends.
        std::optional<std::size_t> pulse = std::nullopt;
        string hint = "";
    };
    const Events &events;
    const std::set<const Symbol *> &inputs;
    std::vector<Input> found = {};
    std::vector<Gated> gated = {};
    // The registers between the present clock and the one that a process names.
    std::set<Bit> open = {};
    Events::Choice choice = {};
    std::size_t number = 0;
    std::map<Bit, string> hints = {};
    mutable std::set<Bit> joining = {};
    mutable std::map<std::pair<Bit, bool>, std::vector<std::pair<Bit, bool>>> chains = {};

    std::optional<Bit> bitOf(const Term &term) const {
        return frontend::bitOf(*term.expr, term.place, events.top);
    }

    // Whether an edge of the bit can be that of an input.
    bool follows(const Term &term, std::set<Bit> &seen) const {
        const auto from = bitOf(term);
        if (!from) return false;
        const auto &bit = events.outermost(*from);
        if (inputs.contains(bit.symbol) || events.writerOf(bit)) return true;
        if (!seen.insert(bit).second) return false;
        const auto terms = events.termsOf(bit, term.value, choice);
        return terms && (std::ranges::any_of(*terms, [&](const Term &next) {
                             return follows(next, seen);
                         }) || !joined(bit, term.value).empty());
    }

    // The bits from a term to the register or the input behind it if the term is a clock, each
    // with the level that it has after the edge.
    std::vector<std::pair<Bit, bool>> chainOf(const Term &term) const {
        const auto from = bitOf(term);
        if (!from) return {};
        const std::pair first{events.outermost(*from), term.value};
        // Wires that form a loop find an empty chain here.
        const auto [it, isNew] = chains.try_emplace(first);
        if (!isNew) return it->second;
        std::vector result{first};
        if (!inputs.contains(first.first.symbol) && !events.writerOf(first.first))
            if (const auto terms = events.termsOf(first.first, first.second, choice))
                if (const auto place = clockAmong(*terms))
                    std::ranges::copy(chainOf((*terms)[*place]), std::back_inserter(result));
        return chains[first] = result;
    }

    // Whether the term changes only while one of these clocks is at the level before its edge,
    // because registers at the other edge hold it. Later checks see what else it depends on.
    bool isHeld(const Term &term, const std::vector<std::pair<Bit, bool>> &chain,
                std::set<Bit> &seen) const {
        std::set<Bit> path;
        if (!follows(term, path)) return true;
        const auto bit = events.outermost(*bitOf(term));
        if (inputs.contains(bit.symbol) || !seen.insert(bit).second) return false;
        if (const auto writer = events.writerOf(bit)) {
            const auto &control = events.controls[*writer];
            const auto clock = events.clockOf(control);
            return clock && std::ranges::any_of(control.events, [&](const auto &event) {
                return events.outermost(event.signal) == *clock &&
                       std::ranges::contains(chain, std::pair{*clock, !event.rising});
            });
        }
        const auto terms = events.termsOf(bit, term.value, choice);
        return terms && std::ranges::all_of(*terms, [&](const Term &next) {
            return isHeld(next, chain, seen);
        });
    }

    // The only one of these terms that can be the clock of a gate if the others are its enables.
    std::optional<std::size_t> clockAmong(const std::vector<Term> &terms) const {
        std::vector<std::size_t> able, clocks;
        for (std::size_t i = 0; i < terms.size(); ++i)
            if (std::set<Bit> seen; follows(terms[i], seen)) able.push_back(i);
        if (able.size() < 2) return able.empty() ? std::nullopt : std::optional(able[0]);
        for (auto one : able) {
            const auto chain = chainOf(terms[one]);
            if (std::ranges::all_of(able, [&](auto other) {
                    std::set<Bit> seen;
                    return other == one || isHeld(terms[other], chain, seen);
                }))
                clocks.push_back(one);
        }
        return clocks.size() == 1 ? std::optional(clocks[0]) : std::nullopt;
    }

    // The clocks that logic joins to this one, each with the terms that let it through. Empty
    // unless there are several and each side can have a clock.
    std::vector<std::vector<Term>> joined(const Bit &signal, bool value) const {
        const auto &bit = events.outermost(signal);
        // Wires that form a loop join nothing.
        if (!joining.insert(bit).second) return {};
        std::vector<std::vector<Term>> result;
        std::set<Bit> seen{bit};
        const Known known = [&](const Expression &e, std::uint64_t place) {
            return events.valueOf(e, place, choice);
        };
        auto add = [&](auto &self, std::vector<Term> terms) -> bool {
            // A side can have sides itself, also behind a wire.
            while (terms.size() == 1) {
                if (const auto sides = sidesOf(terms[0]); !sides.empty()) {
                    for (const auto &side : sides)
                        if (std::vector<Term> next;
                            split(side, next, known) && !self(self, std::move(next)))
                            return false;
                    return true;
                }
                const auto from = bitOf(terms[0]);
                if (!from) return false;
                const auto &bit = events.outermost(*from);
                // An input alone can just as well be data.
                if (inputs.contains(bit.symbol)) return false;
                if (events.writerOf(bit)) break;
                if (!seen.insert(bit).second) return false;
                auto next = events.termsOf(bit, terms[0].value, choice);
                // The gate behind the wire is a clock of its own.
                if (!next || next->size() != 1 ||
                    (sidesOf(next->front()).empty() && !bitOf(next->front())))
                    break;
                terms = std::move(*next);
            }
            result.push_back(std::move(terms));
            return std::ranges::any_of(result.back(), [&](const Term &term) {
                std::set<Bit> path;
                return follows(term, path);
            });
        };
        auto terms = events.termsOf(bit, value, choice);
        if (!terms || terms->size() != 1 || sidesOf(terms->front()).empty() ||
            !add(add, std::move(*terms)) || result.size() < 2)
            result.clear();
        joining.erase(bit);
        return result;
    }

    // Whether several inputs of the top can make the edge.
    bool hasInputs(const std::vector<Term> &terms) const {
        return std::ranges::count_if(terms, [&](const Term &term) {
                   const auto bit = bitOf(term);
                   return bit && inputs.contains(events.outermost(*bit).symbol);
               }) > 1;
    }

    // The inputs and registers whose edges a clock can have with the present choice, each with the
    // level that makes the clock rise. None if it is constant, and nothing if several clocks
    // are left.
    using Sources = std::set<std::pair<Bit, bool>>;
    std::optional<Sources> sourcesOf(const Bit &signal, std::set<Bit> &seen) const {
        const auto &bit = events.outermost(signal);
        if (events.valueOf(bit, choice)) return Sources{};
        if (inputs.contains(bit.symbol) || events.writerOf(bit)) return Sources{{bit, true}};
        if (!seen.insert(bit).second) return std::nullopt;
        const auto terms = events.termsOf(bit, true, choice);
        const auto place = terms ? clockAmong(*terms) : std::nullopt;
        const auto from = place ? bitOf((*terms)[*place]) : std::nullopt;
        const auto behind = from ? sourcesOf(*from, seen) : std::nullopt;
        if (!behind || (*terms)[*place].value) return behind;
        Sources result;
        for (const auto &[source, level] : *behind)
            result.emplace(source, !level);
        return result;
    }

    // What --stable can hold so that a clock with several sources has only one of them for each
    // value, as in a multiplexer: the smallest set of signals. A gate has just one source, so a
    // missing latch does not count.
    const string &hint(const Bit &clock) {
        const auto [it, isNew] = hints.try_emplace(events.outermost(clock));
        if (isNew) it->second = hintFor(it->first);
        return it->second;
    }
    string hintFor(const Bit &clock) {
        constexpr std::size_t most = 10, together = 3, mostBits = 8;
        std::set<Bit> clocks;
        for (const auto &control : events.controls)
            for (const auto &event : control.events)
                clocks.insert(events.outermost(event.signal));
        // The signals in front of the clock, the nearest ones first, with the bits that it reads.
        std::vector<std::pair<const Symbol *, std::vector<Bit>>> signals;
        std::vector<Bit> open{clock};
        std::set<Bit> seen{clock};
        for (std::size_t i = 0; i < open.size() && i < 256; ++i)
            events.eachRead(open[i], [&](const Bit &read) {
                const auto bit = events.outermost(read);
                if (events.valueOf(bit, choice) || !seen.insert(bit).second) return;
                if (!inputs.contains(bit.symbol) && !events.writerOf(bit)) open.push_back(bit);
                if (clocks.contains(bit) || !bit.symbol->as<ValueSymbol>().getType().isIntegral())
                    return;
                auto known = std::ranges::find(signals, bit.symbol, [](auto &one) {
                    return one.first;
                });
                if (known != signals.end()) known->second.push_back(bit);
                else if (signals.size() < most) signals.push_back({bit.symbol, {bit}});
            });
        const auto present = choice;
        std::vector<std::size_t> set;
        // This looks at so few values that even a large design needs no time for it.
        unsigned rest = 4096;
        auto decides = [&] {
            std::vector<Bit> bits;
            for (auto one : set)
                bits.insert(bits.end(), signals[one].second.begin(), signals[one].second.end());
            if (bits.size() > mostBits || rest < 1u << bits.size()) return false;
            rest -= 1u << bits.size();
            Sources sources;
            bool decided = true;
            for (unsigned value = 0; decided && value < 1u << bits.size(); ++value) {
                choice = {present.values};
                chains.clear();
                for (std::size_t i = 0; i < bits.size(); ++i)
                    choice.values.emplace(bits[i], value >> i & 1);
                std::set<Bit> path;
                const auto found = sourcesOf(clock, path);
                decided = found.has_value();
                if (found) sources.insert(found->begin(), found->end());
            }
            choice = present;
            chains.clear();
            return decided && sources.size() > 1;
        };
        std::vector<std::vector<std::size_t>> found;
        auto search = [&](auto &self, std::size_t first, std::size_t count) -> void {
            if (!count && decides()) found.push_back(set);
            for (auto i = first; count && i + count <= signals.size(); ++i) {
                set.push_back(i);
                self(self, i + 1, count - 1);
                set.pop_back();
            }
        };
        for (std::size_t count = 1; found.empty() && count <= together; ++count)
            search(search, 0, count);
        if (found.empty()) return "";
        // In "a ^ b" each of them could be the clock. Signals that only lead to the first ones
        // are no other choice.
        std::set<const Symbol *> behind;
        std::set<Bit> path;
        auto follow = [&](auto &self, const Bit &read) -> void {
            const auto &bit = events.outermost(read);
            if (!path.insert(bit).second) return;
            behind.insert(bit.symbol);
            if (events.writerOf(bit)) return;
            events.eachRead(bit, [&](const Bit &next) { self(self, next); });
        };
        for (auto one : found.front())
            for (const auto &bit : signals[one].second)
                follow(follow, bit);
        for (const auto &other : found)
            for (auto one : other)
                if (!behind.contains(signals[one].first)) return "";
        std::set<string> names;
        for (auto one : found.front())
            for (const auto &bit : signals[one].second)
                names.merge(decidedBy(bit));
        string result;
        for (const auto &name : names)
            result += (result.empty() ? "; --stable can hold what selects it: " : ", ") + name;
        return result;
    }

    // The inputs of the top if only a few of them decide a bit, and otherwise its own signal.
    std::set<string> decidedBy(const Bit &bit) const {
        std::set<string> names;
        std::set<Bit> seen{bit};
        std::vector<Bit> open{bit};
        while (!open.empty()) {
            const auto one = open.back();
            open.pop_back();
            if (inputs.contains(one.symbol)) {
                names.insert(nameOf(*one.symbol, events));
            } else {
                const auto count = open.size();
                bool found = false;
                if (!events.writerOf(one))
                    events.eachRead(one, [&](const Bit &read) {
                        found = true;
                        const auto &next = events.outermost(read);
                        if (seen.insert(next).second) open.push_back(next);
                    });
                if (!found && open.size() == count) return {nameOf(*bit.symbol, events)};
            }
            if (names.size() > 3 || seen.size() > 64) return {nameOf(*bit.symbol, events)};
        }
        return names;
    }

    // Whether something in the expression can have the edges of an input.
    bool reads(const Term &term) const {
        bool result = false;
        term.expr->visit(makeVisitor([&](auto &, const ValueExpressionBase &e) {
            std::set<Bit> seen;
            result = result || follows({&e, 0, true}, seen);
        }));
        return result;
    }

    // The present choice gives a clock several edges if logic joins it from several clocks, and
    // none if the signal keeps its level.
    std::vector<Edge> add(const Bit &signal, bool rising) {
        const auto bit = events.outermost(signal);
        const auto name = nameOf(bit, events);
        require(events.driversOf(bit) <= 1, "expected one driver of the clock " + name);
        if (inputs.contains(bit.symbol)) {
            Place place(bit.symbol->location);
            require(bit.symbol->as<ValueSymbol>().getType().isIntegral(),
                    "expected a packed vector of clocks: " + string(bit.symbol->name));
            auto it = std::ranges::find(found, bit, &Input::bit);
            if (it == found.end()) it = found.insert(found.end(), {bit, name});
            (rising ? it->rises : it->falls) = true;
            return {Edge{bit, rising}};
        }
        if (const auto writer = events.writerOf(bit)) return addState(bit, rising, *writer);
        if (events.valueOf(bit, choice)) return {};
        auto isClock = [&](const Term &term) {
            std::set<Bit> seen{bit};
            return follows(term, seen);
        };
        if (const auto sides = joined(bit, rising);
            !sides.empty() && std::ranges::none_of(sides, [&](auto &side) {
                return hasInputs(side);
            })) {
            std::vector<Edge> result;
            for (auto terms : sides) {
                Place place(terms.front().expr->sourceRange);
                const auto at = clockAmong(terms);
                require(at.has_value(), needsLatch(name, at ? "" : hint(bit)));
                const auto clock = terms[*at];
                terms.erase(terms.begin() + static_cast<std::ptrdiff_t>(*at));
                const auto sources = add(*bitOf(clock), clock.value);
                require(sources.size() == 1 && !several(sources[0]) && !isNever(sources[0]),
                        "expected sources with one clock each for the clock " + name);
                Gated entry{bit, rising, sources[0], std::move(terms), clock.expr};
                entry.joins = true;
                entry.hint = hint(bit);
                const auto edge = enter(std::move(entry));
                if (!std::ranges::contains(result, edge)) result.push_back(edge);
                needsLevel(sources[0]);
            }
            return result;
        }
        std::vector<Term> enables;
        std::vector<Term> clocks;
        const auto terms = events.termsOf(bit, rising, choice).value_or(std::vector<Term>{});
        const auto only = clockAmong(terms);
        for (std::size_t i = 0; i < terms.size(); ++i)
            ((only ? i == *only : isClock(terms[i])) ? clocks : enables).push_back(terms[i]);
        const auto stopped = clocks.empty() ? held(bit, rising) : std::nullopt;
        // Behind a gate that stops with its clock the level depends on what its latch holds. It
        // is no enable, and a further gate needs its latch at this one.
        auto isQuiet = [&](const Term &term) {
            std::set<Bit> seen{bit};
            return isStopped(term, seen);
        };
        if (clocks.empty() && !stopped)
            if (const auto it = std::ranges::find_if(enables, isQuiet); it != enables.end()) {
                clocks.push_back(*it);
                enables.erase(it);
            }
        const auto others = events.termsOf(bit, !rising, choice);
        if (clocks.empty() && !stopped && others &&
            (std::ranges::any_of(*others, isClock) || held(bit, !rising) ||
             std::ranges::any_of(*others, isQuiet)))
            return addEnds(bit, rising);
        const bool several = clocks.empty() && std::ranges::any_of(enables, [&](const Term &term) {
            return reads(term);
        });
        const auto ending = clocks.size() == 1 || stopped ? "" : hint(bit);
        require(!clocks.empty() || stopped,
                noInput + name + (several && ending.empty()
                                      ? "; --stable can hold signals that select it" : ending));
        const auto logic = std::ranges::find_if(events.sources.at(bit.symbol), [&](auto &one) {
                               return bit.place - one.first < one.width;
                           })->value;
        Place place(logic->sourceRange);
        require(clocks.size() == 1 || stopped, needsLatch(name, ending));
        std::vector<Edge> result;
        for (const auto &source : stopped
                                      ? std::vector{never(*bitOf(*stopped), stopped->value)}
                                      : add(*bitOf(clocks[0]), clocks[0].value))
            result.push_back(enter({bit, rising, source, enables, logic}));
        return result;
    }

    // The edge at which the pulses of a gate end. By then the gate can already take the next
    // enable, so only what it has let through before counts.
    std::vector<Edge> addEnds(const Bit &bit, bool rising) {
        std::vector<Edge> result;
        for (const auto &begin : add(bit, !rising)) {
            if (isNever(begin)) {
                result.push_back(never(bit, rising));
                continue;
            }
            const auto &gate = gated.at(begin.gate.value());
            const auto source = gate.source;
            const auto logic = gate.logic;
            Place place(logic->sourceRange);
            require(!several(begin), "only @(" + string(rising ? "negedge " : "posedge ") +
                                         nameOf(bit, events) + ") is supported");
            const auto back = add(source.bit, !source.rising);
            Gated entry{bit, rising, back.at(0), {}, logic};
            entry.pulse = begin.gate;
            result.push_back(enter(std::move(entry)));
        }
        return result;
    }

    bool several(const Edge &edge) const { return edge.gate && gated[*edge.gate].several; }
    bool isNever(const Edge &edge) const { return edge.gate && gated[*edge.gate].never; }

    // The other clocks of a joined one count only while this one is low, so both edges of the
    // input behind it belong to the design.
    void needsLevel(Edge edge) {
        while (edge.gate && !gated[*edge.gate].isState)
            edge = Edge(gated[*edge.gate].source);
        if (edge.gate || !edge.bit.symbol) return;
        auto &input = *std::ranges::find(found, edge.bit, &Input::bit);
        input.rises = input.falls = true;
    }

    // The input of a gate that is a clock for other choices, and for this one keeps the level at
    // which the gate passes its enables on. These need a latch all the same.
    std::optional<Term> held(const Bit &bit, bool rising) const {
        std::optional<Term> result;
        const auto terms = events.termsOf(bit, rising, events.constants);
        for (const auto &term : terms.value_or(std::vector<Term>{})) {
            const auto from = bitOf(term);
            if (!from || events.valueOf(*from, choice) != term.value) continue;
            std::set<Bit> seen, reached;
            events.selects(*from, inputs, seen, reached);
            if (std::ranges::all_of(reached, [&](const Bit &one) {
                    return choice.values.contains(one);
                }))
                continue;
            if (result) return std::nullopt;
            result = term;
        }
        return result;
    }

    // Whether the term is a clock for other choices that never changes for this one, although
    // its level is not known.
    bool isStopped(const Term &term, std::set<Bit> &seen) const {
        const auto from = bitOf(term);
        if (!from) return false;
        const auto &bit = events.outermost(*from);
        if (inputs.contains(bit.symbol) || events.writerOf(bit) || !seen.insert(bit).second)
            return false;
        if (held(bit, term.value)) return true;
        const auto terms = events.termsOf(bit, term.value, choice);
        return terms && std::ranges::any_of(*terms, [&](const Term &next) {
                   return isStopped(next, seen);
               });
    }

    // A clock that keeps its level for this choice.
    Edge never(const Bit &bit, bool rising) {
        return enter({events.outermost(bit), rising, {Bit{nullptr}, true}, {}, nullptr});
    }

    // A register that is a clock changes at the edges of the process that assigns it.
    std::vector<Edge> addState(const Bit &bit, bool rising, std::size_t writer) {
        const auto &control = events.controls[writer];
        const auto name = nameOf(bit, events);
        const auto clock = events.clockOf(control);
        require(clock.has_value(), "expected a clock and one asynchronous reset");
        require(open.insert(bit).second, "a clock cannot depend on itself: " + name);
        require(!events.hasBothEdges(control, *clock),
                "expected one edge of a clock for the process that assigns the clock " + name);
        const auto event = std::ranges::find_if(control.events, [&](const auto &one) {
            return events.outermost(one.signal) == *clock;
        });
        auto sources = add(*clock, event->rising);
        open.erase(bit);
        // The register keeps its value, but its first value and its reset can still make edges.
        if (sources.empty()) sources.push_back(never(*clock, event->rising));
        std::vector<Edge> result;
        for (const auto &source : sources)
            result.push_back(enter({bit, rising, source, {}, nullptr, true}));
        return result;
    }

    Edge enter(Gated entry) {
        if (entry.source.gate) {
            entry.steps = gated[*entry.source.gate].steps;
            entry.never = gated[*entry.source.gate].never;
            entry.several = gated[*entry.source.gate].several;
        } else {
            entry.never = !entry.source.bit.symbol;
        }
        entry.steps += entry.isState;
        entry.several = entry.several || entry.joins;
        auto it = std::ranges::find_if(gated, [&](const Gated &one) {
            return one.bit == entry.bit && one.rising == entry.rising && one.joins == entry.joins &&
                   one.source == entry.source && one.enables == entry.enables &&
                   one.pulse == entry.pulse;
        });
        if (it == gated.end()) it = gated.insert(gated.end(), std::move(entry));
        it->choices.insert(number);
        return {it->bit, it->rising, static_cast<std::size_t>(it - gated.begin())};
    }

    static inline const string noInput = "expected an input of the top module as a clock: ";
};
} // namespace

string needsLatch(const string &clock, const string &hint) {
    return "expected a latch that holds the enable of the gated clock " + clock + hint;
}

// A single clock is the input that appears in every event with an edge. An asynchronous reset
// can do so as well, but its processes also read its value. Without such an input each process
// and each property names its own clock.
void Hierarchy::findClock(const Scope &top) {
    Events events(top.asSymbol(), inputs, nets, interfaces);
    for (const auto &name : held) {
        const auto input = std::ranges::find_if(inputs, [&](auto symbol) {
            return nameOf(*symbol, events) == name;
        });
        const auto symbol = input != inputs.end() ? *input : find(name);
        require(symbol, "--stable expects a signal of the design, not " + name);
        require(symbol->as<ValueSymbol>().getType().isIntegral(),
                "--stable cannot hold an unpacked array: " + name);
        stable.insert(symbol);
        if (input != inputs.end()) continue;
        require(!nets.canFloat(*symbol) && !nets.isShared(*symbol) && !outside.contains(symbol),
                "--stable cannot hold a net that can be Z or has several drivers: " + name);
        fixed.insert(symbol);
        aliases.emplace(symbol, name + string(driver));
        events.fix(*symbol);
    }
    std::set<Bit> common;
    for (bool first = true; const auto &control : events.controls) {
        std::set<Bit> here;
        for (const auto &event : control.events)
            if (const auto &bit = events.outermost(event.signal); inputs.contains(bit.symbol))
                here.insert(bit);
        if (std::exchange(first, false))
            common = here;
        else
            std::erase_if(common, [&](const auto &bit) { return !here.contains(bit); });
    }
    auto named = [&] {
        return std::ranges::find(common, "clk", [](const Bit &bit) { return bit.symbol->name; });
    };
    if (named() == common.end())
        for (const auto &control : events.controls)
            for (const auto &event : control.events)
                if (const auto &bit = events.outermost(event.signal);
                    common.contains(bit) && events.isRead(control, event.signal))
                    common.erase(bit);
    ClockTree tree{events, inputs};
    // The clocks of all processes and properties, with the place of the first one.
    std::vector<std::tuple<Bit, bool, slang::SourceRange>> wanted;
    // The edges of each signal in the events, also with the place of the first one.
    std::map<Bit, std::vector<std::pair<bool, slang::SourceRange>>> edges;
    for (const auto &control : events.controls)
        for (const auto &event : control.events)
            if (auto &all = edges[events.outermost(event.signal)];
                !std::ranges::contains(all | std::views::keys, event.rising))
                all.emplace_back(event.rising, control.place);
    auto use = [&](const Bit &bit) {
        // Each signal counts once.
        for (const auto &[rising, place] : std::exchange(edges[bit], {}))
            wanted.emplace_back(bit, rising, place);
    };
    if (auto it = named(); it != common.end()) {
        use(*it);
    } else if (common.size() == 1) {
        use(*common.begin());
    } else if (events.controls.empty()) {
        // Combinational logic alone has no clock. Each sample is a value for all inputs. The
        // only entry has no name and no input.
        clocks.push_back({""});
        bits.push_back(Bit{nullptr});
        modes.push_back(0);
        modeCount = 1;
        return;
    } else {
        require(common.empty(), "expected one input as the clock of all processes and properties");
        for (const auto &control : events.controls) {
            const auto bit = events.clockOf(control);
            const bool isOther = !bit && control.other;
            Place place(isOther ? *control.other : control.place);
            require(!isOther, "expected a signal");
            require(!control.events.empty(), "expected posedge or negedge of a clock");
            require(bit.has_value(), "expected a clock and one asynchronous reset");
            use(*bit);
        }
    }
    std::set<Bit> seen, chosen;
    if (!stable.empty())
        for (const auto &[bit, rising, range] : wanted) {
            Place place(range);
            require(!stable.contains(bit.symbol),
                    "--stable cannot hold the clock " + nameOf(bit, events));
            events.selects(bit, stable, seen, chosen);
        }
    selects.assign(chosen.begin(), chosen.end());
    require(selects.size() <= 8, "at most 8 bits of the signals of --stable can select clocks");
    std::vector<bool> hasEdge(wanted.size());
    const auto choices = std::size_t{1} << selects.size();
    for (; tree.number < choices; ++tree.number) {
        tree.choice = {};
        tree.chains.clear();
        for (std::size_t i = 0; i < selects.size(); ++i)
            tree.choice.values.emplace(selects[i], tree.number >> (selects.size() - 1 - i) & 1);
        for (std::size_t i = 0; i < wanted.size(); ++i) {
            const auto &[bit, rising, range] = wanted[i];
            Place place(range);
            for (const auto &edge : tree.add(bit, rising))
                if (!edge.gate || !tree.gated[*edge.gate].never) hasEdge[i] = true;
        }
    }
    for (std::size_t i = 0; i < wanted.size(); ++i) {
        const auto &[bit, rising, range] = wanted[i];
        Place place(range);
        require(hasEdge[i], ClockTree::noInput + nameOf(bit, events));
    }
    // Choices with the same clocks belong to one mode.
    std::map<std::vector<bool>, std::size_t> kinds;
    for (std::size_t i = 0; i < choices; ++i) {
        std::vector<bool> kind;
        for (const auto &one : tree.gated)
            kind.push_back(one.choices.contains(i));
        modes.push_back(kinds.try_emplace(std::move(kind), kinds.size()).first->second);
    }
    modeCount = kinds.size();
    require(modeCount <= 16, "the signals of --stable select between more than 16 clock trees");
    auto add = [&](const Bit &bit, Clock clock) {
        ticks.emplace(bit, clocks.size());
        clocks.push_back(std::move(clock));
        bits.push_back(bit);
        return clocks.size() - 1;
    };
    std::ranges::sort(tree.found, {}, &ClockTree::Input::name);
    for (const auto &[bit, name, rises, falls] : tree.found) {
        Clock clock{name};
        if (const auto width = Events::widthOf(*bit.symbol); width > 1)
            clock.vector = {nameOf(*bit.symbol, events), static_cast<unsigned>(width),
                            static_cast<unsigned>(bit.place)};
        for (const bool rising : {true, false})
            if (rising ? rises || !falls : falls) {
                clock.rising = rising;
                add(bit, clock);
            }
    }
    // What a process at a clock from a register reads depends on the other clocks of the mode.
    std::map<std::pair<std::size_t, std::size_t>, std::size_t> entries;
    for (std::size_t i = 0; i < tree.gated.size(); ++i) {
        const auto &one = tree.gated[i];
        std::set<std::size_t> here;
        for (auto number : one.choices)
            here.insert(modes[number]);
        auto enter = [&](std::set<std::size_t> own) {
            const auto &source = one.source;
            const auto from = source.gate
                              ? entries.at({*source.gate, *own.begin()})
                              : one.never ? 0
                                          : edgeOf(ticks.at(source.bit), source.rising).value();
            if (!one.isState && gates.contains(from)) gates.at(from).passes = true;
            for (auto mode : own)
                entries.emplace(std::pair{i, mode}, clocks.size());
            gates.emplace(clocks.size(),
                          Gate{from, one.enables, one.logic,
                               one.isState ? std::optional(one.bit) : std::nullopt, own, false,
                               one.never && !source.gate, one.joins,
                               one.pulse ? std::optional(entries.at({*one.pulse, *own.begin()}))
                                         : std::nullopt, one.hint});
            add(one.bit, {"", one.rising});
        };
        // Which other clocks a joined one has depends on the mode as well.
        if (one.steps || one.several)
            for (auto mode : here)
                enter({mode});
        else
            enter(here);
    }
    for (std::size_t i = 0; i < clocks.size(); ++i)
        for (std::size_t j = 0; j < clocks.size(); ++j)
            if (bits[i] == bits[j] && clocks[i].rising != clocks[j].rising &&
                modesOf(i) == modesOf(j))
                clocks[i].other = j;
    for (const auto &control : events.controls)
        for (const auto &event : control.events) {
            const auto &bit = events.outermost(event.signal);
            const auto clock = ticks.find(bit);
            if (clock == ticks.end() || bit == event.signal) continue;
            if (const auto edge = edgeOf(clock->second, event.rising))
                for (auto one : variantsOf(*edge))
                    if (gates.contains(one)) gates.at(one).passes = true;
        }
    events.forward(ticks);
    // A gated clock has the shortest of its names, such as that of the wire behind an output.
    for (const auto &[bit, clock] : ticks) {
        if (!gates.contains(clock)) continue;
        const auto name = nameOf(bit, events);
        auto order = [](const string &text) {
            return std::tuple(std::ranges::count(text, '.'), text.size(), text);
        };
        const auto &old = clocks[clock].name;
        const auto best = old.empty() || order(name) < order(old) ? name : old;
        for (std::size_t i = 0; i < clocks.size(); ++i)
            if (bits[i] == bits[clock]) clocks[i].name = best;
    }
    for (const auto &[bit, clock] : ticks)
        if (Events::widthOf(*bit.symbol) == 1 && !hasValue(clock))
            aliases.emplace(bit.symbol, clocks[clock].name);
}

void Hierarchy::checkPort(const PortSymbol &p) {
    Place place(p.location);
    // The port of an older style has the name of a signal that the module declares separately.
    require(p.internalSymbol && p.internalSymbol->name == p.name &&
                (p.direction == ArgumentDirection::In || p.direction == ArgumentDirection::Out ||
                 p.direction == ArgumentDirection::InOut),
            "only simple input, output and inout ports");
    require(p.direction != ArgumentDirection::InOut ||
                (Nets::isWire(*p.internalSymbol) && p.getType().isIntegral()),
            "expected a simple wire without unpacked dimensions as an inout port");
    ident(p.name);
    // An input only has a value for the case that nothing is connected.
    if (p.hasInitializer() && p.direction == ArgumentDirection::Out)
        outputsWithValue.emplace(p.internalSymbol, &p);
}

const Expression *Hierarchy::firstValueOf(const ValueSymbol &variable) const {
    const auto port = outputsWithValue.find(&variable);
    return port == outputsWithValue.end() ? variable.getInitializer()
                                          : port->second->getInitializer();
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
            // Nothing reads an output that is left open. An inout port is a net of its own then.
            require(p->direction != ArgumentDirection::In,
                    "unconnected input: " + string(p->name));
            continue;
        }
        Place connected(e->sourceRange);
        if (p->direction == ArgumentDirection::In) {
            // Every signal in an event is a clock or a reset, so any other port is data.
            if (!isClock(*p->internalSymbol)) childInputs.emplace(p->internalSymbol, e);
            continue;
        }
        // Keep one state value, with the parent's visible name, if both sides agree. A process
        // at a clock from a register can see one of them change before the other.
        auto a = e->as_if<AssignmentExpression>();
        require(a, "expected a signal for the output " + string(p->name));
        if (nets.isInout(*p->internalSymbol)) {
            require(widthOf(*a->left().type) == widthOf(p->getType()),
                    p->direction == ArgumentDirection::InOut
                        ? "expected a signal with the same width at the inout port " +
                              string(p->name)
                        : "expected a net with the same width at the output that shares it: " +
                              string(p->name));
            if (!isClock(*p->internalSymbol)) childInputs.emplace(p->internalSymbol, &a->left());
            if (nets.isDriven(*p->internalSymbol)) inouts.emplace(p->internalSymbol, a);
            continue;
        }
        // The clock tree has checked what drives such a signal, and nothing reads its other bits.
        if (drivesClocks(a->left())) continue;
        auto dest = a->left().as_if<NamedValueExpression>();
        if (!dest || isClock(*p->internalSymbol) || hasStates() || nets.isShared(dest->symbol) ||
            isFixed(dest->symbol) || isFixed(*p->internalSymbol) ||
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

void Hierarchy::collect(const Scope &scope, const string &path) {
    require(paths.emplace(&scope, path).second, "repeated elaborated scope");
    for (const auto &s : scope.members()) {
        if (s.kind == SymbolKind::Port || s.kind == SymbolKind::InterfacePort ||
            s.kind == SymbolKind::Modport || s.kind == SymbolKind::StatementBlock ||
            s.kind == SymbolKind::Genvar)
            continue;
        if (!eachScope(s, path, [&](const Scope &inside, const string &name, auto child) {
                if (child) connect(*child);
                collect(inside, name);
            }))
            members.push_back(&s);
    }
}

// The signal with this path below the top, or null.
const Symbol *Hierarchy::find(const string &name) const {
    const Symbol *result = nullptr;
    auto look = [&](auto &self, const Scope &scope, const string &path) -> void {
        for (const auto &s : scope.members()) {
            if ((s.kind == SymbolKind::Variable || s.kind == SymbolKind::Net) &&
                name == path + string(s.name))
                result = &s;
            // Other scopes can have names that the checker does not accept.
            if (!result && name.starts_with(path + string(s.name)))
                eachScope(s, path, [&](const Scope &inside, const string &next, auto) {
                    if (!result && name.starts_with(next)) self(self, inside, next);
                });
        }
    };
    look(look, root->as<InstanceBodySymbol>(), "");
    for (const auto &[port, symbol] : interfaces)
        eachInstance(*symbol->getConnection().first, port,
                     [&](const InstanceSymbol &one, const string &path) {
                         look(look, one.body, path + ".");
                     });
    return result;
}

// An interface at the top gets its own input ports from outside, and what the modport lists as an
// input as well, unless the interface drives it itself.
void Hierarchy::fromOutside(const InstanceSymbol &interface, std::string_view modport) {
    for (auto symbol : interface.body.getPortList()) {
        auto port = symbol->as_if<PortSymbol>();
        require(port, "expected a simple port of an interface");
        checkPort(*port);
        require(port->direction != ArgumentDirection::InOut,
                "only inputs and outputs in an interface at the top");
        if (port->direction == ArgumentDirection::In) inputs.insert(port->internalSymbol);
    }
    std::set<const Symbol *> driven;
    auto drive = [&](const Expression &left) {
        left.visit(makeVisitor([&](auto &, const ValueExpressionBase &e) {
            driven.insert(&signal(e.symbol));
        }));
    };
    interface.body.visit(makeVisitor(
        [&](auto &self, const AssignmentExpression &e) {
            drive(e.left());
            self.visitDefault(e);
        },
        [&](auto &self, const NetSymbol &net) {
            if (net.getInitializer()) driven.insert(&net);
            self.visitDefault(net);
        }));
    for (const auto &entry : interface.body.find(modport)->as<ModportSymbol>().members())
        if (auto port = entry.as_if<ModportPortSymbol>()) {
            Place place(port->location);
            require(port->direction == ArgumentDirection::In ||
                        port->direction == ArgumentDirection::Out,
                    "only inputs and outputs in the modport of an interface at the top");
            const auto &inside = signal(*port);
            if (port->direction == ArgumentDirection::In && !driven.contains(&inside))
                inputs.insert(&inside);
        }
}

void Hierarchy::read(const Scope &top) {
    root = &top.asSymbol();
    std::vector<const InstanceSymbol *> connected;
    for (const auto &port : top.membersOfType<InterfacePortSymbol>())
        if (auto instance = port.getConnection().first)
            eachInstance(*instance, "", [&](const InstanceSymbol &one, const string &) {
                connected.push_back(&one);
            });
    nets.read(top, connected);
    for (const auto &s : top.members()) {
        Place place(s.location);
        if (auto port = s.as_if<InterfacePortSymbol>()) {
            // slang makes an interface of its own for each such port of the top.
            const auto [instance, modport] = port->getConnection();
            require(instance && modport,
                    "expected a modport for the interface at the top: " + string(port->name));
            interfaces.emplace(ident(port->name), port);
            eachInstance(*instance, "", [&](const InstanceSymbol &one, const string &) {
                fromOutside(one, modport->name);
            });
        }
        if (auto p = s.as_if<PortSymbol>()) {
            checkPort(*p);
            if (p->direction == ArgumentDirection::InOut) outside.insert(p->internalSymbol);
            if (p->direction != ArgumentDirection::Out && !nets.isDriven(*p->internalSymbol))
                inputs.insert(p->internalSymbol);
        }
    }
    findClock(top);
    for (const auto &[bit, clock] : ticks)
        if (outside.contains(bit.symbol)) {
            Place place(bit.symbol->location);
            require(false, "an inout port of the top cannot be a clock: " +
                               string(bit.symbol->name));
        }
    collect(top, "");
    for (const auto &[name, port] : interfaces)
        eachInstance(*port->getConnection().first, name,
                     [&](const InstanceSymbol &one, const string &path) {
                         collect(one.body, path + ".");
                     });
}
} // namespace native::frontend
