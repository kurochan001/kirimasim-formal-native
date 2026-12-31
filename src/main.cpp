// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "signals.hpp"
#include "versions.hpp"
#include <algorithm>
#include <charconv>
#include <iostream>
#include <pthread.h>
#include <stdexcept>
#include <string_view>

namespace {
constexpr std::size_t stackSize = std::size_t{1} << 30;
constexpr std::string_view usage =
    "usage: kirimasim-formal-native TOP DEPTH SOURCE.sv NEW_DIR [options]\n"
    "       kirimasim-formal-native --induct LABEL TOP SOURCE.sv NEW_DIR [options]\n"
    "       kirimasim-formal-native --k-induct LABEL TOP K SOURCE.sv NEW_DIR [options]\n"
    "       kirimasim-formal-native --find-invariant LABEL TOP SOURCE.sv NEW_DIR [options]\n"
    "       kirimasim-formal-native --help | --version\n"
    "DEPTH is 2..256 samples. NEW_DIR must not exist.\n"
    "  --induct LABEL        Check a candidate for one assert or cover in induction.json\n"
    "  --k-induct LABEL      Check an assertion at K=1..255 in k-induction.json.\n"
    "                        Repeat the option to check several assertions together\n"
    "  --find-invariant LABEL\n"
    "                        Search for an invariant that proves an assertion and check it.\n"
    "                        Write invariant.json. Repeat the option for several assertions\n"
    "  --invariant EXPR      State predicate for --induct (default: negate the goal)\n"
    "  --goals cover|assert  Check only goals of this kind within the bound. List the others\n"
    "                        in skipped and keep the assumptions\n"
    "  --check-assumption LABEL\n"
    "                        Check this assumption as an assertion. Repeat for several\n"
    "  --check-assumptions-below-top\n"
    "                        Check assumptions in child instances and their descendants\n"
    "  --keep-assumption LABEL\n"
    "                        Keep this assumption with --check-assumptions-below-top. Repeat\n"
    "                        for several. In proofs all converted assumptions are targets\n"
    "  --skip LABEL          Leave out one assert or cover and list it in the report. Repeat the\n"
    "                        option for several of them\n"
    "  --free SIGNAL         Give a signal without a driver any value at each sample, like an\n"
    "                        input, and list it in the report. Repeat the option for several\n"
    "  --stable SIGNAL       Let an input or a signal inside the design keep one value, which can\n"
    "                        be any, for the whole run, and list it in the report. What drives\n"
    "                        it has no influence. Repeat the option for several signals\n"
    "  --period CLOCK=N[@M]  Let a clock have the period N and, if M is given, a rising edge at\n"
    "                        the time M, and list this in the report. Repeat the option for at\n"
    "                        least two clocks\n"
    "  --source FILE         Append a file after SOURCE.sv for a bounded check. Repeat in order\n"
    "  --single-unit         Compile SOURCE.sv and the appended files as one unit\n"
    "  --antecedents         Also check assertion triggers within the bound\n"
    "  --profile             Measure bounded solver queries and work per goal and pass\n"
    "  --details             Include reasons, budgets, signal types and versions\n"
    "  --query-timeout-ms N  Limit each solver query (default 3000 ms)\n"
    "  --total-timeout-s N   Limit elapsed search time from startup (default unlimited)\n"
    "  --memory-limit-mb N   End the search once Z3 holds N MiB (default unlimited)\n"
    "The limits require positive integers and enable --details. SIGINT, SIGTERM, SIGHUP and\n"
    "SIGXCPU end the search. The results so far are written before the process ends.\n";

unsigned positive(std::string_view key, std::string_view text) {
    int n = 0;
    auto [end, err] = std::from_chars(text.data(), text.data() + text.size(), n);
    if (err != std::errc{} || end != text.data() + text.size() || n <= 0)
        throw std::invalid_argument(std::string(key) +
                                    " requires a positive integer up to 2147483647");
    return static_cast<unsigned>(n);
}

// CLOCK=N or CLOCK=N@M.
void addPeriod(std::map<std::string, native::Period> &periods, std::string_view text) {
    constexpr unsigned most = 1'000'000;
    auto number = [&](std::string_view digits, unsigned least) {
        unsigned n = 0;
        auto [end, err] = std::from_chars(digits.data(), digits.data() + digits.size(), n);
        if (err != std::errc{} || end != digits.data() + digits.size() || n < least || n > most)
            throw std::invalid_argument("--period expects CLOCK=N or CLOCK=N@M with N from 1 to "
                                        "1000000 and M below N, not " + std::string(text));
        return n;
    };
    const auto split = text.rfind('=');
    const auto name = text.substr(0, split);
    auto digits = split == text.npos ? std::string_view() : text.substr(split + 1);
    native::Period period{0};
    if (const auto at = digits.find('@'); at != digits.npos) {
        period.phase = number(digits.substr(at + 1), 0);
        digits = digits.substr(0, at);
    }
    period.length = number(digits, period.phase.value_or(0) + 1);
    if (name.empty() || !periods.emplace(name, period).second)
        throw std::invalid_argument("invalid or repeated clock for --period");
}

struct Command : native::Options {
    std::optional<std::string> target, invariant;
    std::vector<std::string> kTargets, proved;
    native::Choices choices;
    bool antecedents = false;
};

std::vector<std::string> parse(int argc, char **argv, Command &options) {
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
        if (arg == "--single-unit" && !options.choices.singleUnit) {
            options.choices.singleUnit = true;
            continue;
        }
        if (arg == "--source" || arg.starts_with("--source=")) {
            if (arg == "--source" && ++i == argc)
                throw std::invalid_argument("missing value for --source");
            auto value = arg == "--source" ? std::string_view(argv[i]) : arg.substr(9);
            if (value.empty() || value.starts_with("--"))
                throw std::invalid_argument("expected a file for --source");
            options.choices.additional.emplace_back(value);
            continue;
        }
        options.details = true;
        if (arg == "--details" && !detailsSet) {
            detailsSet = true;
            continue;
        }
        if (arg == "--profile" && !options.budget.profile) {
            options.budget.profile = true;
            continue;
        }
        if (arg == "--antecedents" && !options.antecedents) {
            options.antecedents = true;
            continue;
        }
        if (arg == "--check-assumptions-below-top" && !options.choices.checkBelowTop) {
            options.choices.checkBelowTop = true;
            continue;
        }
        auto split = arg.find('=');
        auto key = arg.substr(0, split);
        if (key != "--query-timeout-ms" && key != "--total-timeout-s" &&
            key != "--memory-limit-mb" && key != "--induct" && key != "--invariant" &&
            key != "--k-induct" && key != "--find-invariant" && key != "--skip" &&
            key != "--free" && key != "--stable" && key != "--period" && key != "--goals" &&
            key != "--check-assumption" && key != "--keep-assumption")
            throw std::invalid_argument("unknown or repeated option: " + std::string(arg));
        if ((key == "--query-timeout-ms" && querySet) ||
            (key == "--total-timeout-s" && options.budget.totalSeconds) ||
            (key == "--memory-limit-mb" && options.budget.memoryMb) ||
            (key == "--goals" && options.choices.goals))
            throw std::invalid_argument("repeated option: " + std::string(key));
        if (split == arg.npos && ++i == argc)
            throw std::invalid_argument("missing value for " + std::string(key));
        auto value = split == arg.npos ? std::string_view(argv[i]) : arg.substr(split + 1);
        if (key == "--check-assumption" || key == "--keep-assumption") {
            auto &labels = key == "--check-assumption" ? options.choices.checkAssumptions
                                                       : options.choices.keepAssumptions;
            if (value.empty() || !labels.emplace(value).second)
                throw std::invalid_argument("invalid or repeated label for " + std::string(key));
            continue;
        }
        if (key == "--goals") {
            if (value != "cover" && value != "assert")
                throw std::invalid_argument("--goals expects cover or assert");
            options.choices.goals =
                value == "cover" ? native::Property::Cover : native::Property::Assert;
            continue;
        }
        if (key == "--k-induct" || key == "--find-invariant" || key == "--skip" ||
            key == "--free" || key == "--stable") {
            auto &labels = key == "--k-induct" ? options.kTargets
                           : key == "--skip"   ? options.choices.skipped
                           : key == "--free"   ? options.choices.free
                           : key == "--stable" ? options.choices.stable
                                               : options.proved;
            if (value.empty() || std::ranges::contains(labels, value))
                throw std::invalid_argument("invalid or repeated " +
                                            std::string(key == "--free" || key == "--stable"
                                                            ? "signal"
                                                            : "label") +
                                            " for " + std::string(key));
            labels.emplace_back(value);
            continue;
        }
        if (key == "--period") {
            addPeriod(options.choices.periods, value);
            continue;
        }
        if (key == "--induct" || key == "--invariant") {
            auto &dest = key == "--induct" ? options.target : options.invariant;
            if (dest || value.empty())
                throw std::invalid_argument("invalid or repeated " + std::string(key));
            dest = value;
            continue;
        }
        auto n = positive(key, value);
        if (key == "--query-timeout-ms") {
            options.budget.queryMs = n;
            querySet = true;
        } else if (key == "--total-timeout-s") {
            options.budget.totalSeconds = n;
        } else {
            options.budget.memoryMb = n;
        }
    }
    const auto &choices = options.choices;
    if (choices.singleUnit && choices.additional.empty())
        throw std::invalid_argument("--single-unit requires --source");
    if (!choices.additional.empty() &&
        (options.target || !options.kTargets.empty() || !options.proved.empty()))
        throw std::invalid_argument("--source is only available for bounded checks");
    if (!choices.keepAssumptions.empty() && !choices.checkBelowTop)
        throw std::invalid_argument("--keep-assumption requires --check-assumptions-below-top");
    for (const auto &label : choices.keepAssumptions)
        if (choices.checkAssumptions.contains(label))
            throw std::invalid_argument("cannot both check and keep assumption: " + label);
    if (choices.goals == native::Property::Cover &&
        (choices.checkBelowTop || !choices.checkAssumptions.empty()))
        throw std::invalid_argument("cannot check assumptions with --goals cover");
    if (options.budget.profile &&
        (options.target || !options.kTargets.empty() || !options.proved.empty()))
        throw std::invalid_argument("--profile is only available for bounded checks");
    if (options.choices.goals &&
        (options.target || !options.kTargets.empty() || !options.proved.empty()))
        throw std::invalid_argument("--goals is only available for bounded checks");
    if (options.choices.goals == native::Property::Cover && options.antecedents)
        throw std::invalid_argument("--antecedents requires assertions, not --goals cover");
    if (!options.kTargets.empty() &&
        (options.target || options.invariant || options.antecedents || args.size() != 4))
        throw std::invalid_argument(
            "expected --k-induct LABEL TOP K SOURCE.sv NEW_DIR (see --help)");
    if (!options.proved.empty() && (!options.kTargets.empty() || options.target ||
                                    options.invariant || options.antecedents || args.size() != 3))
        throw std::invalid_argument(
            "expected --find-invariant LABEL TOP SOURCE.sv NEW_DIR (see --help)");
    if (options.target && options.antecedents)
        throw std::invalid_argument("--antecedents is only available for bounded checks");
    if (options.target && args.size() != 3)
        throw std::invalid_argument("expected --induct LABEL TOP SOURCE.sv NEW_DIR (see --help)");
    if (!options.target && options.invariant)
        throw std::invalid_argument("--invariant requires --induct");
    if (!options.target && options.proved.empty() && args.size() != 4)
        throw std::invalid_argument("expected TOP DEPTH SOURCE.sv NEW_DIR (see --help)");
    return args;
}

// A signal still ends the process as usual before there is a place for results.
void createOutput(const std::filesystem::path &dir) {
    if (!std::filesystem::create_directory(dir))
        throw std::invalid_argument("output directory already exists");
    native::catchSignals();
}

int run(int argc, char **argv) {
    try {
        Command options;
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
        if (!versions.supported()) throw std::invalid_argument("Z3 5.3.3 required");
        if (options.target) {
            auto model = native::readDesign(args[0], args[1], options.choices, native::Use::Candidate);
            for (const auto &label : model.checkedAssumptions)
                if (label != *options.target)
                    throw std::invalid_argument("--induct can check only its own target: " + label);
            auto predicate = native::candidate(model, *options.target, options.invariant);
            createOutput(args[2]);
            auto result = native::checkCandidate(model, predicate, options.budget);
            return native::reportInduction(model, predicate, result, options.budget, args[2]);
        }
        if (!options.kTargets.empty()) {
            auto k = positive("K", args[1]);
            if (k > 255) throw std::invalid_argument("K must be 1..255");
            auto model = native::readDesign(args[0], args[2], options.choices, native::Use::Proof);
            auto plan = native::prepareKInduction(model, options.kTargets);
            createOutput(args[3]);
            auto result = native::kInduct(model, plan, k, options.budget);
            return native::reportKInduction(model, plan, k, result, options.budget, args[3]);
        }
        if (!options.proved.empty()) {
            auto model = native::readDesign(args[0], args[1], options.choices, native::Use::Proof);
            auto plan = native::prepareKInduction(model, options.proved);
            createOutput(args[2]);
            auto result = native::findInvariant(model, plan, options.budget);
            return native::reportInvariant(model, plan, result, options.budget, args[2]);
        }
        const auto &raw = args[1];
        int depth = 0;
        auto [end, err] = std::from_chars(raw.data(), raw.data() + raw.size(), depth);
        if (err != std::errc{} || end != raw.data() + raw.size() || depth < 2 || depth > 256)
            throw std::invalid_argument("depth must be 2..256 samples");
        auto model = native::readDesign(args[0], args[2], options.choices);
        if (options.antecedents && !model.looksAtEverySample())
            throw std::invalid_argument(
                "--antecedents requires a single clock with one edge and without a gate");
        native::separateClocks(model);
        createOutput(args[3]);
        auto result = native::search(model, depth, options.budget);
        // Run diagnostics after the regular search so they cannot change its
        // solver state, witnesses or verdict. Both passes share the same deadline.
        std::optional<native::Result> antecedents;
        if (options.antecedents)
            antecedents =
                native::search(model, depth, options.budget, native::SearchMode::Antecedents);
        return native::report(model, depth, result, options, args[3],
                              antecedents ? &*antecedents : nullptr);
    } catch (const std::invalid_argument &e) {
        std::cerr << "invalid or unsupported: " << e.what() << '\n';
        return 2;
    } catch (const std::exception &e) {
        std::cerr << "error: " << e.what() << '\n';
        return 3;
    }
}
} // namespace

// The checker, slang and Z3 follow expressions by recursion. A design with a long chain of
// assignments needs far more stack for that than the first thread of a process has.
int main(int argc, char **argv) {
    struct Job {
        int argc;
        char **argv;
        int code = 3;
    } job{argc, argv};
    auto start = [](void *given) -> void * {
        auto &job = *static_cast<Job *>(given);
        job.code = run(job.argc, job.argv);
        return nullptr;
    };
    pthread_attr_t attributes;
    pthread_t thread;
    pthread_attr_init(&attributes);
    // The system only takes the memory that is in use.
    const bool started = !pthread_attr_setstacksize(&attributes, stackSize) &&
                         !pthread_create(&thread, &attributes, start, &job);
    pthread_attr_destroy(&attributes);
    if (started)
        pthread_join(thread, nullptr);
    else
        start(&job);
    native::raiseCaughtSignal();
    return job.code;
}
