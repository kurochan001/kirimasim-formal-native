// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "place.hpp"
#include <slang/text/SourceManager.h>

namespace native::frontend {

std::string position(const slang::SourceManager &sources, slang::SourceLocation location,
                     slang::BufferID main, const std::string &name) {
    // Text from a macro counts as the place that uses the macro.
    location = sources.getFullyExpandedLoc(location);
    std::string file(sources.getFileName(location));
    // A `line directive can give another name. It then applies to the line number as well.
    if (location.buffer() == main && file == sources.getRawFileName(main)) file = name;
    return file + ":" + std::to_string(sources.getLineNumber(location)) + ":" +
           std::to_string(sources.getColumnNumber(location));
}

} // namespace native::frontend
