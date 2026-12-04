#include "Land.hpp"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <locale>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace forge::land {
namespace {

struct Location {
    std::string file;
    size_t line;
    size_t column;

    [[noreturn]] void fail(const std::string& message) const {
        throw std::runtime_error(file + ":" + std::to_string(line) + ":" + std::to_string(column) +
                                 ": " + message);
    }
};

struct Token {
    std::string text;
    Location where;
    bool quoted{};
};

bool startsComment(std::string_view line, size_t p) {
    return line[p] == '#' || line.substr(p, 2) == "//";
}
bool white(char c) { return c == ' ' || c == '\t' || c == '\r'; }

std::vector<Token> tokenize(std::string_view line, const std::string& file, size_t lineNumber) {
    std::vector<Token> tokens;
    size_t i = 0;
    while (i < line.size()) {
        if (white(line[i])) {
            ++i;
            continue;
        }
        if (startsComment(line, i))
            break;
        size_t start = i;
        Token tok{"", {file, lineNumber, i + 1}};
        if (line[i] == '"') {
            tok.quoted = true;
            ++i;
            while (i < line.size() && line[i] != '"') {
                if (line[i] == '\\') {
                    ++i;
                    if (i == line.size() || (line[i] != '\\' && line[i] != '"'))
                        tok.where.fail("invalid quoted string escape");
                }
                if (static_cast<unsigned char>(line[i]) < 32)
                    tok.where.fail("control character in quoted string");
                tok.text += line[i++];
            }
            if (i == line.size())
                tok.where.fail("unterminated quoted string");
            ++i;
            if (i < line.size() && !white(line[i]) && !startsComment(line, i) && line[i] != '}')
                tok.where.fail("expected a space after quoted string");
        } else if (line[i] == '{' || line[i] == '}') {
            tok.text = line[i++];
        } else {
            while (i < line.size() && !white(line[i]) && line[i] != '{' && line[i] != '}' &&
                   line[i] != '"' && !startsComment(line, i))
                ++i;
            tok.text = line.substr(start, i - start);
        }
        tokens.push_back(std::move(tok));
    }
    return tokens;
}

bool alpha(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
bool digit(char c) { return c >= '0' && c <= '9'; }
bool isId(const std::string& s) {
    return !s.empty() && (alpha(s.front()) || s.front() == '_') &&
           std::all_of(s.begin(), s.end(),
                       [](char c) { return alpha(c) || digit(c) || c == '_' || c == '-'; });
}

struct Row {
    std::vector<Token> args;
    Location end;
    size_t pos{};

    bool empty() const { return pos == args.size(); }
    const Token& next(const std::string& want) {
        if (empty())
            end.fail("expected " + want);
        return args[pos++];
    }
    void expect(std::string_view literal) {
        const auto& t = next("'" + std::string(literal) + "'");
        if (t.quoted || t.text != literal)
            t.where.fail("expected '" + std::string(literal) + "'");
    }
    const Token& id() {
        const auto& t = next("an identifier");
        if (!isId(t.text))
            t.where.fail("expected an identifier");
        return t;
    }
    double number(const std::string& what) {
        const auto& t = next(what);
        std::istringstream in(t.text);
        in.imbue(std::locale::classic());
        double value{};
        if (t.quoted || !(in >> value) || in.peek() != std::char_traits<char>::eof() ||
            !std::isfinite(value))
            t.where.fail("expected a finite number for " + what);
        return value;
    }
    double ranged(const std::string& what, double lower, double upper, bool lowerInclusive = true) {
        const auto& t = empty() ? end : args[pos].where;
        const double n = number(what);
        if ((lowerInclusive ? n < lower : n <= lower) || n > upper)
            t.fail(what + " is out of range");
        return n;
    }
    std::uint32_t integer(const std::string& what, std::uint32_t low, std::uint32_t high) {
        const auto& t = next(what);
        std::uint32_t v{};
        const auto last = t.text.data() + t.text.size();
        const auto res = std::from_chars(t.text.data(), last, v);
        if (t.quoted || res.ec != std::errc{} || res.ptr != last || v < low || v > high)
            t.where.fail("invalid integer for " + what);
        return v;
    }
    void finish() const {
        if (!empty())
            args[pos].where.fail("unexpected token '" + args[pos].text + "'");
    }
};

constexpr double maxWorldMeters = 1'000'000.0;
double positive(Row& row, const std::string& label) {
    return row.ranged(label, 0, maxWorldMeters, false);
}
double coordinate(Row& row, const std::string& label) {
    return row.ranged(label, -maxWorldMeters, maxWorldMeters);
}
Point horizontal(Row& row) { return {coordinate(row, "X"), coordinate(row, "Z")}; }
Vec3 position(Row& row) {
    return {coordinate(row, "X"), coordinate(row, "Y"), coordinate(row, "Z")};
}

struct Definition {
    std::string kind;
    Location location;
    size_t pointCount{};
};

class Parser {
  public:
    explicit Parser(const std::filesystem::path& source) : source_(source) {}

    Recipe read() {
        std::ifstream input(source_, std::ios::binary);
        if (!input)
            throw std::runtime_error("cannot read land recipe '" + source_.string() + "'");
        std::string line;
        size_t count = 0;
        while (std::getline(input, line)) {
            ++count;
            auto tokens = tokenize(line, source_.string(), count);
            if (tokens.empty())
                continue;
            Row row{std::move(tokens), {source_.string(), count, line.size() + 1}};
            if (closed_)
                row.args.front().where.fail("unexpected text after land recipe");
            if (recipe_.id.empty())
                header(row);
            else if (!row.args.front().quoted && row.args.front().text == "}") {
                row.expect("}");
                closed_ = true;
            } else
                declaration(row);
            row.finish();
        }
        if (input.bad())
            throw std::runtime_error("I/O error reading '" + source_.string() + "'");
        const Location end{source_.string(), count + 1, 1};
        if (recipe_.id.empty())
            end.fail("missing land header");
        if (!closed_)
            end.fail("missing closing '}'");
        if (recipe_.terrain.id.empty())
            end.fail("missing terrain declaration");
        validateReferences();
        return std::move(recipe_);
    }

  private:
    std::filesystem::path source_;
    Recipe recipe_;
    std::map<std::string, Definition> definitions_;
    std::set<uint32_t> swatchMaterials_;
    std::uint64_t treeCount_{}, tuftCount_{}, rockCount_{};
    bool closed_{};

    void header(Row& row) {
        row.expect("land");
        const auto& version = row.next("language version 1");
        if (version.quoted || version.text != "1")
            version.where.fail("unsupported land version; expected 1");
        recipe_.id = row.id().text;
        row.expect("{");
    }

    void declaration(Row& row) {
        const auto& keyword = row.next("declaration");
        const auto& kind = keyword.text;
        if (keyword.quoted)
            keyword.where.fail("expected declaration keyword");
        static const std::set<std::string> kinds{
            "terrain", "ridge", "road",   "trail",     "cedar", "grove",  "outcrop",  "grass",
            "gate",    "hall",  "camera", "reference", "pin",   "swatch", "daylight", "wind"};
        if (!kinds.contains(kind))
            keyword.where.fail("unknown land declaration '" + kind + "'");
        const auto& name = row.id();
        const auto& id = name.text;
        auto [it, inserted] = definitions_.try_emplace(id, Definition{kind, name.where});
        if (!inserted)
            name.where.fail("duplicate id '" + id + "'; first declared on line " +
                            std::to_string(it->second.location.line));

        if (kind == "wind") {
            auto& wind = recipe_.wind;
            if (!wind.id.empty())
                name.where.fail("only one wind is allowed");
            wind.id = id;
            row.expect("direction");
            const auto dir = horizontal(row);
            const double length = std::hypot(dir.x, dir.z);
            if (length == 0)
                name.where.fail("wind direction must have a nonzero horizontal component");
            wind.direction = {dir.x / length, dir.z / length};
            row.expect("strength");
            wind.strength = row.ranged("wind strength", 0, 1);
        } else if (kind == "daylight") {
            auto& light = recipe_.daylight;
            if (!light.id.empty())
                name.where.fail("only one daylight is allowed");
            light.id = id;
            row.expect("direction");
            light.direction = position(row);
            if (light.direction.y <= 0 ||
                std::hypot(light.direction.x, light.direction.y, light.direction.z) < 1.e-6)
                name.where.fail("sun direction must point above the horizon");
            row.expect("sunlight");
            light.sunlight = row.ranged("sunlight gain", 0, 16);
            row.expect("sky_fill");
            light.skyFill = row.ranged("sky fill gain", 0, 16);
            row.expect("bounce");
            light.bounce = row.ranged("bounce gain", 0, 16);
        } else if (kind == "terrain") {
            if (!recipe_.terrain.id.empty())
                name.where.fail("only one terrain is allowed");
            auto& terrain = recipe_.terrain;
            terrain.id = id;
            row.expect("size");
            terrain.width = positive(row, "terrain width");
            terrain.depth = positive(row, "terrain depth");
            row.expect("spacing");
            terrain.spacing = positive(row, "terrain spacing");
            row.expect("seed");
            terrain.seed = row.integer("seed", 0, UINT32_MAX);
            const double nx = 1 + std::ceil(terrain.width / terrain.spacing);
            const double nz = 1 + std::ceil(terrain.depth / terrain.spacing);
            if (nx * nz > 1'000'000)
                name.where.fail("terrain exceeds 1000000 grid samples");
        } else if (kind == "ridge") {
            Ridge ridge;
            ridge.id = id;
            row.expect("at");
            ridge.center = horizontal(row);
            row.expect("radii");
            ridge.radii = {positive(row, "X radius"), positive(row, "Z radius")};
            row.expect("height");
            ridge.height = coordinate(row, "ridge height");
            if (ridge.height == 0)
                name.where.fail("ridge height must be nonzero");
            if (!row.empty() && row.args[row.pos].text == "ruggedness") {
                row.expect("ruggedness");
                ridge.ruggedness = row.ranged("ridge ruggedness", 0, 1);
            }
            recipe_.ridges.push_back(ridge);
        } else if (kind == "road" || kind == "trail") {
            Route route;
            route.id = id;
            route.trail = kind == "trail";
            row.expect("width");
            route.width = positive(row, "route width");
            if (!row.empty() && row.args[row.pos].text == "wear") {
                row.expect("wear");
                route.wear = row.ranged("route wear", 0, 1);
            }
            row.expect("points");
            while (!row.empty()) {
                auto point = horizontal(row);
                if (!route.points.empty() && point.x == route.points.back().x &&
                    point.z == route.points.back().z)
                    name.where.fail("successive route points must differ");
                route.points.push_back(point);
            }
            if (route.points.size() < 2)
                name.where.fail("route needs at least two points");
            it->second.pointCount = route.points.size();
            recipe_.routes.push_back(std::move(route));
        } else if (kind == "cedar") {
            Cedar tree;
            tree.id = id;
            row.expect("at");
            tree.at = horizontal(row);
            row.expect("height");
            tree.height = positive(row, "cedar height");
            row.expect("lean");
            tree.lean = horizontal(row);
            if (++treeCount_ > 4000)
                name.where.fail("site exceeds 4000 cedar instances");
            recipe_.cedars.push_back(tree);
        } else if (kind == "grove" || kind == "outcrop" || kind == "grass") {
            Patch patch;
            patch.id = id;
            row.expect("at");
            patch.center = horizontal(row);
            row.expect("radii");
            patch.radii = {positive(row, "X radius"), positive(row, "Z radius")};
            row.expect("count");
            patch.count = row.integer("instance count", 1, 100'000);
            row.expect("size");
            patch.size = positive(row, "instance size");
            if (kind == "grove") {
                if (!row.empty()) {
                    row.expect("species");
                    const auto& species = row.id();
                    if (species.text != "cedar" && species.text != "broadleaf")
                        species.where.fail("expected cedar or broadleaf grove");
                    patch.deciduous = species.text == "broadleaf";
                    if (patch.deciduous && !row.empty()) {
                        row.expect("autumn");
                        patch.autumn = row.ranged("autumn color", 0, 1);
                    }
                }
                treeCount_ += patch.count;
                if (treeCount_ > 4000)
                    name.where.fail("site exceeds 4000 cedar instances");
                recipe_.groves.push_back(patch);
            } else if (kind == "outcrop") {
                rockCount_ += patch.count;
                if (rockCount_ > 100'000)
                    name.where.fail("site exceeds 100000 rock instances");
                recipe_.outcrops.push_back(patch);
            } else {
                tuftCount_ += patch.count;
                if (tuftCount_ > 100'000)
                    name.where.fail("site exceeds 100000 grass instances");
                recipe_.grass.push_back(patch);
            }
        } else if (kind == "gate" || kind == "hall") {
            Gate gate;
            gate.id = id;
            row.expect("at");
            gate.at = horizontal(row);
            row.expect("width");
            gate.width = positive(row, kind + " width");
            row.expect("height");
            gate.height = positive(row, kind + " height");
            row.expect("yaw");
            gate.yaw = row.number(kind + " yaw");
            if (kind == "gate") {
                if (!row.empty()) {
                    row.expect("walls");
                    gate.walls = {{row.ranged("left wall length", 0, 1000),
                                   row.ranged("right wall length", 0, 1000)}};
                }
                recipe_.gates.push_back(gate);
            } else
                recipe_.halls.push_back(gate);
        } else if (kind == "camera") {
            Camera camera;
            camera.id = id;
            row.expect("from");
            camera.eye = position(row);
            row.expect("to");
            camera.target = position(row);
            if (camera.eye.x == camera.target.x && camera.eye.z == camera.target.z)
                name.where.fail("camera needs a nonvertical view direction for the world-up frame");
            row.expect("fov");
            camera.fov = row.number("camera field of view");
            if (camera.fov <= 0 || camera.fov >= 180)
                name.where.fail("camera field of view must be between 0 and 180 degrees");
            recipe_.cameras.push_back(camera);
        } else if (kind == "reference") {
            Reference ref;
            ref.id = id;
            row.expect("camera");
            ref.camera = row.id().text;
            row.expect("image");
            const auto& image = row.next("quoted image path");
            const std::filesystem::path relative{image.text};
            if (!image.quoted || image.text.empty() || relative.is_absolute() ||
                image.text.find_first_of("\\:") != std::string::npos)
                image.where.fail("image must be a quoted relative path");
            ref.image =
                std::filesystem::absolute(source_.parent_path() / relative).lexically_normal();
            if (!std::filesystem::is_regular_file(ref.image))
                image.where.fail("missing reference image '" + image.text + "'");
            recipe_.references.push_back(std::move(ref));
        } else if (kind == "swatch") {
            Swatch swatch;
            swatch.id = id;
            row.expect("reference");
            swatch.reference = row.id().text;
            row.expect("material");
            const auto& token = row.id();
            static const std::map<std::string, Material> materials{
                {"ground", Ground},   {"road", Road},    {"grass", Grass},   {"bark", Bark},
                {"needles", Needles}, {"stone", Stone},  {"timber", Timber}, {"tile", Tile},
                {"plaster", Plaster}, {"leaves", Leaves}};
            const auto material = materials.find(token.text);
            if (material == materials.end())
                token.where.fail("unknown land material '" + token.text + "'");
            swatch.material = material->second;
            if (!swatchMaterials_.insert(swatch.material).second)
                token.where.fail("duplicate swatch for material '" + token.text + "'");
            row.expect("uv");
            const auto upperLeft = row.empty() ? row.end : row.args[row.pos].where;
            swatch.u0 = row.ranged("swatch U0", 0, 1);
            swatch.v0 = row.ranged("swatch V0", 0, 1);
            swatch.u1 = row.ranged("swatch U1", 0, 1);
            swatch.v1 = row.ranged("swatch V1", 0, 1);
            if (swatch.u1 <= swatch.u0 || swatch.v1 <= swatch.v0)
                upperLeft.fail("swatch rectangle needs positive width and height");
            row.expect("scale");
            swatch.scale = positive(row, "swatch scale");
            if (!row.empty()) {
                row.expect("rectify");
                row.expect("ground");
                if (swatch.material != Ground && swatch.material != Road)
                    token.where.fail("ground rectification requires a ground or road material");
                swatch.rectifyGround = true;
            }
            recipe_.swatches.push_back(std::move(swatch));
        } else {
            Pin pin;
            pin.id = id;
            row.expect("reference");
            pin.reference = row.id().text;
            row.expect("feature");
            pin.feature = row.id().text;
            row.expect("anchor");
            pin.anchor = row.next("anchor").text;
            row.expect("uv");
            pin.u = row.ranged("pin U", 0, 1);
            pin.v = row.ranged("pin V", 0, 1);
            row.expect("tolerance");
            pin.tolerance = row.ranged("pin tolerance", 0, 1);
            recipe_.pins.push_back(std::move(pin));
        }
    }

    const Definition& find(const std::string& name, const Location& use) const {
        auto def = definitions_.find(name);
        if (def == definitions_.end())
            use.fail("unknown id '" + name + "'");
        return def->second;
    }
    void expectType(const std::string& id, const std::string& kind, const Location& use) const {
        if (find(id, use).kind != kind)
            use.fail("'" + id + "' must name a " + kind);
    }
    void validateReferences() const {
        for (const auto& ref : recipe_.references)
            expectType(ref.camera, "camera", definitions_.at(ref.id).location);
        for (const auto& s : recipe_.swatches)
            expectType(s.reference, "reference", definitions_.at(s.id).location);
        for (const auto& pin : recipe_.pins) {
            const auto& where = definitions_.at(pin.id).location;
            expectType(pin.reference, "reference", where);
            const auto& feature = find(pin.feature, where);
            const auto& type = feature.kind;
            const auto& anchor = pin.anchor;
            if (type == "terrain" || type == "camera" || type == "reference" || type == "pin" ||
                type == "swatch" || type == "daylight")
                where.fail("'" + pin.feature + "' is not a pinnable feature");
            if (anchor == "ground" || anchor == "center")
                continue;
            if ((type == "cedar" && anchor == "tip") || (type == "gate" && anchor == "lintel") ||
                (type == "hall" && anchor == "eaves") || (type == "ridge" && anchor == "crest"))
                continue;
            if (type == "road" || type == "trail") {
                if (anchor == "start" || anchor == "end" || anchor == "mid")
                    continue;
                if (anchor.starts_with("point:")) {
                    size_t index{};
                    const char* end = anchor.data() + anchor.size();
                    auto result = std::from_chars(anchor.data() + 6, end, index);
                    if (result.ec == std::errc{} && result.ptr == end && index < feature.pointCount)
                        continue;
                    where.fail("route anchor index must name an existing control point");
                }
            }
            where.fail("invalid anchor '" + anchor + "' for " + type + " '" + pin.feature + "'");
        }
    }
};

} // namespace

Recipe loadRecipe(const std::filesystem::path& path) { return Parser(path).read(); }

} // namespace forge::land
