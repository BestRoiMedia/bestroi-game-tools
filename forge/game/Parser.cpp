#include "Internal.hpp"
#include "forge/LanguageError.hpp"

#include <charconv>
#include <cmath>
#include <locale>
#include <numbers>
#include <nlohmann/json.hpp>
#include <sstream>
#include <stdexcept>
#include <string_view>

namespace forge::game {
namespace {
struct Token {
    std::string text;
    size_t line, column;
    bool quoted{};
    bool eof{};
};

[[noreturn]] void error(const std::string& filename, const Token& at, const std::string& message) {
    throw LanguageError(at.line, at.column, filename + ":" + std::to_string(at.line) + ":" +
                        std::to_string(at.column) + ": " + message);
}

// This statement language has no operator precedence. Keep identifiers, numbers with units,
// and keywords as words; only delimiters, arrows and quoted strings need lexical treatment.
std::vector<Token> lex(const std::string& source, const std::string& filename) {
    std::vector<Token> tokens;
    size_t i = 0, line = 1, column = 1;
    auto delimiter = [](char c) { return std::string_view("{}[],;\"").find(c) != std::string_view::npos; };
    auto space = [](char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; };
    auto comment = [&](size_t p) { return source[p] == '#' || source.compare(p, 2, "//") == 0; };
    while (i < source.size()) {
        if (space(source[i])) {
            if (source[i++] == '\n') { ++line; column = 1; } else { ++column; }
            continue;
        }
        if (comment(i)) {
            while (i < source.size() && source[i] != '\n') { ++i; ++column; }
            continue;
        }
        Token t{"", line, column};
        size_t start = i;
        if (source[i] == '"') {
            ++i;
            bool closed = false;
            while (i < source.size()) {
                const char c = source[i++];
                if (c == '\n' || c == '\r') break;
                if (c == '"') { closed = true; break; }
                if (c == '\\' && i < source.size()) ++i;
            }
            if (!closed) error(filename, t, "unterminated string");
            try {
                t.text = nlohmann::json::parse(source.substr(start, i - start)).get<std::string>();
            } catch (const nlohmann::json::exception&) {
                error(filename, t, "invalid string literal");
            }
            t.quoted = true;
        } else {
            if (source.compare(i, 2, "->") == 0) i += 2;
            else if (delimiter(source[i])) ++i;
            else {
                while (i < source.size() && !space(source[i]) && !delimiter(source[i]) &&
                       !comment(i) && source.compare(i, 2, "->") != 0) ++i;
            }
            t.text = source.substr(start, i - start);
        }
        column += i - start;
        tokens.push_back(std::move(t));
    }
    tokens.push_back({"", line, column, false, true});
    return tokens;
}

class Parser {
  public:
    Parser(const std::string& text, const std::string& filename)
        : file(filename), tokens(lex(text, filename)) {}

    Program parse() {
        expect("game");
        program.name = identifier().text;
        expect("{");
        while (!accept("}")) {
            if (accept(";")) continue;
            const auto keyword = word();
            if (keyword.text == "scene") {
                unique(program.scene.name.empty(), keyword);
                program.scene.name = identifier().text;
                program.scene.path = path();
            } else if (keyword.text == "actor") {
                unique(program.actor.name.empty(), keyword);
                program.actor.name = identifier().text;
                program.actor.path = path();
                expect("at");
                program.actor.spawn = position();
            } else if (keyword.text == "attachment") {
                attachment();
            } else if (keyword.text == "event") {
                event();
            } else if (keyword.text == "bind") {
                const auto name = event();
                const auto key = quoted();
                if (!detail::isKey(key.text)) fail(key, "expected a lowercase key name");
                unique(program.bindings.emplace(key.text, name).second, key);
            } else if (keyword.text == "zone") {
                Zone zone;
                zone.name = event();
                expect("at");
                zone.center = position();
                expect("radius");
                const auto at = peek();
                zone.radius = length();
                if (zone.radius <= 0) fail(at, "radius must be positive");
                program.zones.push_back(std::move(zone));
            } else if (keyword.text == "counter") {
                const auto name = identifier();
                unique(program.counters.emplace(name.text, integer()).second, name);
            } else if (keyword.text == "initial") {
                unique(program.initial.empty(), keyword);
                const auto target = identifier();
                program.initial = target.text;
                stateRefs.push_back(target);
            } else if (keyword.text == "state") {
                state();
            } else {
                fail(keyword, "unknown game statement '" + keyword.text + "'");
            }
        }
        if (!peek().eof) fail(peek(), "unexpected text after game");
        for (const auto& t : stateRefs)
            if (!program.states.contains(t.text)) fail(t, "unknown state '" + t.text + "'");
        for (const auto& t : eventRefs)
            if (!program.events.contains(t.text)) fail(t, "unknown event '" + t.text + "'");
        for (const auto& t : counterRefs)
            if (!program.counters.contains(t.text)) fail(t, "unknown counter '" + t.text + "'");
        try {
            detail::validate(program);
        } catch (const std::invalid_argument& e) {
            fail(peek(), e.what());
        }
        return std::move(program);
    }

  private:
    std::string file;
    std::vector<Token> tokens;
    size_t index{};
    Program program;
    std::vector<Token> stateRefs, eventRefs, counterRefs;

    const Token& peek() const { return tokens.at(index); }
    [[noreturn]] void fail(const Token& t, const std::string& msg) const { error(file, t, msg); }
    bool accept(std::string_view literal) {
        if (peek().eof || peek().quoted || peek().text != literal) return false;
        ++index;
        return true;
    }
    void expect(std::string_view literal) {
        if (!accept(literal)) fail(peek(), "expected '" + std::string(literal) + "'");
    }
    Token word() {
        if (peek().eof || peek().quoted) fail(peek(), "expected a word");
        return tokens.at(index++);
    }
    Token identifier() {
        const auto t = word();
        if (!detail::isName(t.text)) fail(t, "expected an identifier");
        return t;
    }
    Token quoted() {
        if (!peek().quoted) fail(peek(), "expected a quoted string");
        return tokens.at(index++);
    }
    std::filesystem::path path() {
        const auto t = quoted();
        if (!detail::isAssetPath(t.text)) fail(t, "expected a package-relative asset path");
        return t.text;
    }
    void unique(bool inserted, const Token& t) const {
        if (!inserted) fail(t, "duplicate declaration '" + t.text + "'");
    }
    std::string event() {
        const auto name = identifier();
        unique(program.events.insert(name.text).second, name);
        return name.text;
    }
    enum class Unit { Length, Angle, Scalar };
    double number(Unit unit) {
        const auto t = word();
        std::string_view v = t.text;
        double scale = 1;
        if (unit == Unit::Length) {
            if (v.ends_with("cm")) { v.remove_suffix(2); scale = 0.01; }
            else if (v.ends_with("mm")) { v.remove_suffix(2); scale = 0.001; }
            else if (v.ends_with("m")) v.remove_suffix(1);
            else fail(t, "expected a length in m, cm or mm");
        } else if (unit == Unit::Angle) {
            if (v.ends_with("deg")) v.remove_suffix(3);
            else if (v.ends_with("rad")) { v.remove_suffix(3); scale = 180 / std::numbers::pi; }
            else fail(t, "expected an angle in deg or rad");
        }
        std::istringstream input{std::string(v)};
        input.imbue(std::locale::classic());
        double value;
        if (!(input >> value) || input.peek() != std::char_traits<char>::eof() || !std::isfinite(value * scale))
            fail(t, "invalid numeric value");
        return value * scale;
    }
    double length() { return number(Unit::Length); }
    Position position(Unit unit = Unit::Length) {
        expect("[");
        Position xyz;
        for (size_t i = 0; i < xyz.size(); ++i) {
            if (i) expect(",");
            xyz[i] = number(unit);
        }
        expect("]");
        return xyz;
    }
    void attachment() {
        const auto name = identifier();
        auto [it, inserted] = program.actor.attachments.try_emplace(name.text);
        unique(inserted, name);
        auto& mount = it->second;
        expect("on");
        mount.socket = identifier().text;
        expect("{");
        std::set<std::string> fields;
        std::optional<Position> holdPosition, holdRotation;
        std::optional<std::string> baseClip;
        std::map<std::string, HoldPose> poses;
        std::vector<Token> poseClips;
        std::optional<double> defaultSettle;
        while (!accept("}")) {
            if (accept(";")) continue;
            const auto field = word();
            if (field.text == "holdPose") {
                const auto clip = identifier();
                expect("at");
                const auto target = position();
                expect("rotate");
                HoldPose pose{target, position(Unit::Angle), {}};
                if (accept("settle")) {
                    const auto at = peek();
                    pose.settleMeters = length();
                    if (*pose.settleMeters < 0) fail(at, "invalid settle distance");
                }
                unique(poses.emplace(clip.text, pose).second, clip);
                poseClips.push_back(clip);
                continue;
            }
            if (field.text == "curl") {
                const auto finger = identifier();
                if (!detail::isFinger(finger.text)) fail(finger, "unknown finger '" + finger.text + "'");
                const auto at = peek();
                const auto value = number(Unit::Scalar);
                if (value < 0 || value > 1) fail(at, "curl must be between 0 and 1");
                unique(mount.curls.emplace(finger.text, value).second, finger);
                continue;
            }
            unique(fields.insert(field.text).second, field);
            if (field.text == "mesh") mount.mesh = path();
            else if (field.text == "support") {
                SupportContact contact;
                const auto socket = identifier();
                if (socket.text == mount.socket)
                    fail(socket, "support socket must differ from attachment socket");
                contact.socket = socket.text;
                expect("at");
                contact.point = position();
                expect("during");
                expect("[");
                do {
                    const auto clip = identifier();
                    unique(contact.clips.insert(clip.text).second, clip);
                } while (accept(","));
                expect("]");
                mount.support = std::move(contact);
            } else if (field.text == "offset") mount.offset = position();
            else if (field.text == "pivot") mount.pivot = position();
            else if (field.text == "rotate") mount.rotationDegrees = position(Unit::Angle);
            else if (field.text == "holdAt") holdPosition = position();
            else if (field.text == "holdRotate") holdRotation = position(Unit::Angle);
            else if (field.text == "holdBase") baseClip = identifier().text;
            else if (field.text == "holdSettle") {
                const auto at = peek();
                defaultSettle = length();
                if (*defaultSettle < 0) fail(at, "invalid holdSettle distance");
            }
            else fail(field, "unknown attachment control '" + field.text + "'");
        }
        if (holdPosition.has_value() != holdRotation.has_value())
            fail(name, "holdAt and holdRotate must be supplied together");
        if (baseClip && !holdPosition)
            fail(name, "holdBase requires holdAt and holdRotate");
        if (defaultSettle && !holdPosition)
            fail(name, "holdSettle requires holdAt and holdRotate");
        if (!poses.empty() && !holdPosition)
            fail(name, "holdPose requires a default holdAt and holdRotate");
        if (holdPosition) {
            if (!mount.support) fail(name, "actor-space hold requires support clips");
            for (const auto& clip : poseClips)
                if (!mount.support->clips.contains(clip.text))
                    fail(clip, "holdPose uses a clip outside the support list: " + clip.text);
            mount.support->holdPosition = holdPosition;
            mount.support->holdRotationDegrees = holdRotation;
            mount.support->baseClip = baseClip;
            mount.support->poses = std::move(poses);
            mount.support->settleMeters = defaultSettle.value_or(0);
        }
    }
    std::int64_t integer() {
        const auto t = word();
        std::int64_t value;
        const auto end = t.text.data() + t.text.size();
        const auto result = std::from_chars(t.text.data(), end, value);
        if (result.ptr != end || result.ec != std::errc{}) fail(t, "expected a signed 64-bit integer");
        return value;
    }
    void state() {
        const auto name = identifier();
        auto [it, inserted] = program.states.try_emplace(name.text);
        unique(inserted, name);
        State& s = it->second;
        expect("{");
        bool hasStatus = false;
        while (!accept("}")) {
            if (accept(";")) continue;
            const auto keyword = word();
            if (keyword.text == "status") {
                unique(!hasStatus, keyword);
                s.status = quoted().text;
                hasStatus = true;
            } else if (keyword.text == "on") {
                const auto e = identifier();
                eventRefs.push_back(e);
                expect("->");
                const auto dest = identifier();
                stateRefs.push_back(dest);
                Transition transition{dest.text, std::nullopt};
                if (accept("add")) {
                    const auto counter = identifier();
                    counterRefs.push_back(counter);
                    transition.add = Addition{counter.text, integer()};
                }
                unique(s.on.emplace(e.text, std::move(transition)).second, e);
            } else {
                fail(keyword, "unknown state statement '" + keyword.text + "'");
            }
        }
    }
};
} // namespace

Program compile(const std::string& source, const std::string& filename) {
    return Parser(source, filename).parse();
}

Program compileFile(const std::filesystem::path& path) {
    return compile(detail::readFile(path), path.string());
}
} // namespace forge::game
