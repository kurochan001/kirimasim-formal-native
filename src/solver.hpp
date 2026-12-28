// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <cstddef>
#include <functional>
#include <vector>
#include <z3++.h>

namespace native {
// Takes formulas and keeps them.
class Formulas {
  protected:
    std::vector<z3::expr> all;

  public:
    Formulas() = default;
    Formulas(const Formulas &) = delete;
    Formulas &operator=(const Formulas &) = delete;
    virtual ~Formulas() = default;
    virtual void add(const z3::expr &formula) { all.push_back(formula); }

    const std::vector<z3::expr> &formulas() const { return all; }
    z3::expr together(z3::context &ctx) const {
        z3::expr_vector parts(ctx);
        for (const auto &formula : all)
            parts.push_back(formula);
        return z3::mk_and(parts);
    }
};

// A solver that still knows its formulas as they were added. The list that Z3 has can change
// with a query. Some variables may then be missing in it, and so in a model for this list.
class Solver : public Formulas {
    std::function<z3::solver()> make;
    std::vector<std::size_t> scopes;

  public:
    z3::solver z3;
    explicit Solver(std::function<z3::solver()> make) : make(std::move(make)), z3(this->make()) {}

    // The same formulas in a new solver.
    void restart() {
        z3 = make();
        auto next = all.begin();
        for (const auto scope : scopes) {
            for (; next != all.begin() + static_cast<std::ptrdiff_t>(scope); ++next)
                z3.add(*next);
            z3.push();
        }
        for (; next != all.end(); ++next)
            z3.add(*next);
    }

    z3::context &ctx() const { return z3.ctx(); }
    void add(const z3::expr &formula) override {
        z3.add(formula);
        all.push_back(formula);
    }
    void push() {
        z3.push();
        scopes.push_back(all.size());
    }
    void pop() {
        z3.pop();
        all.erase(all.begin() + static_cast<std::ptrdiff_t>(scopes.back()), all.end());
        scopes.pop_back();
    }
};
} // namespace native
