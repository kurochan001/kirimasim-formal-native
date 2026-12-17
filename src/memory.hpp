// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include "model.hpp"

namespace native::frontend {

// A constant selection contains a single word. Dynamic selections are indexed
// by the raw address bits, including the sign bit for signed addresses.
struct Words {
    std::vector<std::string> names;
    std::optional<ExprId> address;

    static std::string name(const std::string &base, int index);
    static Words indexed(const std::string &base, int lower, int upper, ExprId address,
                         BitType type);
    ExprId read(Model &model) const;
    ExprId enable(Model &model, ExprId guard, unsigned position) const;
};

} // namespace native::frontend
