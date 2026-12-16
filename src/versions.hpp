// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <slang/util/VersionInfo.h>
#include <z3.h>
#include <string>

namespace native {
struct Versions {
    unsigned major, minor, patch, revision;
    Versions() { Z3_get_version(&major, &minor, &patch, &revision); }

    bool supported() const { return major == 5 && minor == 3 && patch == 3; }
    std::string z3() const {
        return std::to_string(major) + "." + std::to_string(minor) + "." + std::to_string(patch) +
               "." + std::to_string(revision);
    }
    static std::string slangVersion() { return slang::VersionInfo::getVersionString(); }
};
} // namespace native
