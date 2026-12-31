// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "budget.hpp"
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <filesystem>
#include <map>
#include <optional>
#include <set>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <variant>
#include <vector>

namespace native {

// Expressions own their data. No slang AST or solver object survives in the model.
struct BitType {
    unsigned width;
    bool isSigned;
    int left = 0, right = 0;
};

using ExprId = std::size_t;
struct Literal {
    // Raw bit pattern in unsigned decimal, including for signed constants.
    std::string decimal;
};
struct Unary {
    enum Op { Not, Convert, SignExtend, Past, Negate, Invert, ReduceAnd, ReduceOr, ReduceXor } op;
    ExprId operand;
};
struct Binary {
    enum Op {
        And,
        Or,
        Equal,
        NotEqual,
        Add,
        Subtract,
        BitAnd,
        BitOr,
        BitXor,
        Less,
        LessEqual,
        Greater,
        GreaterEqual,
        Multiply,
        // The divisor is a constant other than 0.
        Divide,
        Remainder,
        // The right operand has its own width and is unsigned.
        ShiftLeft,
        ShiftRight,
        ShiftRightSigned
    } op;
    ExprId left, right;
};
// The place of the lowest selected bit. It is the distance of the selector from "right",
// which is the rightmost declared index for a single bit.
struct BitIndex {
    ExprId selector;
    int right;
    bool ascending;
};
struct Select {
    ExprId operand;
    unsigned offset;
    std::optional<BitIndex> index = std::nullopt;
};
struct Concat {
    std::vector<ExprId> parts;
    unsigned repeat = 1;
};
struct Mux {
    ExprId condition, yes, no;
};
// Any value at each sample, for the read or the literal at this position in
// Model::outsideReads.
struct Unknown {
    std::size_t read;
};
// The value that the operand had "back" samples earlier, and false before sample "first".
struct Since {
    ExprId operand;
    int back, first;
};
// The first operand before sample "first", which is the number of samples that the other one
// reads back. The clock had no edge that long ago.
struct Early {
    ExprId before, after;
    int first;
};
// The condition of a disable iff does not cancel an attempt at this sample, or between the
// last one and this one if the attempt did not start here.
struct Calm {
    ExprId condition;
    bool readsState, start;
};
// A word of a memory, with the index in each dimension. As an expression it reads a memory of
// Model::large, and every index has to select a word where the value matters.
struct Access {
    std::string memory;
    std::vector<std::variant<int, ExprId>> indices;
};
struct Expr {
    BitType type;
    std::variant<bool, std::string, Literal, Unary, Binary, Select, Concat, Mux, Unknown, Since,
                 Early, Calm, Access>
        value;
};

// Calls the function with each direct operand. It can change those of an expression that is
// not constant.
template <typename E, typename F> void eachOperand(E &expr, F visit) {
    if (auto u = std::get_if<Unary>(&expr.value)) {
        visit(u->operand);
    } else if (auto b = std::get_if<Binary>(&expr.value)) {
        visit(b->left);
        visit(b->right);
    } else if (auto s = std::get_if<Select>(&expr.value)) {
        visit(s->operand);
        if (s->index) visit(s->index->selector);
    } else if (auto c = std::get_if<Concat>(&expr.value)) {
        for (auto &part : c->parts)
            visit(part);
    } else if (auto m = std::get_if<Mux>(&expr.value)) {
        visit(m->condition);
        visit(m->yes);
        visit(m->no);
    } else if (auto since = std::get_if<Since>(&expr.value)) {
        visit(since->operand);
    } else if (auto early = std::get_if<Early>(&expr.value)) {
        visit(early->before);
        visit(early->after);
    } else if (auto calm = std::get_if<Calm>(&expr.value)) {
        visit(calm->condition);
    } else if (auto access = std::get_if<Access>(&expr.value)) {
        for (auto &index : access->indices)
            if (auto id = std::get_if<ExprId>(&index)) visit(*id);
    }
}

// The result of === or !== or $isunknown, which can tell an X from 0 and 1. The place is that in
// the source.
struct Comparison {
    ExprId result, left, right;
    std::string place;
};

struct Model;
// Tells which values can be X in simulation although every input has a value.
class Uncertain {
    const Model &model;
    // Why a register can be X.
    std::map<std::string, std::string> registers;
    // The same for the values asked for so far, or null.
    std::unordered_map<ExprId, const std::string *> known;
    // The same for each entry of outsideReads, empty if both of its values are known.
    std::deque<std::string> reads;
    const std::string *cause(std::size_t read);

  public:
    // With comparisons it takes into account that their results are always 0 or 1.
    explicit Uncertain(const Model &model, const std::vector<Comparison> &comparisons = {});
    const std::string *reason(ExprId id);
};
// Make each result open as long as an X can reach an operand. This adds a register for everything
// that can be X. False if the design has something that this cannot follow, and the model is then
// of no use.
bool followX(Model &model, const std::vector<Comparison> &comparisons);

struct Update {
    std::string state;
    ExprId guard, rhs;
    unsigned offset;
    std::optional<BitIndex> index = std::nullopt;
    // The position of its clock in Model::clocks.
    std::size_t clock = 0;
    // Tells the assignments of different processes apart.
    std::size_t process = 0;
    // The indices of the word if the state is a memory of Model::large. The guard then is false
    // if they select no word.
    std::vector<std::variant<int, ExprId>> word = {};
};

// Reads and writes with the index in each dimension of a memory. The model also has the
// words as separate registers, and these expressions and updates say the same.
struct MemoryRead : Access {
    // The value if the indices select no word.
    std::optional<ExprId> unknown;
};
struct MemoryWrite : Access {
    // Names the memory instead of a word. The guard does not depend on the indices.
    Update update;
};
struct Memory {
    // The lowest and the highest index in each dimension.
    std::vector<std::pair<int, int>> ranges;
    // All words. The last index changes first. Empty for a memory of Model::large.
    std::vector<std::string> words;
    std::vector<MemoryWrite> writes;
};
// A memory with too many words for a register each. Only a search from the initial state can use
// it, which follows the writes.
struct LargeMemory {
    BitType type;
    // The lowest and the highest index in each dimension.
    std::vector<std::pair<int, int>> ranges;
    // The first value of every word.
    std::optional<ExprId> initial;
};

// One bit of an input or a register that has the given value.
struct BitLevel {
    std::string signal;
    unsigned bit;
    bool level;
    auto operator<=>(const BitLevel &) const = default;
};

// An OR of products of levels. A product with both levels of a bit is never true, but it can be
// for a moment while the bit changes.
using Products = std::set<std::set<BitLevel>>;

// One bit of an expression, counted from the right.
struct BitOf {
    ExprId id;
    unsigned offset;
};

// Constant assignments made while one of the sources has its active level, with
// or without a clock edge. Input sources are scalar.
struct AsyncReset {
    std::vector<BitLevel> sources;
    std::vector<Update> updates;
    // The signal of the event. The sources come from it.
    ExprId signal = 0;
    // Not empty if the reset needs several levels at once, such as a multiplexer for a scan
    // mode. It is active while one of these is true, and the sources are the levels that it
    // reads. No product has two levels of registers.
    Products products = {};
    // A register that starts at its active level makes no edge at time zero. The
    // registers without an initial value then keep an arbitrary one at sample 0.
    bool startsActive = false;
};

// A value that the design leaves open. Most often an index selects no word of a memory or no
// bit of a signal, so that simulation returns X.
struct OutsideRead {
    // The memory or the vector, or else the place of a literal with X bits in the source.
    std::string memory, literal;
    // Or the places of two processes that assign the same bits. The value tells which of them
    // runs last at an edge, 0 or 1.
    std::vector<std::string> processes;
    ExprId value, condition;
    // With $past in the address there is nothing to read at earlier samples.
    int firstSample;
    // Or the place of a sampled function that reads a signal before the first edge of its clock.
    std::string start = {};
    // Or the place of a comparison with === whose operands can be X.
    std::string comparison = {};
    // Or a signal that holds its value, because its block does not assign it on every path.
    std::string holding = {};
    // Or a wire that follows a register a little later. The value tells whether a process at a
    // clock from a register reads the wire before that. See LateReads.
    std::string late = {};
    // Or a clock that logic joins from several ones, one of which ends its pulse at the edge of
    // another. The value tells whether the joined clock has an edge then.
    std::string glitch = {};
    // Or the place of a call of a C function, its name and the argument that takes the result,
    // which is X only if its type has four states. Outside a clocked process simulation calls
    // it again whenever one of these signals changes. An empty name stands for any signal.
    std::string call = {}, function = {}, argument = {};
    bool canBeX = false, combinational = false;
    std::set<std::string> starts = {};
    // Or a net while no driver is on, or while two of them have different values.
    std::string floating = {}, conflict = {};
};

struct TimedTest {
    int offset;
    ExprId test;
};
using Sequence = std::vector<TimedTest>;

struct Property {
    enum Kind { Assert, Assume, Cover } kind;
    std::string id;
    Sequence lhs, rhs;
    // Current values cancel an attempt from its first sample through its last.
    // At the first one, registers already have their values from after the edge.
    // Between edges only pulses on asynchronous resets are modeled. A pulse on
    // another input could cancel more attempts, never expose a failure or a hit.
    std::optional<ExprId> disable = std::nullopt;
    bool disableReadsState = false;
    // "file:line:column" of the label, for messages.
    std::string position = {};
    // The first condition covers all samples before it, as in a ##[1:$] b |-> c. It already
    // contains the disable condition.
    bool open = false;
    // "not" of a sequence has the sequence as its left-hand side, which must never match.
    bool negated = false;
    // A condition reads back further than the start of the attempt, so it has an Early value.
    bool readsBefore = false;
    // The position of its clock in Model::clocks.
    std::size_t clock = 0;
    // Attempts of other lengths under the same label. With a ##[1:3] b |-> c there are three
    // ways to reach the check, and with a cover each of them is a hit.
    std::vector<Property> others = {};

    // The first sample at which some attempt has a check.
    int firstDue() const {
        int result = firstCheck();
        for (const auto &other : others)
            result = std::min(result, other.firstCheck());
        return result;
    }

    // The first sample from which every attempt that started in time has all of its checks.
    int lastDue() const {
        int result = duration();
        for (const auto &other : others)
            result = std::max(result, other.duration());
        return result;
    }

    // Whether some check depends on more than one sample.
    bool isDelayed() const {
        return std::ranges::any_of(attempts(), [](const Property *attempt) {
            return attempt->open || attempt->duration() > 0;
        });
    }

    // The property itself and the others.
    std::vector<const Property *> attempts() const {
        std::vector<const Property *> result{this};
        for (const auto &other : others)
            result.push_back(&other);
        return result;
    }

    [[noreturn]] void reject(const std::string &message) const {
        throw std::invalid_argument(message + " (" + position + ")");
    }

    bool hasAntecedent() const { return kind == Assert && !lhs.empty() && !negated; }
    int triggerOffset() const { return lhs.empty() ? 0 : lhs.back().offset; }
    int duration() const { return triggerOffset() + rhs.back().offset; }
    int firstCheck() const {
        return kind == Cover ? duration() : triggerOffset() + rhs.front().offset;
    }
};

// A bit of a signal depends on itself without a register in between, or it cannot be followed.
struct CombinationalCycle : std::invalid_argument {
    std::string signal;
    std::optional<unsigned> offset;
    explicit CombinationalCycle(std::string signal, std::optional<unsigned> offset = {},
                                const std::string &reason = "combinational cycle")
        : std::invalid_argument(reason), signal(std::move(signal)), offset(offset) {}
};

// One edge of an input of the top module, or of a clock that a gate makes from another one. A
// design that uses both edges has two of these entries.
struct Clock {
    std::string name = "clk";
    bool rising = true;
    // The position of the entry for the other edge.
    std::optional<std::size_t> other = std::nullopt;
    // Whether the sample has this edge of an input. Always true until separateClocks makes it an
    // input of the model.
    std::optional<ExprId> now = std::nullopt;
    // A gated clock has an edge at those of an input, given by its position, at which the
    // condition holds. So has a clock that a register makes, where the register changes.
    struct Gate {
        std::size_t input;
        ExprId enable;
    };
    std::optional<Gate> gate = std::nullopt;
    // Or the entries of which it has all edges: both edges of a clock, or one entry for each
    // source that inputs can select. No two of them have an edge at the same sample.
    std::vector<std::size_t> sources = {};
    bool isInput() const { return !gate && sources.empty(); }
    // The input of which it is one bit, counted from the right.
    struct Vector {
        std::string name;
        unsigned width, bit;
    };
    std::optional<Vector> vector = std::nullopt;
    // The name of the input that tells whether a sample is such an edge.
    std::string tick() const {
        return other ? (rising ? "posedge " : "negedge ") + name : name;
    }
};

// A register that the checker adds. It starts at 0 and takes the value of "next" at each edge of
// its clock. Each level in "resets" is an asynchronous reset to 0. These are the inputs of the
// disable condition that can change between two samples. With several clocks the whole condition
// clears the register, because samples lie between two edges of its clock. It is not described
// if the levels do not tell all pulses that clear it.
struct Helper {
    std::string name, label;
    ExprId next;
    std::vector<BitLevel> resets;
    std::optional<ExprId> cleared = std::nullopt;
    std::size_t clock = 0;
    bool isDescribed = true;
};

// What the user says about a clock. Its rising edges are "period" apart, and its falling edges
// are in the middle between them. With a phase, one of the rising edges is at that time.
struct Period {
    unsigned length;
    std::optional<unsigned> phase = std::nullopt;
};
// A register with the time to the next edge of a clock, in units of which the clock has "period".
struct Wait {
    std::size_t clock;
    std::uint64_t period;
};

struct Model {
    std::string top;
    // Only bounded checks with multiple files have an explicit source list.
    std::vector<std::string> sources;
    bool singleUnit = false;
    // A single clock is no input of the model, because each sample is one of its edges. With
    // several clocks, or both edges of one, each sample is an edge of at least one, and an input
    // for each tells whether it has one. See separateClocks. Gated clocks follow all inputs. Only
    // properties refer to them, because the updates have the condition of the gate as well.
    std::vector<Clock> clocks;
    bool hasSeveralClocks() const { return clocks.size() > 1 && clocks[1].isInput(); }
    // Without one, each sample is a value for all inputs, and the only entry has no name.
    bool hasClock() const { return !clocks.front().name.empty(); }
    bool isGated(const Property &p) const { return !clocks.at(p.clock).isInput(); }
    // Whether each sample is an edge of the clock of every property.
    bool looksAtEverySample() const {
        return !hasSeveralClocks() &&
               std::ranges::none_of(properties, [&](const auto &p) { return isGated(p); });
    }
    // The periods that the user gives, by the name of the clock. See addWaits.
    std::map<std::string, Period> periods;
    std::map<std::string, Wait> waits;
    std::map<std::string, BitType> inputs, states;
    // The signals that keep one value for the whole run. Each is a register that never changes.
    // Those in "fixed" are no inputs, and the model does not have what drives them.
    std::set<std::string> stable, fixed;
    // The dimensions of a signal with several of them, from the left. "width" is the number
    // of bits that an index selects.
    struct Dimension {
        int left, right;
        unsigned width;
    };
    std::map<std::string, std::vector<Dimension>> shapes;
    // Unpacked arrays among the inputs. Each element is an input with a name such as a[1][3].
    std::map<std::string, std::vector<std::pair<int, int>>> inputArrays;
    // The interfaces at the ports of the top. Their signals have names such as b.valid. The
    // ranges are those of an array of interfaces.
    struct Interface {
        std::string type, modport;
        std::vector<std::pair<int, int>> ranges;
    };
    std::map<std::string, Interface> interfaces;
    // Vectors among the inputs of which a reset follows a bit. Each bit, named here from the
    // right, is an input of its own, and the vector is defined by them.
    struct SplitInput {
        BitType type;
        std::vector<std::string> bits;
    };
    std::map<std::string, SplitInput> splitInputs;
    // The inout ports of the top. Where the design does not drive one, it has the value of an
    // input that stands for everything outside. The input has the name of the port if the design
    // never drives it.
    struct Inout {
        BitType type;
        std::string outside;
        // The bits that the design drives.
        std::optional<ExprId> driven;
    };
    std::map<std::string, Inout> inouts;
    // Whether some signal has a delay. The model leaves it out.
    bool ignoresDelays = false;
    // Set if several expressions use one operand, so that the encoder must keep its terms.
    bool sharesTerms = false;
    // One bit of a signal as an expression of SystemVerilog, such as q[3] or a[1][7].
    std::string bitName(const std::string &signal, unsigned offset) const;
    std::vector<Expr> expressions;
    std::map<std::string, ExprId> initial;
    // Output ports can expose a child's register under a different name.
    std::map<std::string, std::string> storage;
    // Registers that are only a part of a signal, with the name of the signal.
    std::map<std::string, std::string> partOf;
    // Derived signals have no free initial value and never appear in state traces.
    std::map<std::string, ExprId> definitions;
    // How many samples $past reaches back.
    int history(ExprId id) const;
    bool readsState(ExprId id) const;
    // True if the value has an Early one.
    bool readsBefore(ExprId id) const;
    // True if the value can depend on a memory read that selects no word.
    bool readsUnknown(ExprId id) const;
    bool isConstant(ExprId id) const;
    // For each expression whether a register, a clock or a property depends on it. Nothing in a
    // report shows the others, such as a wire that nothing reads.
    std::vector<bool> needed() const;
    // The label of a property that depends on the expression if nothing but properties does. The
    // second form looks at each bit of these signals, like neededBits().
    std::string onlyNeededBy(ExprId id) const;
    std::string onlyNeededBits(const std::vector<ExprId> &signals) const;
    // The same as needed() for some of the properties, with or without the rest of the design.
    std::vector<bool> needed(std::span<const Property> checks, bool design) const;
    // Which of these signals have a bit on which a register, a clock or a property depends. A
    // vector can carry a bit without a value to a place that only the others leave.
    std::vector<ExprId> neededBits(const std::vector<ExprId> &signals) const;
    // The expressions that some of the properties and, if wanted, the rest of the design use.
    // Those in "moments" also count between two samples.
    struct Roots {
        std::vector<ExprId> values, moments;
    };
    Roots roots(std::span<const Property> checks, bool design) const;
    std::vector<ExprId> neededBits(const Roots &roots, const std::vector<ExprId> &signals) const;
    // Everything that the value of these expressions depends on at one sample.
    std::vector<bool> readBy(std::vector<ExprId> roots) const;
    // The value at sample 0 if the initial values alone determine it, up to 64 bits.
    std::optional<std::uint64_t> valueAtStart(ExprId id) const;
    // The bits of a constant, lowest first. Nothing for unusual constant expressions.
    std::optional<std::vector<bool>> constantBits(ExprId id) const;
    std::set<std::string> wiresOf(ExprId id) const;
    // The registers that the value depends on without another one in between.
    std::set<std::string> statesOf(ExprId id) const;
    // The inputs that the value depends on without a register in between.
    std::set<std::string> inputsOf(ExprId id) const;
    // The same without the other bits of a vector of which only some can make a condition true.
    std::set<std::string> inputsOfTerms(ExprId id) const;
    // The inputs that can change for a moment between two samples. Such a pulse can reset a
    // register, and it can release the environment from an assumption over several samples.
    std::set<std::string> pulsingInputs() const;
    // How often the inputs may have to change between two samples to reach every state that
    // resets can lead to. One is enough unless a reset needs several levels at once.
    int pulseMoments() const;
    // Where a bit comes from, through wires, selections, concatenations and conversions.
    // Nothing for a 0 that a conversion adds.
    std::optional<BitOf> source(ExprId id, unsigned offset, bool throughBlocks = true) const;
    // The levels of which at least one is present exactly if a one-bit expression
    // has the given value. Nothing if no such list exists.
    std::optional<std::vector<BitLevel>> levels(ExprId id, bool value) const;
    // The same with several levels at once, one product for each way through the expression.
    std::optional<Products> products(ExprId id, bool value) const;
    // A condition is an OR of terms. A term that follows one signal along one path takes no value
    // other than its old and new ones while signals settle. These are the expressions of the
    // terms that can.
    std::vector<ExprId> mixedTerms(ExprId id) const;
    // The wires that always_comb and similar blocks assign, maybe several times in one run, with
    // the number of the block. For each block the signals that start it again. An empty name
    // stands for others.
    std::map<std::string, std::size_t, std::less<>> blocks;
    std::vector<std::set<std::string>> triggers;
    // The blocks whose results can start this one, directly or through wires.
    std::set<std::size_t> blocksBefore(std::size_t block) const;
    // What can start the blocks behind an expression, also through other blocks.
    std::set<std::string> startsOf(ExprId id) const;
    // At a clock edge the bit cannot reach the level and leave it again because of
    // two assignments. Without a level, only one assignment may change the register.
    bool writtenOnce(const std::string &state, std::optional<BitLevel> level) const;
    // All operands refer to the old frame. Apply enabled writes in source order.
    std::vector<Update> updates;
    std::vector<AsyncReset> resets;
    // Registers that are not in the design. No reset and no disable iff reads them.
    std::vector<Helper> helpers;
    bool isHelper(const std::string &name) const {
        return std::ranges::contains(helpers, name, &Helper::name);
    }
    // Registers with the level of each clock of which both edges count, just before the sample.
    std::set<std::string> levelsOfClocks;
    // Registers that tell whether the latches of a gate let the last edge through, with the
    // position of the gated clock. Only logic that joins several clocks needs to know.
    std::map<std::string, std::size_t> openGates;
    // Registers that tell whether another one can be X. See followX. A helper with the value of
    // such a flag at an earlier sample belongs here as well. More behavior is possible while one
    // is true, and never less.
    std::set<std::string> flagsOfX;
    // Expressions of these flags with the same property.
    std::set<ExprId> testsOfX;
    // A register that never changes. It is true if a clock from a register has its edges at the
    // same time as its source, so that its processes read all other registers as they were
    // before. Empty if no process reads anything for which this matters. See LateReads.
    std::string balanced;
    // Whether no report shows the register.
    bool isHidden(const std::string &name) const {
        return isHelper(name) || levelsOfClocks.contains(name) || openGates.contains(name) ||
               waits.contains(name) || flagsOfX.contains(name) ||
               (!name.empty() && name == balanced);
    }
    std::vector<OutsideRead> outsideReads;
    std::vector<Property> properties;
    // These assertions were written as assumptions in the source.
    std::set<std::string> checkedAssumptions;
    // The labels of what the user left out. Nothing else in the model refers to it.
    std::set<std::string> skipped;
    // The place in the source of each assertion without a label, by the name that it got.
    std::map<std::string, std::string> unlabelled;
    // The labels of the checks in blocks of combinational logic, which hold at every sample.
    std::set<std::string> settled;
    // The signals that an always_comb does not assign on every path, with its place.
    std::map<std::string, std::string> incomplete;
    // The C functions that the design calls, with their declarations.
    std::map<std::string, std::string> imported;
    // The registers whose first value is the result of one, which can be anything.
    struct Start {
        std::string function;
        bool canBeX;
    };
    std::map<std::string, Start> started;
    // The statements that end a simulation. The model goes on after them, as hardware does, so
    // that no failure is overlooked. A witness tells whether it needs that.
    struct Ending {
        // The task, such as "$finish", and the place of its call.
        std::string call, place;
        // A cover that is hit whenever a process gets there. Otherwise the call is in the action
        // of an assertion that fails, or of a cover that is hit, with this label.
        std::optional<Property> reached;
        std::string property;
        // The labels of the checks that simulation has seen before at the same sample.
        std::set<std::string> after;
        // Combinational logic runs right after an edge as well, before the inputs change. For
        // a call there, the labels of the checks that simulation has seen before that.
        std::optional<std::set<std::string>> afterEdge = std::nullopt;
    };
    std::vector<Ending> endings;
    // Whether the register does not start with an X.
    bool startsKnown(const std::string &name) const {
        const auto it = started.find(name);
        return initial.contains(name) || (it != started.end() && !it->second.canBeX);
    }
    // The inputs that are signals without a driver, with the name that the user gave. The words of
    // an array share its name.
    std::map<std::string, std::string> free;
    // Memories whose accesses are all known. A search can follow these instead of the words.
    std::map<std::string, Memory> memories;
    std::unordered_map<ExprId, MemoryRead> reads;
    std::map<std::string, LargeMemory> large;
    // The word of a large memory with this name, such as "u.mem[5]".
    std::optional<Access> largeWord(std::string_view name) const;

    template <typename T> ExprId add(BitType type, T value) {
        expressions.emplace_back(type, std::move(value));
        return expressions.size() - 1;
    }
    const BitType &signal(const std::string &name) const {
        if (auto it = inputs.find(name); it != inputs.end()) return it->second;
        if (auto it = splitInputs.find(name); it != splitInputs.end()) return it->second.type;
        if (auto it = states.find(name); it != states.end()) return it->second;
        return large.at(largeWord(name).value().memory).type;
    }
    // The first property of each kind, or null. An open one reads all earlier samples.
    const Property *delayedAssumption() const {
        for (const auto &p : properties)
            if (p.kind == Property::Assume && (p.isDelayed() || p.readsBefore)) return &p;
        return nullptr;
    }
    const Property *disabled() const {
        for (const auto &p : properties)
            if (p.disable) return &p;
        return nullptr;
    }
    bool hasVectors() const {
        for (const auto *group : {&inputs, &states})
            for (const auto &[name, type] : *group)
                if (type.width > 1) return true;
        return !splitInputs.empty() || !large.empty();
    }
};

// Binary digits in declaration order. Preserve width and all leading zeros.
using Frame = std::vector<std::pair<std::string, std::string>>;
using Trace = std::vector<Frame>;
// The input leaves its level and returns to it before this sample's clock edge. Inputs with the
// same moment do so together.
struct Pulse {
    std::string input;
    int sample;
    int moment = 0;
    bool operator==(const Pulse &) const = default;
};
// An index in Model::outsideReads and the value that the solver chose for it.
struct UnknownRead {
    std::size_t read;
    int sample;
    std::string digits;
    // See Encoder::otherMoments. Empty for the sample itself.
    std::string moment = {};
};
struct Witness {
    Trace trace;
    // The bits of the inout ports that the design drives, a 1 for each. See Model::inouts.
    Trace driven = {};
    std::vector<Pulse> pulses;
    // The witness needs these values. It holds for any value of the other reads.
    std::vector<UnknownRead> unknownReads;
    // While signals change, the condition of the disable iff could be true for a moment.
    bool mayBeCanceled = false;
    // A simulation of this path ends here, before it shows the last sample. This is the position
    // in Model::endings.
    struct End {
        std::size_t ending;
        int sample;
    };
    std::optional<End> end = std::nullopt;

    // Whether the witness needs clocks from registers without a delay. See Model::balanced.
    bool isBalanced(const Model &model) const {
        return !trace.empty() &&
               std::ranges::contains(trace.front(), std::pair{model.balanced, std::string("1")});
    }
};
struct Finding : Witness {
    Metrics metrics;
    int checkedSamples = 0;
    std::optional<Stop> stop;
};
struct Result {
    Metrics shared;
    int firstIllegal = -1;
    std::optional<Stop> pathStop;
    std::vector<Finding> findings;

    // Every goal was searched to the full depth and none was reached.
    bool allUnsat() const;
};

// What the user says about single parts of the design.
struct Choices {
    std::vector<std::string> additional;
    bool singleUnit = false;
    // For bounded checks, keep just the goals of this kind. Assumptions still apply.
    std::optional<Property::Kind> goals;
    std::set<std::string> checkAssumptions, keepAssumptions;
    bool checkBelowTop = false;
    // The labels of the assertions and covers to leave out.
    std::vector<std::string> skipped;
    // Signals without a driver that can have any value at each sample.
    std::vector<std::string> free;
    // Signals that keep one value for the whole run.
    std::vector<std::string> stable;
    // The periods of clocks by their names.
    std::map<std::string, Period> periods;
};
// A proof needs a register for each word of a memory. The check of a candidate knows only the
// registers of the design, so there no comparison may depend on an X.
enum class Use { Bounded, Proof, Candidate };
Model readDesign(const std::string &top, const std::string &source, const Choices &choices,
                 Use use = Use::Bounded);
enum class SearchMode { Properties, Antecedents };
Result search(const Model &model, int depth, const Budget &budget,
              SearchMode mode = SearchMode::Properties);
int report(const Model &model, int depth, const Result &result, const Options &options,
           const std::filesystem::path &dir, const Result *antecedents);

} // namespace native
