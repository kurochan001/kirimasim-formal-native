// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "induction.hpp"
#include "versions.hpp"
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <tuple>
#include <utility>

namespace native {
namespace {
// The file gets its name once it is complete, so an interrupted run leaves none
// that is cut short.
class NewFile {
    std::filesystem::path path, part;
    std::ofstream out;

  public:
    explicit NewFile(const std::filesystem::path &path) : path(path), part(path) {
        part += ".part";
        out.exceptions(std::ios::badbit | std::ios::failbit);
        out.open(part);
    }
    std::ostream &stream() { return out; }
    void finish() {
        out.close();
        std::filesystem::rename(part, path);
    }
};

// The names of the bits that are inputs of their own, with the vector and their place in it.
std::map<std::string, std::pair<std::string, std::size_t>> splitBits(const Model &model) {
    std::map<std::string, std::pair<std::string, std::size_t>> result;
    for (const auto &[name, split] : model.splitInputs)
        for (std::size_t i = 0; i < split.bits.size(); ++i)
            result.emplace(split.bits[i], std::pair(name, i));
    return result;
}

// The same frame with the inout ports in place of the inputs that stand for everything outside.
// The bits that the design drives are "z".
Frame withPorts(const Model &model, Frame frame, const Frame &driven) {
    std::map<std::string, std::string> ports;
    for (const auto &[name, port] : model.inouts)
        if (port.driven) ports.emplace(port.outside, name);
    for (auto &[name, digits] : frame) {
        const auto port = ports.find(name);
        if (port == ports.end()) continue;
        name = port->second;
        const auto &bits = std::ranges::find(driven, name, &Frame::value_type::first)->second;
        for (std::size_t i = 0; i < digits.size(); ++i)
            if (bits.at(i) == '1') digits[i] = 'z';
    }
    return frame;
}

// The same frame with the vectors of the design. A frame without some bit does not depend on it,
// so any value will do.
Frame joined(const Model &model, const Frame &frame) {
    if (model.splitInputs.empty()) return frame;
    const auto places = splitBits(model);
    Frame result;
    std::map<std::string, std::size_t> found;
    for (const auto &[name, digits] : frame) {
        const auto place = places.find(name);
        if (place == places.end()) {
            result.emplace_back(name, digits);
            continue;
        }
        const auto &[vector, bit] = place->second;
        const auto width = model.splitInputs.at(vector).bits.size();
        const auto [entry, isNew] = found.try_emplace(vector, result.size());
        if (isNew) result.emplace_back(vector, std::string(width, '0'));
        result[entry->second].second[width - 1 - bit] = digits.front();
    }
    return result;
}

// The registers that the checker added belong only to the frames of a proof.
void writeTrace(std::ostream &out, const Model &model, const Witness &witness, bool helpers) {
    out << '[';
    for (std::size_t t = 0; t < witness.trace.size(); ++t) {
        out << (t ? ",{" : "{");
        const auto frame = model.inouts.empty()
                               ? witness.trace[t]
                               : withPorts(model, witness.trace[t], witness.driven.at(t));
        bool first = true;
        for (const auto &[name, digits] : joined(model, frame)) {
            if (!helpers && model.isHidden(name)) continue;
            const bool flag = model.flagsOfX.contains(name);
            out << (first ? "" : ",") << '"' << (flag ? model.bitName(name, 0) : name) << "\":";
            if (digits.size() == 1 && digits != "z")
                out << digits;
            else
                out << '"' << digits << '"';
            first = false;
        }
        out << '}';
    }
    out << ']';
}

// The name of a file can contain any character.
std::string escaped(std::string_view text) {
    std::string result;
    for (const char c : text) {
        if (static_cast<unsigned char>(c) < 0x20) {
            constexpr std::string_view digits = "0123456789abcdef";
            result += "\\u00";
            result += digits[static_cast<unsigned char>(c) / 16];
            result += digits[static_cast<unsigned char>(c) % 16];
            continue;
        }
        if (c == '"' || c == '\\') result += '\\';
        result += c;
    }
    return result;
}

void writeUnknownReads(std::ostream &out, const Model &model,
                       const std::vector<UnknownRead> &unknown) {
    if (unknown.empty()) return;
    // One literal can stand for several values, as in a loop or a function.
    std::set<std::tuple<int, std::string_view, std::string, std::string>> reads;
    for (const auto &[read, sample, digits, moment] : unknown) {
        const auto &one = model.outsideReads.at(read);
        if (!one.processes.empty())
            reads.emplace(sample, "last_writer", one.processes.at(digits == "1"), "");
        else if (!one.literal.empty())
            reads.emplace(sample, "literal", one.literal, "");
        else if (!one.start.empty())
            reads.emplace(sample, "before_start", one.start, "");
        else if (!one.comparison.empty())
            reads.emplace(sample, "comparison", one.comparison, "");
        else if (!one.holding.empty())
            reads.emplace(sample, "held", one.holding, "");
        else if (!one.floating.empty())
            reads.emplace(sample, "floating", one.floating, "");
        else if (!one.conflict.empty())
            reads.emplace(sample, "conflict", one.conflict, "");
        else if (!one.glitch.empty())
            reads.emplace(sample, digits == "1" ? "glitch" : "no_glitch", one.glitch, "");
        else if (!one.call.empty())
            reads.emplace(sample, "call", one.call,
                          R"(,"function":")" + one.function + '"' +
                              (one.argument.empty() ? ""
                                                    : R"(,"argument":")" + one.argument + '"') +
                              R"(,"value":")" + digits + '"' +
                              (one.combinational ? R"(,"combinational":true)" : ""));
        else if (!one.late.empty())
            reads.emplace(sample, digits == "1" ? "read_before_change" : "read_after_change",
                          one.late, "");
        else
            reads.emplace(sample, "memory", one.memory, "");
    }
    out << R"(,"unknown_reads":[)";
    std::string_view next;
    for (const auto &[sample, kind, name, result] : reads)
        out << std::exchange(next, ",") << R"({")" << kind << R"(":")" << escaped(name)
            << R"(","sample":)" << sample << result << '}';
    out << ']';
}

// At a moment without a pulse all inputs have the values of the sample. Only the first one
// between two others can matter, so number the moments without the rest.
std::vector<Pulse> renumbered(std::vector<Pulse> pulses) {
    std::map<int, std::map<int, int>> numbers;
    for (const auto &pulse : pulses)
        numbers[pulse.sample][pulse.moment] = 0;
    for (auto &[sample, moments] : numbers) {
        int last = -1, next = -1;
        for (auto &[moment, number] : moments) {
            next += moment > last + 1 ? 2 : 1;
            last = moment;
            number = next;
        }
    }
    for (auto &pulse : pulses)
        pulse.moment = numbers.at(pulse.sample).at(pulse.moment);
    return pulses;
}

// The first edge of a clock tells its level before. Without an edge nothing would tell that it is
// high for the whole trace, which keeps a clock that logic joins from others high as well.
void writeHighClocks(std::ostream &out, const Model &model, const Trace &trace) {
    if (std::ranges::all_of(model.outsideReads, [](auto &read) { return read.glitch.empty(); }))
        return;
    auto isOne = [](const Frame &frame, const std::string &name) {
        return std::ranges::contains(frame, std::pair{name, std::string("1")});
    };
    std::string_view next = R"(,"high_clocks":[)";
    for (const auto &clock : model.clocks)
        if (clock.isInput() && clock.rising && clock.other && isOne(trace.front(), clock.name) &&
            std::ranges::none_of(trace, [&](const Frame &frame) {
                return isOne(frame, clock.tick()) ||
                       isOne(frame, model.clocks[*clock.other].tick());
            }))
            out << std::exchange(next, ",") << '"' << clock.name << '"';
    if (next == ",") out << ']';
}

// Samples show only the settled level of a reset, so list the pulses separately.
// Also list the reads outside the declared range and the X literals that the witness needs.
void writeWitness(std::ostream &out, const Model &model, const Witness &witness,
                  std::string_view key = "trace", bool helpers = false) {
    out << ",\"" << key << "\":";
    writeTrace(out, model, witness, helpers);
    if (!witness.pulses.empty()) {
        out << R"(,"reset_pulses":[)";
        // The order matters only if a reset needs several levels at once.
        const bool ordered = std::ranges::any_of(
            model.resets, [](const auto &reset) { return !reset.products.empty(); });
        const auto pulses = renumbered(witness.pulses);
        const auto places = splitBits(model);
        for (std::size_t i = 0; i < pulses.size(); ++i) {
            const auto &pulse = pulses[i];
            out << (i ? "," : "") << R"({"input":")";
            if (auto place = places.find(pulse.input); place != places.end())
                out << place->second.first << R"(","bit":)" << place->second.second;
            else
                out << pulse.input << '"';
            out << R"(,"before_sample":)" << pulse.sample;
            if (ordered) out << R"(,"moment":)" << pulse.moment;
            out << '}';
        }
        out << ']';
    }
    writeUnknownReads(out, model, witness.unknownReads);
    if (witness.isBalanced(model))
        out << R"(,"balanced_clocks":true)";
    if (witness.mayBeCanceled) out << R"(,"may_be_canceled":true)";
    if (witness.end) {
        const auto &ending = model.endings.at(witness.end->ending);
        out << R"(,"simulation_ends":{"call":")" << ending.call << R"(","place":")"
            << escaped(ending.place) << R"(","sample":)" << witness.end->sample << '}';
    }
    writeHighClocks(out, model, witness.trace);
}

// The assumptions, and what the user left out.
void writeAssumptions(std::ostream &out, const Model &model) {
    auto list = [&](std::string_view key, const auto &names) {
        out << ",\"" << key << "\":[";
        for (bool first = true; const auto &name : names)
            out << (std::exchange(first, false) ? "\"" : ",\"") << name << '"';
        out << ']';
    };
    std::vector<std::string> assumed;
    for (const auto &p : model.properties)
        if (p.kind == Property::Assume && !p.id.empty()) assumed.push_back(p.id);
    list("assumptions", assumed);
    if (!model.checkedAssumptions.empty()) list("checked_assumptions", model.checkedAssumptions);
    auto table = [&](std::string_view key, const std::map<std::string, std::string> &entries) {
        if (entries.empty()) return;
        out << ",\"" << key << "\":{";
        for (bool first = true; const auto &[name, text] : entries)
            out << (std::exchange(first, false) ? "\"" : ",\"") << name << R"(":")"
                << escaped(text) << '"';
        out << '}';
    };
    table("unlabelled", model.unlabelled);
    if (!model.settled.empty()) list("combinational", model.settled);
    if (!model.skipped.empty()) list("skipped", model.skipped);
    table("imported", model.imported);
    table("incomplete", model.incomplete);
    std::set<std::string> free;
    for (const auto &[signal, name] : model.free)
        free.insert(name);
    if (!free.empty()) list("free", free);
    if (!model.stable.empty()) list("stable", model.stable);
    if (!model.periods.empty()) {
        out << R"(,"periods":[)";
        for (std::string_view next; const auto &[clock, period] : model.periods) {
            out << std::exchange(next, ",") << R"({"clock":")" << clock << R"(","period":)"
                << period.length;
            if (period.phase) out << R"(,"phase":)" << *period.phase;
            out << '}';
        }
        out << ']';
    }
}

// The verdict depends on this assumption, so every report has it.
void writeDelays(std::ostream &out, const Model &model) {
    if (model.ignoresDelays) out << R"(,"delays":"ignored")";
}

// The words of large memories that the traces have.
using Words = std::map<std::string, Access>;

void addWords(Words &words, const Model &model, const Result &result) {
    if (model.large.empty()) return;
    for (const auto &finding : result.findings)
        if (!finding.trace.empty())
            for (const auto &[name, digits] : finding.trace.front())
                if (auto word = model.largeWord(name)) words.emplace(name, *word);
}

void writeSignals(std::ostream &out, const Model &model, bool details = false,
                  const Words &words = {}) {
    // Most designs use the rising edge of "clk", which needs no entry.
    auto writeClock = [&](const Clock &clock) {
        out << R"({"name":")" << clock.name << R"(","edge":")"
            << (clock.rising ? "posedge" : "negedge") << '"';
        if (const auto &vector = clock.vector)
            out << R"(,"vector":{"name":")" << vector->name << R"(","width":)" << vector->width
                << R"(,"bit":)" << vector->bit << '}';
        out << '}';
    };
    const auto &clock = model.clocks.front();
    if (!model.hasClock()) {
        out << R"(,"clocks":[])";
    } else if (model.hasSeveralClocks()) {
        out << R"(,"clocks":[)";
        for (std::string_view next; const auto &one : model.clocks) {
            if (!one.isInput()) break;
            out << std::exchange(next, ",");
            writeClock(one);
        }
        out << ']';
    } else if (clock.name != "clk" || !clock.rising) {
        out << R"(,"clock":)";
        writeClock(clock);
    }
    // Declared ranges from the left.
    auto writeRanges = [&](const std::vector<std::pair<int, int>> &ranges) {
        out << '[';
        for (std::string_view next; const auto &[left, right] : ranges)
            out << std::exchange(next, ",") << '[' << left << ',' << right << ']';
        out << ']';
    };
    if (!model.inputArrays.empty()) {
        out << R"(,"arrays":{)";
        for (std::string_view next; const auto &[name, ranges] : model.inputArrays) {
            out << std::exchange(next, ",") << '"' << name << R"(":)";
            writeRanges(ranges);
        }
        out << '}';
    }
    if (!model.interfaces.empty()) {
        out << R"(,"interfaces":{)";
        for (std::string_view next; const auto &[name, interface] : model.interfaces) {
            out << std::exchange(next, ",") << '"' << name << R"(":{"type":")" << interface.type
                << R"(","modport":")" << interface.modport << '"';
            if (!interface.ranges.empty()) {
                out << R"(,"ranges":)";
                writeRanges(interface.ranges);
            }
            out << '}';
        }
        out << '}';
    }
    if (!model.large.empty()) {
        out << R"(,"large_memories":{)";
        for (std::string_view next; const auto &[name, memory] : model.large) {
            out << std::exchange(next, ",") << '"' << name << R"(":)";
            writeRanges(memory.ranges);
        }
        out << '}';
    }
    out << R"(,"signals":{)";
    bool first = true;
    auto inputs = model.inputs;
    for (const auto &[name, split] : model.splitInputs) {
        for (const auto &bit : split.bits)
            inputs.erase(bit);
        inputs.emplace(name, split.type);
    }
    for (const auto &[name, port] : model.inouts)
        if (port.driven) {
            inputs.erase(port.outside);
            inputs.emplace(name, port.type);
        }
    auto states = model.states;
    auto storage = details ? model.storage : std::map<std::string, std::string>();
    for (const auto &[name, word] : words) {
        states.emplace(name, model.large.at(word.memory).type);
        if (auto it = storage.find(word.memory); it != storage.end())
            storage.emplace(name, it->second + name.substr(word.memory.size()));
    }
    for (const auto *group : {&std::as_const(inputs), &std::as_const(states)}) {
        for (const auto &[name, type] : *group) {
            if (model.isHidden(name)) continue;
            if (!first) out << ',';
            first = false;
            const bool ticks = model.hasSeveralClocks() && group == &inputs &&
                               std::ranges::contains(model.clocks, name, &Clock::tick);
            out << '"' << name << R"(":{"kind":")"
                << (ticks                      ? "clock"
                    : model.free.contains(name) ? "free"
                    : model.fixed.contains(name) ? "fixed"
                    : model.inouts.contains(name) ? "inout"
                    : group == &inputs || model.stable.contains(name) ? "input"
                                                                      : "state")
                << R"(","width":)" << type.width << R"(,"signed":)"
                << (type.isSigned ? "true" : "false") << R"(,"left":)" << type.left
                << R"(,"right":)" << type.right;
            if (auto it = storage.find(name); it != storage.end())
                out << R"(,"storage":")" << it->second << '"';
            if (auto it = model.partOf.find(name); details && it != model.partOf.end())
                out << R"(,"part_of":")" << it->second << '"';
            if (auto it = model.started.find(name); details && it != model.started.end())
                out << R"(,"started_by":")" << it->second.function << '"';
            out << '}';
        }
    }
    out << '}';
}

void writeDetails(std::ostream &out, const Model &model, const Budget &budget,
                  const Words &words = {}) {
    writeDelays(out, model);
    out << R"(,"budget":{"query_timeout_ms":)" << budget.queryMs << R"(,"total_timeout_s":)";
    if (budget.totalSeconds)
        out << *budget.totalSeconds;
    else
        out << "null";
    if (budget.memoryMb) out << R"(,"memory_limit_mb":)" << *budget.memoryMb;
    Versions versions;
    out << R"(},"versions":{"native":")" << KF_VERSION << R"(","slang":")"
        << versions.slangVersion() << R"(","slang_revision":")" << KF_SLANG_REV << R"(","z3":")"
        << versions.z3() << R"("})";
    writeSignals(out, model, true, words);
}

std::string_view reason(const Finding &finding, const Result &result, int depth) {
    if (!finding.trace.empty()) return "witness";
    if (finding.checkedSamples == depth) return "bound_exhausted";
    if (finding.stop) return nameOf(*finding.stop);
    if (result.firstIllegal >= 0) return "inconsistent";
    if (result.pathStop) return nameOf(*result.pathStop);
    throw std::logic_error("incomplete goal without a reason");
}

void writeMetrics(std::ostream &out, const Metrics &value) {
    auto micros = [](Metrics::Duration time) {
        return std::chrono::duration_cast<std::chrono::microseconds>(time).count();
    };
    out << R"({"elapsed_us":)" << micros(value.elapsed) << R"(,"solver_us":)"
        << micros(value.solver) << R"(,"queries":)" << value.queries << R"(,"attempts":)"
        << value.attempts << R"(,"rlimit_count":)" << value.units;
    if (value.slowestSample >= 0)
        out << R"(,"slowest_sample":)" << value.slowestSample << R"(,"longest_us":)"
            << micros(value.longest);
    out << '}';
}

void writeProfile(std::ostream &out, const Model &model, const Result &result, bool antecedents) {
    out << R"({"shared":)";
    writeMetrics(out, result.shared);
    out << R"(,"goals":{)";
    bool first = true;
    for (std::size_t i = 0; i < result.findings.size(); ++i) {
        const auto &p = model.properties[i];
        if (antecedents ? !p.hasAntecedent() : p.kind == Property::Assume) continue;
        out << (first ? "" : ",") << '"' << p.id << R"(":)";
        writeMetrics(out, result.findings[i].metrics);
        first = false;
    }
    out << "}}";
}

void writeAntecedent(std::ostream &out, const Model &model, const Property &property,
                     const Result &result, std::size_t index, int depth) {
    const auto &check = result.findings.at(index);
    const auto &trace = check.trace;
    const char *status = !trace.empty()                  ? "REACHED"
                         : check.checkedSamples == depth ? "NOT_REACHED"
                                                         : "INCONCLUSIVE";
    out << R"(,"antecedent":{"status":")" << status << R"(","reason":")"
        << reason(check, result, depth) << R"(","checked_samples":)" << check.checkedSamples;
    if (!trace.empty()) {
        auto last = trace.size() - 1;
        out << R"(,"sample":)" << last - property.rhs.back().offset << R"(,"completion_sample":)"
            << last;
        writeWitness(out, model, check);
    }
    out << '}';
}
} // namespace

int report(const Model &model, int depth, const Result &result, const Options &options,
           const std::filesystem::path &dir, const Result *antecedents) {
    bool inconsistent = result.firstIllegal >= 0;
    bool pending = result.pathStop.has_value();
    bool failed = false, uncovered = false, anyAssert = false;
    NewFile file(dir / "report.json");
    auto &out = file.stream();
    out << "{\"schema\":\"kirimasim-formal/1\",\"backend\":\"native\",\"top\":\"" << model.top
        << "\",\"depth\":" << depth;
    if (!model.sources.empty()) {
        out << ",\"compilation\":\"" << (model.singleUnit ? "single-unit" : "file-units")
            << "\",\"sources\":[";
        const char *next = "";
        for (const auto &source : model.sources)
            out << std::exchange(next, ",") << '"' << escaped(source) << '"';
        out << ']';
    }
    writeAssumptions(out, model);
    out << ",\"properties\":[";
    bool first = true;
    for (std::size_t i = 0; i < model.properties.size(); ++i) {
        const auto &p = model.properties[i];
        if (p.kind == Property::Assume) continue;
        const auto &finding = result.findings.at(i);
        const auto &trace = finding.trace;
        bool incomplete = finding.checkedSamples < depth;
        pending |= finding.stop.has_value();
        bool check = p.kind == Property::Assert;
        anyAssert |= check;
        failed |= check && !trace.empty();
        uncovered |= !check && trace.empty();
        const char *state = !trace.empty() ? (check ? "FAILED" : "COVERED")
                            : incomplete   ? "INCONCLUSIVE"
                            : check        ? "BOUNDED_SAFE"
                                           : "NOT_REACHED";
        out << (first ? "" : ",") << "{\"id\":\"" << p.id << "\",\"kind\":\""
            << (check ? "assert" : "cover") << "\",\"status\":\"" << state << '"';
        if (options.details)
            out << R"(,"reason":")" << reason(finding, result, depth) << R"(","checked_samples":)"
                << finding.checkedSamples;
        if (antecedents && p.hasAntecedent())
            writeAntecedent(out, model, p, *antecedents, i, depth);
        if (!trace.empty()) {
            out << ",\"sample\":" << trace.size() - 1;
            writeWitness(out, model, finding);
        }
        out << '}';
        first = false;
    }
    bool undecided = pending || uncovered;
    const char *status = inconsistent ? "INCONSISTENT"
                         : failed     ? "FAILED"
                         : undecided  ? "INCONCLUSIVE"
                         : anyAssert  ? "BOUNDED_SAFE"
                                      : "COVERED";
    out << "],\"status\":\"" << status << '"';
    if (inconsistent) out << ",\"first_illegal\":" << result.firstIllegal;
    Words words;
    addWords(words, model, result);
    if (antecedents) addWords(words, model, *antecedents);
    if (options.details) {
        writeDetails(out, model, options.budget, words);
    } else {
        writeDelays(out, model);
        if (model.hasVectors() || model.hasSeveralClocks())
            writeSignals(out, model, false, words);
    }
    if (options.budget.profile) {
        out << R"(,"profile":{"properties":)";
        writeProfile(out, model, result, false);
        if (antecedents) {
            out << R"(,"antecedents":)";
            writeProfile(out, model, *antecedents, true);
        }
        out << '}';
    }
    if (result.pathStop && (options.details || result.pathStop == Stop::Interrupted))
        out << R"(,"stop_reason":")" << nameOf(*result.pathStop) << '"';
    out << "}\n";
    file.finish();
    std::cout << status << '\n';
    return inconsistent ? 2 : failed ? 1 : undecided ? 4 : 0;
}

static void writeObligation(std::ostream &out, const Model &model, const Obligation &check) {
    out << R"({"status":")";
    if (check.stop) {
        out << R"(INCONCLUSIVE","reason":")" << nameOf(*check.stop) << '"';
    } else if (!check.trace.empty()) {
        out << "SAT\"";
        writeWitness(out, model, check, "frames", true);
    } else {
        out << "UNSAT\"";
    }
    out << '}';
}

// The result of the initialized search for one assertion.
static void writeBase(std::ostream &out, const Model &model, const Result &base, std::size_t index,
                      int depth) {
    const auto &finding = base.findings.at(index);
    out << R"("base":{"checked_samples":)" << finding.checkedSamples << R"(,"status":")";
    if (!finding.trace.empty()) {
        out << R"(SAT","sample":)" << finding.trace.size() - 1;
        writeWitness(out, model, finding, "frames");
    } else if (base.firstIllegal >= 0 || finding.stop || base.pathStop) {
        out << R"(INCONCLUSIVE","reason":")" << reason(finding, base, depth) << '"';
    } else {
        out << "UNSAT\"";
    }
    out << '}';
}

// Each query gets a file of its own for a second solver.
static void writeFormula(std::ostream &out, const std::filesystem::path &dir,
                         const std::string &name, const std::string &query) {
    NewFile file(dir / (name + ".smt2"));
    file.stream() << query;
    file.finish();
    out << R"(,"formula":")" << name << R"(.smt2")";
}

static void writeLegalPaths(std::ostream &out, const Model &model, const LegalPaths &paths,
                            const std::filesystem::path &dir) {
    out << R"(,"legal_paths":{"status":")" << (paths.endless() ? "ENDLESS" : "INCONCLUSIVE") << '"';
    if (!paths.formula.empty()) {
        writeFormula(out, dir, "continuation", paths.formula);
    } else if (paths.loopStart >= 0) {
        out << R"(,"loop_start":)" << paths.loopStart << R"(,"sample":)"
            << paths.loop.trace.size() - 1;
        writeWitness(out, model, paths.loop, "frames", true);
    } else {
        out << R"(,"reason":")" << (paths.stop ? nameOf(*paths.stop) : "bound_exhausted")
            << R"(","checked_samples":)" << paths.checkedSamples;
    }
    out << '}';
}

// Registers that the checker added. The invariant and the frames of a step can contain them.
static void writeHelpers(std::ostream &out, const KPlan &plan) {
    const auto &model = plan.proof;
    if (!model.waits.empty()) {
        out << R"(,"waits":[)";
        for (std::string_view next; const auto &[name, wait] : model.waits)
            out << std::exchange(next, ",") << R"({"name":")" << name << R"(","clock":")"
                << model.clocks[wait.clock].tick() << R"(","width":)" << model.states.at(name).width
                << R"(,"period":)" << wait.period << '}';
        out << ']';
    }
    if (!model.openGates.empty()) {
        out << R"(,"open_gates":[)";
        for (std::string_view next; const auto &[name, clock] : model.openGates)
            out << std::exchange(next, ",") << R"({"name":")" << name << R"(","clock":")"
                << model.clocks[clock].name << R"("})";
        out << ']';
    }
    if (model.helpers.empty()) return;
    out << R"(,"helpers":[)";
    for (std::size_t i = 0; i < model.helpers.size(); ++i) {
        const auto &helper = model.helpers[i];
        const auto &type = model.states.at(helper.name);
        out << (i ? "," : "") << R"({"name":")" << helper.name << R"(","label":")" << helper.label
            << R"(","width":)" << type.width << R"(,"signed":)"
            << (type.isSigned ? "true" : "false");
        if (model.clocks.size() > 1)
            out << R"(,"clock":")" << model.clocks[helper.clock].tick() << '"';
        std::string reset;
        for (const auto &source : helper.resets)
            reset += (reset.empty() ? "" : " || ") + std::string(source.level ? "" : "!") +
                     source.signal;
        const auto cleared = helper.cleared && helper.isDescribed
                                 ? textOf(model, *helper.cleared)
                                 : std::nullopt;
        // Without the condition the next value alone would be wrong.
        if (auto next = textOf(model, helper.next); next && (cleared || !helper.cleared))
            out << R"(,"next":")" << *next << '"';
        if (cleared) reset = *cleared;
        if (!reset.empty()) out << R"(,"reset":")" << reset << '"';
        out << '}';
    }
    out << ']';
}

int reportInduction(const Model &model, const Candidate &candidate, const CheckedCandidate &result,
                    const Budget &budget, const std::filesystem::path &dir) {
    NewFile file(dir / "induction.json");
    auto &out = file.stream();
    out << R"({"schema":"kirimasim-formal/induction/1","backend":"native","top":")" << model.top
        << R"(","target":{"id":")" << candidate.target.id << R"(","kind":")"
        << (candidate.target.kind == Property::Assert ? "assert" : "cover") << R"("},"invariant":")"
        << candidate.expression << '"';
    writeAssumptions(out, model);
    out << R"(,"checks":{)";
    bool sat = false, pending = false;
    auto write = [&](std::string_view name, const Obligation &check) {
        sat |= !check.trace.empty();
        pending |= check.stop.has_value();
        out << '"' << name << R"(":)";
        writeObligation(out, model, check);
    };
    write("initiation", result.checks.initiation);
    out << ',';
    write("closure", result.checks.closure);
    out << ',';
    write("exclusion", result.checks.exclusions.front());
    out << '}';
    // Without a path that goes on forever, UNSAT says nothing about later samples.
    const bool inconsistent = result.firstIllegal >= 0;
    if (!sat) pending |= !result.paths || !result.paths->endless();
    auto status = inconsistent ? "INCONSISTENT"
                  : sat        ? "CANDIDATE_REJECTED"
                  : pending    ? "INCONCLUSIVE"
                               : "ALL_UNSAT";
    if (result.paths) writeLegalPaths(out, model, *result.paths, dir);
    out << R"(,"status":")" << status << '"';
    if (inconsistent) out << R"(,"first_illegal":)" << result.firstIllegal;
    writeDetails(out, model, budget);
    out << "}\n";
    file.finish();
    std::cout << status << '\n';
    return inconsistent ? 2 : sat ? 1 : pending ? 4 : 0;
}

int reportKInduction(const Model &model, const KPlan &plan, int k, const KInduction &result,
                     const Budget &budget, const std::filesystem::path &dir) {
    const auto &base = result.base;
    bool inconsistent = base.firstIllegal >= 0;
    bool failed = false, pending = base.pathStop.has_value(), stepSat = false;
    for (std::size_t i = 0; i < plan.targets.size(); ++i) {
        const auto &finding = base.findings.at(plan.targets[i].index);
        failed |= !finding.trace.empty();
        pending |= finding.stop || result.steps.at(i).stop;
        stepSat |= !result.steps.at(i).trace.empty();
    }
    // Without a path that goes on forever, UNSAT says nothing about later samples.
    if (!stepSat) pending |= !result.paths || !result.paths->endless();
    auto status = inconsistent ? "INCONSISTENT"
                  : failed     ? "BASE_FAILED"
                  : pending    ? "INCONCLUSIVE"
                  : stepSat    ? "STEP_SAT"
                               : "ALL_UNSAT";
    NewFile file(dir / "k-induction.json");
    auto &out = file.stream();
    // One label keeps the original layout. Several labels have checks of their own.
    const bool single = plan.targets.size() == 1;
    out << R"({"schema":"kirimasim-formal/k-induction/1","backend":"native","top":")" << model.top
        << '"';
    if (single) out << R"(,"target":")" << plan.targets.front().step.id << '"';
    out << R"(,"k":)" << k << R"(,"first_sample":)" << plan.firstSample
        << R"(,"simple_path":true)";
    if (plan.history) out << R"(,"step_history_samples":)" << plan.history;
    writeAssumptions(out, model);
    writeHelpers(out, plan);
    auto writeChecks = [&](std::size_t i) {
        out << R"("checks":{)";
        writeBase(out, model, base, plan.targets[i].index, result.depth);
        out << R"(,"step":)";
        writeObligation(out, plan.proof, result.steps.at(i));
        out << '}';
    };
    if (single) {
        out << ',';
        writeChecks(0);
    } else {
        out << R"(,"targets":[)";
        for (std::size_t i = 0; i < plan.targets.size(); ++i) {
            out << (i ? "," : "") << R"({"id":")" << plan.targets[i].step.id << R"(",)";
            writeChecks(i);
            out << '}';
        }
        out << ']';
    }
    if (result.paths) writeLegalPaths(out, plan.proof, *result.paths, dir);
    out << R"(,"status":")" << status << '"';
    if (inconsistent) out << R"(,"first_illegal":)" << base.firstIllegal;
    if (base.pathStop) out << R"(,"stop_reason":")" << nameOf(*base.pathStop) << '"';
    writeDetails(out, model, budget);
    out << "}\n";
    file.finish();
    std::cout << status << '\n';
    return inconsistent ? 2 : failed ? 1 : (pending || stepSat) ? 4 : 0;
}

int reportInvariant(const Model &model, const KPlan &plan, const FoundInvariant &result,
                    const Budget &budget, const std::filesystem::path &dir) {
    const auto &base = result.base;
    const bool inconsistent = base.firstIllegal >= 0;
    bool failed = false, stopped = base.pathStop.has_value();
    for (const auto &target : plan.targets) {
        failed |= !base.findings.at(target.index).trace.empty();
        stopped |= base.findings.at(target.index).stop.has_value();
    }
    if (result.checks) {
        stopped |= result.checks->initiation.stop || result.checks->closure.stop;
        for (const auto &check : result.checks->exclusions)
            stopped |= check.stop.has_value();
        stopped |= !result.paths || !result.paths->endless();
    }
    auto status = inconsistent                ? "INCONSISTENT"
                  : failed                    ? "FAILED"
                  : stopped || !result.checks ? "INCONCLUSIVE"
                                              : "INVARIANT_FOUND";
    NewFile file(dir / "invariant.json");
    auto &out = file.stream();
    auto writeCheck = [&](const std::string &name, const Obligation &check) {
        out << R"({"status":")" << (check.stop ? "INCONCLUSIVE" : "UNSAT") << '"';
        if (check.stop) out << R"(,"reason":")" << nameOf(*check.stop) << '"';
        writeFormula(out, dir, name, check.formula);
        out << '}';
    };
    out << R"({"schema":"kirimasim-formal/invariant/1","backend":"native","top":")" << model.top
        << '"';
    writeAssumptions(out, model);
    writeHelpers(out, plan);
    out << R"(,"depth":)" << result.depth << R"(,"targets":[)";
    for (std::size_t i = 0; i < plan.targets.size(); ++i) {
        const auto index = plan.targets[i].index;
        out << (i ? "," : "") << R"({"id":")" << model.properties.at(index).id
            << R"(","checks":{)";
        writeBase(out, model, base, index, result.depth);
        if (result.checks) {
            out << R"(,"exclusion":)";
            writeCheck("exclusion-" + std::to_string(i), result.checks->exclusions.at(i));
        }
        out << "}}";
    }
    out << ']';
    if (const auto &search = result.search) {
        out << R"(,"search":{"status":")"
            << (search->stop       ? "INCONCLUSIVE"
                : search->complete ? "INVARIANT"
                                   : "PATH")
            << '"';
        if (search->stop) out << R"(,"reason":")" << nameOf(*search->stop) << '"';
        out << R"(,"frames":)" << search->frames << R"(,"queries":)" << search->queries << '}';
    }
    if (result.checks) {
        out << R"(,"invariant":[)";
        for (std::size_t i = 0; i < result.clauses.size(); ++i)
            out << (i ? ",\"" : "\"") << result.clauses[i] << '"';
        out << R"(],"checks":{"initiation":)";
        writeCheck("initiation", result.checks->initiation);
        out << R"(,"closure":)";
        writeCheck("closure", result.checks->closure);
        out << '}';
    }
    if (result.paths) writeLegalPaths(out, plan.proof, *result.paths, dir);
    out << R"(,"status":")" << status << '"';
    if (inconsistent) out << R"(,"first_illegal":)" << base.firstIllegal;
    if (base.pathStop) out << R"(,"stop_reason":")" << nameOf(*base.pathStop) << '"';
    writeDetails(out, model, budget);
    out << "}\n";
    file.finish();
    std::cout << status << '\n';
    return inconsistent ? 2 : failed ? 1 : stopped || !result.checks ? 4 : 0;
}
} // namespace native
