// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace native {
// A register that is a clock changes a little later than the edge that makes it change. What a
// process at this later edge reads depends on the time that has passed. In simulation all
// registers that change at the first edge do so before the process runs, but everything behind
// them, even a wire or a port with the same value, may follow only afterwards. In hardware with a
// balanced clock tree both edges come at the same time, and the process reads the values from
// before. The register Model::balanced tells which of the two holds for the whole run.
//
// A step is the number of registers between the input and a clock. Registers of an earlier step
// have changed when a process runs, and those of its own step or a later one have not. If inputs
// select between clocks, the steps depend on the mode, and each mode has an object of its own.
class LateReads {
    Model &model;
    const std::set<std::string> &recomputed, &later, &shared;
    // The clock of each process that has been read, and its step.
    std::vector<int> steps;
    // The steps at which latches close, and whether they do so without any wire in between.
    struct Closing {
        int step;
        bool atOnce;
    };
    std::map<std::string, Closing> latches;
    // The steps at which a register changes, and those at which another one resets it.
    std::map<std::string, std::set<int>> writers, resets;
    // How many updates and resets of the model are in them, and the resets that read a signal.
    std::size_t seenUpdates = 0, seenResets = 0;
    std::map<std::string, std::vector<std::size_t>> resetsFrom;
    std::map<std::pair<std::string, int>, ExprId> values;
    std::map<std::pair<ExprId, int>, bool> known;
    // The inputs and registers behind what starts each call of a C function again. An empty name
    // stands for any of them.
    std::map<std::size_t, std::set<std::string>> calls;
    // The order in which a latch and the registers before it act, which all of its readers see.
    std::map<std::string, ExprId> closings;

  public:
    // What one process or one piece of logic reads. It runs once, so it sees one value of each
    // signal. Without a reader everything has settled before the step.
    struct Reader {
        int step;
        bool settled = false;
        std::map<ExprId, ExprId> known = {}, simulated = {};
        std::map<std::string, ExprId> orders = {};
    };

  private:
    std::map<int, Reader> settled;
    std::map<std::pair<std::string, int>, Reader> logic;

    template <typename T> ExprId add(T value) { return model.add({1, false}, std::move(value)); }
    ExprId typed(ExprId id, const BitType &type);
    ExprId part(ExprId id, unsigned offset, unsigned width);
    ExprId written(ExprId word, const Update &update, const BitType &type);
    const std::set<std::string> &startsOf(std::size_t read);
    // Whether the value depends on a register that changes at a certain step or before it.
    bool dependsOn(ExprId id, int step, bool exactly);
    bool isEarly(ExprId id, int step) { return step > 0 && dependsOn(id, step - 1, false); }
    // The value while the process of the reader runs in simulation.
    ExprId simulated(Reader &reader, ExprId id);
    ExprId wire(Reader &reader, const std::string &name, ExprId id);
    ExprId changed(const std::string &name, int step);
    ExprId all(int step, ExprId id);

  public:
    // The register Model::balanced, which this adds if there is none yet.
    ExprId balanced();
    // The expressions that were built again with other values, and what they became.
    std::vector<std::pair<ExprId, ExprId>> copies;

    // Simulation can compute the first of these signals several times at one moment. The others
    // are those that combinational logic assigns without blocking, and the last ones nets whose
    // drivers can change one after the other.
    LateReads(Model &model, const std::set<std::string> &recomputed,
              const std::set<std::string> &later, const std::set<std::string> &shared)
        : model(model), recomputed(recomputed), later(later), shared(shared) {}

    // Count one more process, after its updates are in the model. Without a step it never runs.
    // Until the last process is read, updates and resets only come in at the end.
    void add(std::optional<int> step);
    void close(const std::string &latch, int step, bool atOnce) {
        latches.emplace(latch, Closing{step, atOnce});
    }
    // The value of a register after all writes of the steps before this one.
    ExprId after(const std::string &name, int step);
    // What the reader finds in place of an expression of the present sample.
    ExprId value(Reader &reader, ExprId id);
};
} // namespace native
