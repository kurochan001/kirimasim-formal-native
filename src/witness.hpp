// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "encoding.hpp"
#include "queries.hpp"

namespace native {
// The statements that can end a simulation before it shows the goal at the last sample of a path.
class Known;
class Endings {
    // More than the samples of any path.
    static constexpr int never = 1 << 20;
    struct One {
        std::size_t position;
        const Property *when;
        // Whether simulation sees the goal first if both happen at the same sample.
        bool late;
        // One in combinational logic can also happen right after an edge. At how many samples at
        // the end of the path simulation has seen the goal before that.
        int afterEdge = never;
    };
    std::vector<One> all;
    bool ordersClocks;

    // Whether it happens at a sample of a path whose last one is "end". Nothing if it cannot.
    static std::optional<z3::expr> happens(const One &one, const Encoder &encoder, int t, int end);

  public:
    Endings(const Model &model, const Property &goal);
    std::size_t size() const { return all.size(); }
    void erase(std::size_t i) { all.erase(all.begin() + static_cast<std::ptrdiff_t>(i)); }
    void clear() { all.clear(); }
    // Whether a path has one of them, or any. The encoder needs the whole design.
    z3::expr isFree(const Encoder &encoder, std::size_t i, int end) const;
    z3::expr isFree(const Encoder &encoder, int end) const;
    // Whether the path has none for a known reason, so that no unknown value can lead to one.
    z3::expr isFree(Known &known, z3::context &ctx, int end) const;
    // Nothing for a path with Model::balanced, which no simulation follows.
    std::optional<Witness::End> first(const Encoder &encoder, const z3::model &solution,
                                      int end) const;
};

void record(const Encoder &encoder, const z3::model &solution, Witness &witness, int end,
            const Endings *endings = nullptr);

// Prefer a path without reset pulses. Otherwise drop each pulse the goal does
// not need. The caller has asserted the goal, and any inconclusive query keeps
// the pulse, so the witness stays valid.
void simplify(const Encoder &encoder, Queries &queries, Witness &witness, int end,
              const Endings *endings = nullptr);
} // namespace native
