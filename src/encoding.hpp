// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "cone.hpp"
#include "model.hpp"
#include <deque>
#include <unordered_map>
#include <z3++.h>

namespace native {
class Encoder {
    const Model &model;
    z3::context &ctx;
    // What the constraints cover: the whole model or one cone.
    std::map<std::string, BitType> inputs, registers;
    std::vector<Update> updates;
    std::vector<AsyncReset> resets;
    std::vector<const Property *> assumptions;
    // Inputs with pulses anywhere in the design. These also cancel checks in a cone without
    // the register that they reset.
    std::set<std::string> pulsing;

    // The terms of one sample. "users" counts the calls that are building terms for it.
    struct Terms {
        int sample = -1, users = 0;
        std::unordered_map<ExprId, z3::expr> known;
    };
    mutable std::deque<Terms> cache{2};
    Terms &termsAt(int t) const;
    z3::expr encode(ExprId id, int t) const;
    z3::expr bitOffset(const BitIndex &bit, unsigned size, int t) const;
    z3::expr matches(const Sequence &sequence, int last) const;
    void addCalm(z3::expr &result, const Calm &calm, int t) const;
    z3::expr canceledByPulse(const z3::expr &condition, int t) const;

  public:
    using States = std::map<std::string, z3::expr>;

  private:
    // Register values after the edge at a sample. If registers drive resets, the
    // assigned values can differ from those once the resets have acted.
    struct Edge {
        std::optional<States> assigned;
        States settled;
    };
    mutable std::map<int, Edge> edges;
    const Edge &edgeAt(int t) const;
    // The terms of conditions that can be true for a moment while signals change.
    mutable std::map<ExprId, std::vector<ExprId>> mixed;
    mutable std::map<std::tuple<ExprId, int, bool>, z3::expr> kept;
    // Those that depend on what is assumed for blocks which start each other.
    mutable std::vector<std::tuple<ExprId, int, bool>> preliminary;
    mutable std::map<std::size_t, z3::expr> assumed;
    mutable std::map<std::tuple<std::size_t, int, bool>, z3::expr> keptBlocks;
    mutable std::map<std::size_t, std::set<std::size_t>> circles;
    const std::set<std::size_t> &circleOf(std::size_t block) const;
    z3::expr keepsBlock(std::size_t block, int t, bool atEdge) const;
    const std::vector<ExprId> &mixedTerms(ExprId condition) const;
    z3::expr keepsSignal(const std::string &name, int t, bool atEdge) const;
    z3::expr keeps(ExprId id, int t, bool atEdge) const;
    // The condition is false all the time, whatever the order of the changes is.
    z3::expr steady(const Property &property, int start, int end) const;
    // The places where the writes to a register with many of them divide it.
    std::map<std::string, std::vector<unsigned>> pieces;
    void findPieces();
    z3::expr written(const std::string &name, const std::vector<unsigned> &cuts, int t) const;
    z3::expr updated(const z3::expr &word, const Update &update, const z3::expr &rhs,
                     unsigned size, int t) const;
    void write(States &states, const Update &update, const z3::expr &guard, int t) const;

    // A memory without variables for its words. A read is the value of the last write
    // to the same address, or else the first value there, which a function gives.
    struct Accesses {
        const Memory *memory;
        bool large;
        BitType type;
        std::optional<ExprId> initial;
        z3::func_decl first;
    };
    // An access at one sample. The address joins the indices of all dimensions.
    struct Port {
        z3::expr enabled, address;
    };
    std::map<std::string, Accesses> memories;
    // The accesses to the large memories, which are always followed.
    std::map<std::string, Memory> large;
    // The place of each word in Memory::words.
    std::unordered_map<std::string, std::pair<const Accesses *, std::size_t>> wordPlaces;
    mutable std::map<std::pair<const MemoryWrite *, int>, Port> ports;
    // The reads of large memories.
    mutable std::map<std::pair<ExprId, int>, Port> loads;
    // The address and the word for each read. The data of a write can be a read as well.
    mutable std::map<std::tuple<const Accesses *, unsigned, int>, std::pair<z3::expr, z3::expr>>
        reads;
    void findMemories();
    void findLargeMemories();
    void follow(const std::string &name, const Memory &memory, BitType type,
                std::optional<ExprId> initial, bool large);
    const Port &portOf(const MemoryWrite &write, const Memory &memory, int t) const;
    Port portOf(const Memory &memory, const Access &access, int t) const;
    z3::expr addressOf(const Memory &memory, std::size_t place) const;
    z3::expr stored(const Accesses &accesses, const z3::expr &address, int t) const;
    void addWords(Trace &frames, const std::string &name, const z3::model &solution) const;
    // How often the inputs can leave their levels together between two samples.
    int moments = 1;
    bool hasFunctions = false;
    // Bits of registers without an initial value, and whether a reset has set them.
    using Known = std::map<std::pair<std::string, unsigned>, z3::expr>;
    // Whether a reset acts with the given registers. The inputs have their values at sample t,
    // except for those that leave their level at the given moment. A bit that is not known yet
    // only counts if both of its values would do.
    z3::expr acts(const AsyncReset &reset, const States &states, int t,
                  std::optional<int> moment = {}, const Known &known = {}) const;
    // At the start of a run a register without an initial value is unknown until a reset sets it
    // or the inputs of sample 0 have arrived.
    States::const_iterator stateOf(const States &states, const std::string &name) const;
    void settle(States &states, int t, bool starts = false) const;
    void settleInSteps(States &states, int t, bool starts) const;
    Edge edge(int t, bool helpers = true) const;
    // The places in Model::outsideReads that belong to a comparison with X.
    std::vector<std::size_t> comparisons;
    // Give each result of a comparison another variable, because it can differ there.
    void atMoment(const std::string &moment, int t, z3::expr_vector &from,
                  z3::expr_vector &to) const;
    // The term for a sample with the registers at other values.
    z3::expr with(const States &states, const z3::expr &term, int t,
                  const std::string &moment) const;

  public:
    // With a cone, nothing outside is constrained, and only goals inside can be used. With
    // "follow" the words of most memories are no registers, and a trace has them only at
    // sample 0. The first state must then be the initial one.
    Encoder(const Model &model, z3::context &ctx, const Cone *cone = nullptr,
            bool follow = false);

    z3::context &context() const { return ctx; }
    // The registers that the constraints cover.
    const std::map<std::string, BitType> &allRegisters() const { return registers; }
    bool hasResets() const { return !resets.empty(); }
    // The value of a register before the first resets act.
    z3::expr start(const std::string &name) const;
    // The variable for an input or a register at a sample.
    z3::expr value(const std::string &name, int t) const;
    // The same for an entry of Model::outsideReads.
    z3::expr unknown(std::size_t read, int t, const std::string &moment = {}) const;
    // A disable iff also counts before the sample, during each pulse, and after the edge there.
    // The names of these moments.
    std::vector<std::string> otherMoments(int t) const;
    // The values of the registers at sample 0. Those without a first value are missing.
    States firstStates() const;
    void initialize(z3::solver &solver) const;
    // Sample 0 may have any state in which a visible reset has already acted. A design with a
    // large memory has no such state. The values are those after these resets.
    States settledStates() const;
    void startAnywhere(z3::solver &solver) const;
    // The values of the registers at sample t + 1, as terms about sample t.
    States nextStates(int t) const;
    void transition(z3::solver &solver, int t) const;
    // The transitions from sample "first" to "last", but only for the registers that the
    // formula reads. Nothing else depends on the others, so they cannot change an answer.
    z3::expr neededSteps(const z3::expr &formula, int first, int last) const;
    void assume(z3::solver &solver, int t) const;
    // No two samples from 0 through last have the same values in the registers of a cone.
    void simplePath(z3::solver &solver, int last, const Cone &state) const;
    void repeatInputs(z3::solver &solver, int t) const;
    // Give the value zero to every input, and to the first state where it is open, except
    // for the signals that have other constraints.
    void quiet(z3::solver &solver, int last, const std::set<std::string> &others) const;
    z3::expr eval(ExprId id, int t) const;
    // With "always" the condition of a disable iff may not even be true for a moment while
    // signals change.
    z3::expr antecedent(const Property &property, int t, bool always = false) const;
    z3::expr holds(const Property &property, int t, bool always = false) const;
    z3::expr goal(const Property &property, int t, bool always = false) const;
    // Whether the paths have this value of Model::balanced.
    z3::expr isBalanced(bool expected) const;
    // No sample or pulse from start through end cancels the attempt.
    z3::expr active(const Property &property, int start, int end, bool always = false) const;
    // A term about sample t also holds at all other moments at which this condition counts there.
    z3::expr throughout(const Calm &calm, int t, const z3::expr &term) const;
    // A term about sample t right after the edge there, when only the registers have changed.
    z3::expr afterEdge(const z3::expr &term, int t) const;
    // The order of the changes between two samples can matter for the condition.
    bool canFlicker(const Property &property) const;
    const std::set<std::string> &resetInputs() const { return pulsing; }
    // The input visits its other level and returns between samples t - 1 and t, at one moment or
    // at any of them.
    z3::expr pulse(const std::string &input, int t, int moment) const;
    z3::expr pulse(const std::string &input, int t) const;
    int pulseMoments() const { return moments; }
    // Exactly the given pulses happen from sample 0 through the last one.
    void pulseOnly(z3::solver &solver, const std::vector<Pulse> &pulses, int last) const;
    // An attempt that starts at sample 0 fails, on a path that is legal up to that check.
    // The path has to reach sample "lastDue" of the assertion.
    z3::expr failsFrom(const Property &property) const;
    Trace trace(const z3::model &solution, int end) const;
    // The bits of the inout ports that the design drives on this path.
    Trace driven(const z3::model &solution, int end) const;
    std::vector<Pulse> pulses(const z3::model &solution, int end) const;
    std::vector<UnknownRead> unknownReads(const z3::model &solution, int end) const;
    z3::expr matches(const UnknownRead &read) const;
    // The given signals of a sample have the values of a witness.
    z3::expr matches(const Frame &frame, int t, bool inputs, bool states) const;
};

// The encoder adds its constraints to a solver. Return them as one formula.
template <typename F> z3::expr formula(z3::context &ctx, F fill) {
    z3::solver collected(ctx);
    fill(collected);
    return z3::mk_and(collected.assertions());
}
// The variables of a formula, each once.
z3::expr_vector constantsOf(const z3::expr &formula);
// Z3 flattens every concatenation inside another one. Pairs of equal size keep that cheap for many
// parts. The first part is the leftmost one.
z3::expr joined(const z3::expr_vector &parts);
} // namespace native
