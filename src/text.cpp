// SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#include "helper.hpp"

namespace native {
namespace {
// Thrown for a value that has no text.
struct Nameless {};

// A text, and whether SystemVerilog takes its value as signed.
struct Text {
    std::string text;
    bool isSigned = false;
};

class Writer {
    const Model &model;
    // Expressions share their parts, but a text repeats them.
    mutable int left = 1000;

    // A cast to a size keeps the context from widening the operands, but it also keeps the sign.
    static Text sized(unsigned width, const std::string &text, bool isSigned) {
        return {std::to_string(width) + "'(" + text + ")", isSigned};
    }
    static std::string withSign(const Text &text, bool wanted) {
        if (text.isSigned == wanted) return text.text;
        return (wanted ? "signed'(" : "unsigned'(") + text.text + ")";
    }
    // An operand of a unary operator must not start with another one.
    static Text negation(const std::string &text) { return {"(!" + text + ")"}; }

    Text unary(const Unary &u, unsigned width) const {
        const auto &from = model.expressions.at(u.operand).type;
        const auto text = write(u.operand);
        switch (u.op) {
            case Unary::Not:
                return negation(text);
            case Unary::ReduceAnd:
                return {"(&" + text + ")"};
            case Unary::ReduceOr:
                return {"(|" + text + ")"};
            case Unary::ReduceXor:
                return {"(^" + text + ")"};
            case Unary::Negate:
                return sized(width, "-" + text, from.isSigned);
            case Unary::Invert:
                return sized(width, "~" + text, from.isSigned);
            case Unary::Convert:
            case Unary::SignExtend: {
                if (width == from.width) return {text, from.isSigned};
                // Only a wider result depends on the sign of the operand.
                const bool sign = width > from.width ? u.op == Unary::SignExtend : from.isSigned;
                return sized(width, withSign({text, from.isSigned}, sign), sign);
            }
            case Unary::Past:
                break;
        }
        throw Nameless{};
    }

    Text binary(const Binary &b, unsigned width) const {
        static const std::map<Binary::Op, const char *> names{
            {Binary::And, "&&"},          {Binary::Or, "||"},
            {Binary::Equal, "=="},        {Binary::NotEqual, "!="},
            {Binary::Add, "+"},           {Binary::Subtract, "-"},
            {Binary::BitAnd, "&"},        {Binary::BitOr, "|"},
            {Binary::BitXor, "^"},        {Binary::Less, "<"},
            {Binary::LessEqual, "<="},    {Binary::Greater, ">"},
            {Binary::GreaterEqual, ">="}, {Binary::Multiply, "*"},
            {Binary::Divide, "/"},        {Binary::Remainder, "%"},
            {Binary::ShiftLeft, "<<"},    {Binary::ShiftRight, ">>"},
            {Binary::ShiftRightSigned, ">>>"}};
        const bool left = model.expressions.at(b.left).type.isSigned;
        const bool right = model.expressions.at(b.right).type.isSigned;
        const auto text = write(b.left) + " " + names.at(b.op) + " " + write(b.right);
        switch (b.op) {
            case Binary::And:
            case Binary::Or:
            case Binary::Equal:
            case Binary::NotEqual:
            case Binary::Less:
            case Binary::LessEqual:
            case Binary::Greater:
            case Binary::GreaterEqual:
                return {"(" + text + ")"};
            case Binary::ShiftLeft:
            case Binary::ShiftRight:
            case Binary::ShiftRightSigned:
                return sized(width, text, left);
            default:
                return sized(width, text, left && right);
        }
    }

    // The value without an X compares the same operands. $isunknown is a comparison with itself.
    Text comparison(const Binary &b) const {
        const bool other = b.op == Binary::NotEqual;
        const auto left = write(b.left);
        if (b.left == b.right) {
            const auto text = "$isunknown(" + left + ")";
            return other ? Text{text} : negation(text);
        }
        return {"(" + left + (other ? " !== " : " === ") + write(b.right) + ")"};
    }

    Text select(const Select &s, unsigned width) const {
        const auto &from = model.expressions.at(s.operand);
        const auto text = write(s.operand);
        std::string part;
        if (!s.index) {
            const auto name = std::get_if<std::string>(&from.value);
            if (width == 1 && name && !name->contains('!') &&
                (model.states.contains(*name) || model.inputs.contains(*name) ||
                 model.splitInputs.contains(*name)))
                return {model.bitName(*name, s.offset)};
            part = s.offset ? text + " >> " + std::to_string(s.offset) : text;
        } else {
            const auto &index = *s.index;
            const auto selector = "int'(" + write(index.selector) + ")";
            const auto right = std::to_string(index.right);
            part = text + " >> (" +
                   (index.ascending ? right + " - " + selector : selector + " - (" + right + ")") +
                   ")";
        }
        return sized(width, part, from.type.isSigned);
    }

    Text content(ExprId id) const {
        const auto &[type, value] = model.expressions.at(id);
        if (auto v = std::get_if<bool>(&value)) return {*v ? "1'b1" : "1'b0"};
        if (auto n = std::get_if<Literal>(&value))
            return {std::to_string(type.width) + "'d" + n->decimal};
        if (auto name = std::get_if<std::string>(&value)) {
            if (model.flagsOfX.contains(*name)) return {model.bitName(*name, 0)};
            if (!name->contains('!')) return {*name, type.isSigned};
            const auto definition = model.definitions.at(*name);
            return {write(definition), model.expressions.at(definition).type.isSigned};
        }
        if (auto u = std::get_if<Unary>(&value)) return unary(*u, type.width);
        if (auto b = std::get_if<Binary>(&value)) return binary(*b, type.width);
        if (auto s = std::get_if<Select>(&value)) return select(*s, type.width);
        if (auto m = std::get_if<Mux>(&value)) {
            if (auto open = std::get_if<Unknown>(&model.expressions.at(m->yes).value);
                open && !model.outsideReads.at(open->read).comparison.empty())
                return comparison(std::get<Binary>(model.expressions.at(m->no).value));
            return sized(type.width,
                         write(m->condition) + " ? " + write(m->yes) + " : " + write(m->no),
                         model.expressions.at(m->yes).type.isSigned &&
                             model.expressions.at(m->no).type.isSigned);
        }
        if (auto c = std::get_if<Concat>(&value)) {
            std::string parts;
            for (auto part : c->parts)
                parts += (parts.empty() ? "" : ", ") + write(part);
            parts = "{" + parts + "}";
            return {c->repeat == 1 ? parts : "{" + std::to_string(c->repeat) + parts + "}"};
        }
        // The condition of a disable iff that reads registers looks at their new values.
        if (auto calm = std::get_if<Calm>(&value); calm && !calm->readsState)
            return negation(write(calm->condition));
        throw Nameless{};
    }

  public:
    explicit Writer(const Model &model) : model(model) {}

    std::string write(ExprId id) const {
        if (--left < 0) throw Nameless{};
        return withSign(content(id), model.expressions.at(id).type.isSigned);
    }
};
} // namespace

std::optional<std::string> textOf(const Model &model, ExprId id) {
    try {
        return Writer(model).write(id);
    } catch (const Nameless &) {
        return std::nullopt;
    }
}
} // namespace native
