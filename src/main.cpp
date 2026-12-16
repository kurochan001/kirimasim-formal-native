// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <slang/util/VersionInfo.h>
#include <z3.h>
#include <charconv>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
constexpr std::string_view usage = "usage: kirimasim-formal-native TOP DEPTH SOURCE.sv NEW_DIR\n"
                                   "       kirimasim-formal-native --help | --version\n"
                                   "DEPTH is 2..256 samples. NEW_DIR must not exist.\n";
}

int main(int argc, char **argv) {
    try {
        if (argc == 1) {
            std::cerr << usage;
            return 2;
        }
        if (argc == 2 && std::string_view(argv[1]) == "--help") {
            std::cout << usage;
            return 0;
        }
        unsigned major, minor, patch, rev;
        Z3_get_version(&major, &minor, &patch, &rev);
        if (argc == 2 && std::string_view(argv[1]) == "--version") {
            std::cout << "kirimasim-formal-native " << KF_VERSION << "\nslang "
                      << slang::VersionInfo::getVersionString() << " (" << KF_SLANG_REV << ")\nZ3 "
                      << major << '.' << minor << '.' << patch << '.' << rev << '\n';
            return 0;
        }
        if (argc != 5)
            throw std::invalid_argument("expected TOP DEPTH SOURCE.sv NEW_DIR (see --help)");
        std::string_view raw(argv[2]);
        int depth = 0;
        auto [end, err] = std::from_chars(raw.data(), raw.data() + raw.size(), depth);
        if (err != std::errc{} || end != raw.data() + raw.size() || depth < 2 || depth > 256)
            throw std::invalid_argument("depth must be 2..256 samples");
        if (major != 5 || minor != 3 || patch != 3)
            throw std::invalid_argument("Z3 5.3.3 required");
        auto model = native::readDesign(argv[1], argv[3]);
        if (!std::filesystem::create_directory(argv[4]))
            throw std::invalid_argument("output directory already exists");
        auto result = native::search(model, depth);
        return native::report(model, depth, result, argv[4]);
    } catch (const std::invalid_argument &e) {
        std::cerr << "invalid or unsupported: " << e.what() << '\n';
        return 2;
    } catch (const std::exception &e) {
        std::cerr << "error: " << e.what() << '\n';
        return 3;
    }
}
