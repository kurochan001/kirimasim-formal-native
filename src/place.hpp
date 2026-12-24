// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#pragma once

#include <exception>
#include <optional>
#include <slang/text/SourceLocation.h>
#include <string>

namespace slang {
class SourceManager;
}

namespace native::frontend {

// The part of the source that is being read. A rejection leaves the innermost place
// first, and that one is kept for the message. No reader handles a rejection itself.
class Place {
    slang::SourceLocation location;
    int exceptions = std::uncaught_exceptions();

  public:
    static inline std::optional<slang::SourceLocation> rejected;

    explicit Place(slang::SourceLocation location) : location(location) {}
    explicit Place(slang::SourceRange range) : location(range.start()) {}
    Place(const Place &) = delete;
    Place &operator=(const Place &) = delete;
    ~Place() {
        // Nodes that slang adds itself have no location. Use that of an outer place then. Its
        // constant "NoLocation" counts as valid.
        if (std::uncaught_exceptions() > exceptions && !rejected && location.valid() &&
            location != slang::SourceLocation::NoLocation)
            rejected = location;
    }
};

// "file:line:column". The main file keeps the name that the user gave.
std::string position(const slang::SourceManager &sources, slang::SourceLocation location,
                     slang::BufferID main, const std::string &name);

} // namespace native::frontend
