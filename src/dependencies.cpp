// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "model.hpp"
#include <algorithm>
#include <ranges>
#include <stdexcept>

namespace native {
namespace {
struct Uses {
    bool unknown = false;
    std::size_t reads = 0;
    std::set<std::string> inputs, states, wires;
};

Uses walk(const Model &model, std::optional<ExprId> root) {
    const auto &definitions = model.definitions;
    const auto &expressions = model.expressions;
    Uses uses;
    enum Mark { Unseen, Active, Done };
    std::vector<Mark> marks(expressions.size());
    // The value at an earlier sample can depend on itself.
    std::vector<ExprId> earlier;
    auto visit = [&](auto &self, ExprId id) -> void {
        auto &mark = marks.at(id);
        if (mark == Done) return;
        mark = Active;
        const auto &value = expressions.at(id).value;
        if (auto name = std::get_if<std::string>(&value)) {
            ++uses.reads;
            if (auto it = definitions.find(*name); it != definitions.end()) {
                // Expressions form a tree without names, so only a name can close a cycle.
                if (marks.at(it->second) == Active) throw CombinationalCycle(*name);
                uses.wires.insert(*name);
                self(self, it->second);
            } else if (model.inputs.contains(*name))
                uses.inputs.insert(*name);
            else
                uses.states.insert(*name);
        } else if (std::holds_alternative<Unknown>(value)) {
            ++uses.reads;
            uses.unknown = true;
        }
        if (auto since = std::get_if<Since>(&value); since && since->back)
            earlier.push_back(since->operand);
        else
            eachOperand(expressions.at(id), [&](ExprId operand) { self(self, operand); });
        mark = Done;
    };
    if (root)
        visit(visit, *root);
    else
        for (const auto &[name, id] : definitions)
            visit(visit, id);
    while (!earlier.empty()) {
        const auto id = earlier.back();
        earlier.pop_back();
        visit(visit, id);
    }
    return uses;
}
} // namespace

void Model::checkDependencies() const {
    if (!definitions.empty()) walk(*this, std::nullopt);
}

int Model::history(ExprId root) const {
    walk(*this, root); // A cycle would never end below.
    std::map<ExprId, int> known;
    auto visit = [&](auto &self, ExprId id) -> int {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto &value = expressions.at(id).value;
        int result = 0;
        if (auto name = std::get_if<std::string>(&value))
            if (auto it = definitions.find(*name); it != definitions.end())
                result = self(self, it->second);
        eachOperand(expressions.at(id),
                    [&](ExprId operand) { result = std::max(result, self(self, operand)); });
        if (auto u = std::get_if<Unary>(&value)) result += u->op == Unary::Past;
        known.emplace(id, result);
        return result;
    };
    return visit(visit, root);
}

bool Model::readsState(ExprId id) const {
    const auto uses = walk(*this, id);
    return uses.unknown || !uses.states.empty();
}
bool Model::readsUnknown(ExprId id) const { return walk(*this, id).unknown; }
std::set<std::string> Model::statesOf(ExprId id) const { return walk(*this, id).states; }

bool Model::isConstant(ExprId id) const { return walk(*this, id).reads == 0; }

std::optional<std::uint64_t> Model::valueAtStart(ExprId root) const {
    using Value = std::optional<std::uint64_t>;
    std::map<ExprId, Value> known;
    auto visit = [&](auto &self, ExprId id) -> Value {
        if (auto it = known.find(id); it != known.end()) return it->second;
        const auto &[type, value] = expressions.at(id);
        auto compute = [&]() -> Value {
            if (type.width > 64) return std::nullopt;
            const auto mask = ~std::uint64_t{0} >> (64 - type.width);
            if (auto bit = std::get_if<bool>(&value)) return *bit;
            if (auto word = std::get_if<Literal>(&value)) return std::stoull(word->decimal);
            if (auto name = std::get_if<std::string>(&value)) {
                if (auto it = definitions.find(*name); it != definitions.end())
                    return self(self, it->second);
                auto it = initial.find(*name);
                if (it == initial.end()) return std::nullopt;
                auto start = self(self, it->second);
                // An active reset replaces the initial value before sample 0.
                for (const auto &reset : resets)
                    for (const auto &update : reset.updates)
                        if (update.state == *name &&
                            (update.index || expressions.at(update.rhs).type.width != type.width ||
                             self(self, update.rhs) != start))
                            return std::nullopt;
                return start;
            }
            if (auto u = std::get_if<Unary>(&value)) {
                if (u->op == Unary::Past) return std::nullopt;
                auto arg = self(self, u->operand);
                if (!arg) return std::nullopt;
                auto width = expressions.at(u->operand).type.width;
                switch (u->op) {
                    case Unary::Not:
                        return *arg == 0;
                    case Unary::SignExtend:
                        if (width < 64 && (*arg >> (width - 1))) *arg |= ~std::uint64_t{0} << width;
                        return *arg & mask;
                    case Unary::Convert:
                        return *arg & mask;
                    case Unary::ReduceOr:
                        return *arg != 0;
                    default:
                        return std::nullopt;
                }
            }
            if (auto b = std::get_if<Binary>(&value)) {
                auto left = self(self, b->left), right = self(self, b->right);
                bool conjunction = b->op == Binary::And;
                if (conjunction || b->op == Binary::Or) {
                    // One operand can decide the result while the other is unknown.
                    for (auto side : {left, right})
                        if (side && (*side != 0) != conjunction) return !conjunction;
                    return left && right ? Value(conjunction) : std::nullopt;
                }
                if (!left || !right) return std::nullopt;
                if (b->op == Binary::Equal) return *left == *right;
                if (b->op == Binary::NotEqual) return *left != *right;
                return std::nullopt;
            }
            if (auto m = std::get_if<Mux>(&value)) {
                auto condition = self(self, m->condition);
                return condition ? self(self, *condition ? m->yes : m->no) : std::nullopt;
            }
            return std::nullopt;
        };
        auto result = compute();
        known.emplace(id, result);
        return result;
    };
    return visit(visit, root);
}

std::optional<std::vector<bool>> Model::constantBits(ExprId id) const {
    using Bits = std::optional<std::vector<bool>>;
    const auto &[type, value] = expressions.at(id);
    if (auto bit = std::get_if<bool>(&value)) return std::vector{*bit};
    if (auto word = std::get_if<Literal>(&value)) {
        std::vector<bool> bits;
        for (auto digits = word->decimal; bits.size() < type.width;) {
            // Halve the decimal number. The remainder is the next bit.
            int rest = 0;
            for (auto &digit : digits) {
                const int part = rest * 10 + (digit - '0');
                digit = static_cast<char>('0' + part / 2);
                rest = part % 2;
            }
            bits.push_back(rest != 0);
        }
        return bits;
    }
    if (auto u = std::get_if<Unary>(&value)) {
        const bool sign = u->op == Unary::SignExtend, invert = u->op == Unary::Invert;
        if (!sign && !invert && u->op != Unary::Convert) return std::nullopt;
        auto bits = constantBits(u->operand);
        if (!bits) return std::nullopt;
        bits->resize(type.width, sign && bits->back());
        if (invert) bits->flip();
        return bits;
    }
    if (auto s = std::get_if<Select>(&value); s && !s->index) {
        auto bits = constantBits(s->operand);
        if (!bits) return std::nullopt;
        const auto first = bits->begin() + s->offset;
        return Bits(std::in_place, first, first + type.width);
    }
    if (auto c = std::get_if<Concat>(&value)) {
        std::vector<bool> word, bits;
        for (auto part : c->parts) {
            auto low = constantBits(part);
            if (!low) return std::nullopt;
            word.insert(word.begin(), low->begin(), low->end());
        }
        for (unsigned i = 0; i < c->repeat; ++i)
            bits.insert(bits.end(), word.begin(), word.end());
        return bits;
    }
    return std::nullopt;
}

// Every expression with levels is 0 or 1, also if a conversion made it wider.
static std::optional<bool> digitOf(const Model &model, ExprId id) {
    const auto &value = model.expressions.at(id).value;
    if (auto bit = std::get_if<bool>(&value)) return *bit;
    // Sign extension preserves 0 and 1 unless the source is a single bit.
    if (auto u = std::get_if<Unary>(&value);
        u && (u->op == Unary::Convert || (u->op == Unary::SignExtend &&
                                          model.expressions.at(u->operand).type.width > 1)))
        return digitOf(model, u->operand);
    if (auto word = std::get_if<Literal>(&value))
        if (word->decimal == "0" || word->decimal == "1") return word->decimal == "1";
    return std::nullopt;
}

std::optional<std::vector<BitLevel>> Model::levels(ExprId root, bool wanted) const {
    using Levels = std::optional<std::vector<BitLevel>>;
    std::map<std::pair<ExprId, bool>, Levels> known;
    auto visit = [&](auto &self, ExprId id, bool value) -> Levels {
        if (auto it = known.find({id, value}); it != known.end()) return it->second;
        const auto &expr = expressions.at(id);
        auto compute = [&]() -> Levels {
            if (auto constant = digitOf(*this, id))
                return *constant == value ? Levels{} : std::vector<BitLevel>{};
            if (auto name = std::get_if<std::string>(&expr.value)) {
                if (auto it = definitions.find(*name); it != definitions.end())
                    return self(self, it->second, value);
                if (signal(*name).width == 1) return std::vector{BitLevel{*name, 0, value}};
            }
            if (auto s = std::get_if<Select>(&expr.value); s && !s->index && expr.type.width == 1) {
                // One bit of a register, possibly read through ports.
                auto word = s->operand;
                while (true) {
                    const auto &part = expressions.at(word);
                    if (auto name = std::get_if<std::string>(&part.value)) {
                        if (inputs.contains(*name)) return std::nullopt;
                        auto it = definitions.find(*name);
                        if (it == definitions.end())
                            return std::vector{BitLevel{*name, s->offset, value}};
                        word = it->second;
                        continue;
                    }
                    auto u = std::get_if<Unary>(&part.value);
                    if (!u || u->op != Unary::Convert ||
                        expressions.at(u->operand).type.width != part.type.width)
                        return std::nullopt;
                    word = u->operand;
                }
            }
            if (auto u = std::get_if<Unary>(&expr.value)) {
                if (u->op == Unary::Convert) return self(self, u->operand, value);
                if (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1))
                    return self(self, u->operand, !value);
            }
            auto b = std::get_if<Binary>(&expr.value);
            if (!b) return std::nullopt;
            if (b->op == Binary::Equal || b->op == Binary::NotEqual) {
                auto constant = digitOf(*this, b->right);
                auto operand = constant ? b->left : b->right;
                if (!constant) constant = digitOf(*this, b->left);
                if (!constant) return std::nullopt;
                return self(self, operand, (*constant == (b->op == Binary::Equal)) == value);
            }
            const bool either = b->op == Binary::Or || b->op == Binary::BitOr;
            if (!either && b->op != Binary::And && b->op != Binary::BitAnd) return std::nullopt;
            auto left = self(self, b->left, value), right = self(self, b->right, value);
            if (either == value) {
                if (!left || !right) return std::nullopt;
                left->insert(left->end(), right->begin(), right->end());
                std::ranges::sort(*left);
                left->erase(std::ranges::unique(*left).begin(), left->end());
                return left;
            }
            // Both operands need the value. One of them must always or never have it.
            auto never = [](const Levels &list) { return list && list->empty(); };
            if (never(left) || never(right)) return std::vector<BitLevel>{};
            if (never(self(self, b->left, !value))) return right;
            if (never(self(self, b->right, !value))) return left;
            return std::nullopt;
        };
        auto result = compute();
        known.emplace(std::pair{id, value}, result);
        return result;
    };
    return visit(visit, root, wanted);
}

std::optional<Products> Model::products(ExprId id, bool value) const {
    using Result = std::optional<Products>;
    constexpr std::size_t limit = 256;
    auto both = [](const Result &left, const Result &right) -> Result {
        if (!left || !right || left->size() * right->size() > limit) return std::nullopt;
        Products result;
        for (const auto &a : *left)
            for (auto b : *right) {
                b.insert(a.begin(), a.end());
                result.insert(std::move(b));
            }
        return result;
    };
    auto either = [](Result left, Result right) -> Result {
        if (!left || !right || left->size() + right->size() > limit) return std::nullopt;
        left->merge(*right);
        return left;
    };
    auto visit = [&](auto &self, ExprId id, bool value) -> Result {
        const auto &expr = expressions.at(id);
        if (auto constant = digitOf(*this, id))
            return *constant == value ? Products{{}} : Products{};
        if (auto list = levels(id, value)) {
            Products result;
            for (const auto &level : *list)
                result.insert({level});
            return result;
        }
        if (auto name = std::get_if<std::string>(&expr.value)) {
            auto it = definitions.find(*name);
            return it == definitions.end() ? Result{} : self(self, it->second, value);
        }
        if (auto u = std::get_if<Unary>(&expr.value)) {
            if (u->op == Unary::Convert) return self(self, u->operand, value);
            if (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1))
                return self(self, u->operand, !value);
        }
        if (auto mux = std::get_if<Mux>(&expr.value))
            return either(both(self(self, mux->condition, true), self(self, mux->yes, value)),
                          both(self(self, mux->condition, false), self(self, mux->no, value)));
        auto b = std::get_if<Binary>(&expr.value);
        if (!b) return std::nullopt;
        if (b->op == Binary::Equal || b->op == Binary::NotEqual) {
            for (const auto &[side, other] : {std::pair{b->left, b->right}, {b->right, b->left}})
                if (auto constant = digitOf(*this, side))
                    return self(self, other, (*constant == (b->op == Binary::Equal)) == value);
            return std::nullopt;
        }
        const bool isOr = b->op == Binary::Or || b->op == Binary::BitOr;
        if (!isOr && b->op != Binary::And && b->op != Binary::BitAnd) return std::nullopt;
        auto left = self(self, b->left, value), right = self(self, b->right, value);
        return isOr == value ? either(std::move(left), std::move(right)) : both(left, right);
    };
    return visit(visit, id, value);
}

int Model::pulseMoments() const {
    // Between two samples a reset gives its registers their final values once. So does any
    // number of changes of the inputs that brings no reset to act for the first time. This
    // leaves at most one useful moment for each function and each other level that matters.
    std::set<Products> functions;
    std::set<std::string> read, feeding;
    for (const auto &reset : resets) {
        if (reset.products.empty()) continue;
        functions.insert(reset.products);
        for (const auto &source : reset.sources)
            (inputs.contains(source.signal) ? read : feeding).insert(source.signal);
    }
    if (functions.empty()) return 1;
    std::set<BitLevel> alone;
    // The resets are in order, so go back from the functions to what changes their registers.
    for (const auto &reset : resets | std::views::reverse) {
        const bool feeds = std::ranges::any_of(
            reset.updates, [&](const Update &update) { return feeding.contains(update.state); });
        for (const auto &source : reset.sources)
            if (!inputs.contains(source.signal)) {
                if (feeds) feeding.insert(source.signal);
            } else if (reset.products.empty() && (feeds || read.contains(source.signal))) {
                alone.insert(source);
            }
    }
    // A pulse can also cancel what the search assumes.
    for (const auto &p : properties)
        for (auto attempt : p.attempts())
            if (attempt->disable && p.kind != Property::Cover)
                for (const auto &input : inputsOf(*attempt->disable))
                    if (read.contains(input))
                        for (const bool level : {false, true})
                            alone.insert({input, 0, level});
    return static_cast<int>(functions.size() + alone.size());
}

std::string Model::bitName(const std::string &signal, unsigned offset) const {
    const auto &type = this->signal(signal);
    if (type.width == 1 && !shapes.contains(signal)) return signal;
    const auto shape = shapes.find(signal);
    auto dimensions = shape != shapes.end() ? shape->second
                                            : std::vector{Dimension{type.left, type.right, 1}};
    std::string text = signal;
    for (const auto &[left, right, width] : dimensions) {
        const auto place = static_cast<int>(offset / width);
        offset %= width;
        text += "[" + std::to_string(left < right ? right - place : right + place) + "]";
    }
    return text;
}

std::set<std::string> Model::wiresOf(ExprId id) const { return walk(*this, id).wires; }

std::set<std::string> Model::inputsOf(ExprId id) const { return walk(*this, id).inputs; }

std::set<std::string> Model::pulsingInputs() const {
    std::set<std::string> result;
    for (const auto &reset : resets)
        for (const auto &source : reset.sources)
            if (inputs.contains(source.signal)) result.insert(source.signal);
    for (const auto &p : properties)
        if (p.kind == Property::Assume && p.disable && p.isDelayed())
            result.merge(inputsOf(*p.disable));
    return result;
}

bool Model::writtenOnce(const std::string &state, std::optional<BitLevel> level) const {
    struct Write {
        ExprId guard;
        // The value that this assignment gives to the bit, if it is constant.
        std::optional<bool> value;
        std::set<std::pair<ExprId, bool>> conditions;
    };
    std::vector<Write> writes;
    for (const auto &update : updates) {
        const auto width = expressions.at(update.rhs).type.width;
        if (update.state != state || (isConstant(update.guard) && valueAtStart(update.guard) == 0))
            continue;
        if (level && !update.index &&
            (level->bit < update.offset || level->bit >= update.offset + width))
            continue;
        auto &write = writes.emplace_back(update.guard);
        if (level)
            if (auto bits = constantBits(update.rhs)) {
                const auto bit = update.index ? 0 : level->bit - update.offset;
                // Any bit of the value may go to the one at the level.
                if (!update.index || std::ranges::count(*bits, bits->front()) ==
                                         static_cast<std::ptrdiff_t>(bits->size()))
                    write.value = bits->at(bit);
            }
        // The branches of one statement share the condition and its negation.
        auto collect = [&](auto &self, ExprId id) -> void {
            const auto &value = expressions.at(id).value;
            auto negated = std::get_if<Unary>(&value);
            if (negated && negated->op == Unary::Not)
                write.conditions.emplace(negated->operand, false);
            if (!write.conditions.emplace(id, true).second) return;
            if (auto b = std::get_if<Binary>(&value); b && b->op == Binary::And) {
                self(self, b->left);
                self(self, b->right);
            }
        };
        collect(collect, update.guard);
    }
    for (std::size_t j = 0; j < writes.size(); ++j)
        for (std::size_t i = 0; i < j; ++i) {
            const auto &before = writes[i], &after = writes[j];
            if (std::ranges::any_of(before.conditions, [&](const auto &condition) {
                    return after.conditions.contains({condition.first, !condition.second});
                }))
                continue;
            if (!level || (before.value.value_or(level->level) == level->level &&
                           after.value.value_or(!level->level) != level->level))
                return false;
        }
    return true;
}

bool Model::hasSingleSignalTerms(ExprId root) const {
    std::set<std::pair<ExprId, bool>> seen;
    auto visit = [&](auto &self, ExprId id, bool negated) -> bool {
        if (!seen.emplace(id, negated).second) return true;
        const auto &expr = expressions.at(id);
        if (auto name = std::get_if<std::string>(&expr.value))
            if (auto it = definitions.find(*name); it != definitions.end())
                return self(self, it->second, negated);
        if (auto u = std::get_if<Unary>(&expr.value))
            if (u->op == Unary::Not || (u->op == Unary::Invert && expr.type.width == 1))
                return self(self, u->operand, !negated);
        if (auto b = std::get_if<Binary>(&expr.value)) {
            // By De Morgan, a negated conjunction is a disjunction of negated terms.
            bool bitwise =
                expr.type.width == 1 && b->op == (negated ? Binary::BitAnd : Binary::BitOr);
            if (bitwise || b->op == (negated ? Binary::And : Binary::Or))
                return self(self, b->left, negated) && self(self, b->right, negated);
        }
        // Wires update one after another. With n = !rst, rst && n is briefly
        // true when rst rises, so each name may be read only once.
        const auto uses = walk(*this, id);
        const auto signals = uses.inputs.size() + uses.states.size();
        if (signals > 1 || (!uses.wires.empty() && uses.reads > uses.wires.size() + signals))
            return false;
        if (uses.states.empty()) return true;
        auto level = levels(id, !negated);
        return writtenOnce(*uses.states.begin(), level && level->size() == 1
                                                     ? std::optional(level->front())
                                                     : std::nullopt);
    };
    return visit(visit, root, false);
}
} // namespace native
