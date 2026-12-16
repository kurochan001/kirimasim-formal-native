// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include "versions.hpp"
#include <charconv>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
constexpr std::string_view usage =
    "usage: kirimasim-formal-native TOP DEPTH SOURCE.sv NEW_DIR [options]\n"
    "       kirimasim-formal-native --help | --version\n"
    "DEPTH is 2..256 samples. NEW_DIR must not exist.\n"
    "  --details             Include reasons, budgets, signal types and versions\n"
    "  --query-timeout-ms N  Limit each solver query (default 3000 ms)\n"
    "  --total-timeout-s N   Limit elapsed search time from startup (default unlimited)\n"
    "Both limits require positive integers and enable --details.\n";

unsigned positive(std::string_view key, std::string_view text) {
    int n = 0;
    auto [end, err] = std::from_chars(text.data(), text.data() + text.size(), n);
    if (err != std::errc{} || end != text.data() + text.size() || n <= 0)
        throw std::invalid_argument(std::string(key) +
                                    " requires a positive integer up to 2147483647");
    return static_cast<unsigned>(n);
}

std::vector<std::string> parse(int argc, char **argv, native::Options &options) {
    std::vector<std::string> args;
    bool positional = false, querySet = false, detailsSet = false;
    for (int i = 1; i < argc; ++i) {
        std::string_view arg(argv[i]);
        if (positional || !arg.starts_with("--")) {
            args.emplace_back(arg);
            continue;
        }
        if (arg == "--") {
            positional = true;
            continue;
        }
        options.details = true;
        if (arg == "--details" && !detailsSet) {
            detailsSet = true;
            continue;
        }
        auto split = arg.find('=');
        auto key = arg.substr(0, split);
        if (key != "--query-timeout-ms" && key != "--total-timeout-s")
            throw std::invalid_argument("unknown or repeated option: " + std::string(arg));
        if ((key == "--query-timeout-ms" && querySet) ||
            (key == "--total-timeout-s" && options.budget.totalSeconds))
            throw std::invalid_argument("repeated option: " + std::string(key));
        if (split == arg.npos && ++i == argc)
            throw std::invalid_argument("missing value for " + std::string(key));
        auto n =
            positive(key, split == arg.npos ? std::string_view(argv[i]) : arg.substr(split + 1));
        if (key == "--query-timeout-ms") {
            options.budget.queryMs = n;
            querySet = true;
        } else {
            options.budget.totalSeconds = n;
        }
    }
    if (args.size() != 4)
        throw std::invalid_argument("expected TOP DEPTH SOURCE.sv NEW_DIR (see --help)");
    return args;
}
} // namespace

int main(int argc, char **argv) {
    try {
        native::Options options;
        if (argc == 1) {
            std::cerr << usage;
            return 2;
        }
        if (argc == 2 && std::string_view(argv[1]) == "--help") {
            std::cout << usage;
            return 0;
        }
        native::Versions versions;
        if (argc == 2 && std::string_view(argv[1]) == "--version") {
            std::cout << "kirimasim-formal-native " << KF_VERSION << "\nslang "
                      << versions.slangVersion() << " (" << KF_SLANG_REV << ")\nZ3 "
                      << versions.z3() << '\n';
            return 0;
        }
        auto args = parse(argc, argv, options);
        const auto &raw = args[1];
        int depth = 0;
        auto [end, err] = std::from_chars(raw.data(), raw.data() + raw.size(), depth);
        if (err != std::errc{} || end != raw.data() + raw.size() || depth < 2 || depth > 256)
            throw std::invalid_argument("depth must be 2..256 samples");
        if (!versions.supported()) throw std::invalid_argument("Z3 5.3.3 required");
        auto model = native::readDesign(args[0], args[2]);
        if (!std::filesystem::create_directory(args[3]))
            throw std::invalid_argument("output directory already exists");
        auto result = native::search(model, depth, options.budget);
        return native::report(model, depth, result, options, args[3]);
    } catch (const std::invalid_argument &e) {
        std::cerr << "invalid or unsupported: " << e.what() << '\n';
        return 2;
    } catch (const std::exception &e) {
        std::cerr << "error: " << e.what() << '\n';
        return 3;
    }
}
