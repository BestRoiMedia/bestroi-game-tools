#include "forge/Language.hpp"
#include "forge/StdLib.hpp"
#include <algorithm>
#include <cctype>
#include <cmath>
#include <map>
#include <set>
namespace forge {
using J = nlohmann::json;
namespace {
struct Token {
    std::string text;
    size_t line, column;
    bool string{}, number{};
};
struct Value {
    J value;
    std::string dimension;
    Token at;
};

// Include parameters have already been evaluated in the parent scope. Keep their
// dimension when spelling literals for the child, including each vector component.
static std::string overrideLiteral(const J& value, const std::string& dimension) {
    if (dimension.empty())
        return value.dump();
    if (value.is_array()) {
        std::string text = "[";
        for (const auto& element : value) {
            if (text.size() > 1)
                text += ",";
            text += overrideLiteral(element, dimension);
        }
        return text + "]";
    }
    static const std::map<std::string, std::string> units = {
        {"length", "m"}, {"angle", "deg"}, {"volume", "m3"}, {"time", "s"}};
    return value.is_number() ? value.dump() + units.at(dimension) : value.dump();
}

static std::vector<Token> tokenizeSource(const std::string& source, const std::string& filename) {
    auto failAt = [&](size_t ln, size_t col, const std::string& m) -> void {
        throw LanguageError(
            ln, col, filename + ":" + std::to_string(ln) + ":" + std::to_string(col) + ": " + m);
    };
    if (source.size() > 4 * 1024 * 1024) {
        throw LanguageError(1, 1, "Forge source exceeds 4 MiB");
    }
    std::vector<Token> tokens;
    size_t line = 1, column = 1;
    int nesting = 0;
    for (size_t i = 0; i < source.size();) {
        char c = source[i];
        if (c == '\n') {
            if (!nesting) {
                tokens.push_back({";", line, column});
            }
            i++;
            line++;
            column = 1;
            continue;
        }
        if (std::isspace(static_cast<unsigned char>(c))) {
            i++;
            column++;
            continue;
        }
        if (c == '#' || (c == '/' && i + 1 < source.size() && source[i + 1] == '/')) {
            while (i < source.size() && source[i] != '\n') {
                i++;
                column++;
            }
            continue;
        }
        Token t{"", line, column};
        size_t start = i;
        if (c == '"') {
            i++;
            bool escaped = false;
            while (i < source.size()) {
                char ch = source[i++];
                if (ch == '\n') {
                    failAt(t.line, t.column, "unterminated string");
                }
                if (ch == '"' && !escaped) {
                    break;
                }
                if (ch == '\\' && !escaped) {
                    escaped = true;
                } else {
                    escaped = false;
                }
            }
            try {
                t.text = J::parse(source.substr(start, i - start)).get<std::string>();
            } catch (...) {
                failAt(t.line, t.column, "invalid string literal");
            }
            t.string = true;
        } else if (std::isdigit(static_cast<unsigned char>(c)) ||
                   (c == '-' && i + 1 < source.size() &&
                    (std::isdigit(static_cast<unsigned char>(source[i + 1])) ||
                     source[i + 1] == '.')) ||
                   (c == '.' && i + 1 < source.size() &&
                    std::isdigit(static_cast<unsigned char>(source[i + 1])))) {
            if (c == '-') {
                i++;
            }
            while (i < source.size() &&
                   (std::isdigit(static_cast<unsigned char>(source[i])) || source[i] == '.')) {
                i++;
            }
            if (i < source.size() && (source[i] == 'e' || source[i] == 'E')) {
                i++;
                if (i < source.size() && (source[i] == '+' || source[i] == '-')) {
                    i++;
                }
                while (i < source.size() && std::isdigit(static_cast<unsigned char>(source[i]))) {
                    i++;
                }
            }
            t.text = source.substr(start, i - start);
            try {
                size_t used;
                (void)std::stod(t.text, &used);
                if (used != t.text.size()) {
                    failAt(t.line, t.column, "malformed number");
                }
            } catch (const LanguageError&) {
                throw;
            } catch (...) {
                failAt(t.line, t.column, "invalid number");
            }
            t.number = true;
        } else if (std::isalpha(static_cast<unsigned char>(c)) || c == '_') {
            while (i < source.size() &&
                   (std::isalnum(static_cast<unsigned char>(source[i])) || source[i] == '_')) {
                i++;
            }
            t.text = source.substr(start, i - start);
        } else {
            t.text = c;
            i++;
            if ((c == '-' && i < source.size() && source[i] == '>') ||
                (c == '<' && i < source.size() && source[i] == '=')) {
                t.text += source[i++];
            }
            if (c == '(' || c == '[') {
                if (++nesting > 64) {
                    failAt(t.line, t.column, "expression nesting exceeds 64");
                }
            }
            if (c == ')' || c == ']') {
                if (--nesting < 0) {
                    failAt(t.line, t.column, "unmatched closing bracket");
                }
            }
        }
        column += i - start;
        tokens.push_back(t);
        if (tokens.size() > 500000) {
            failAt(t.line, t.column, "too many tokens");
        }
    }
    tokens.push_back({"<eof>", line, column});
    return tokens;
}

class Parser {
    std::vector<Token> tokens;
    size_t cursor{};
    std::string filename;
    std::map<std::string, std::string> rawOverrides;
    std::map<std::string, Value> params;
    J paramSpecs = J::array();
    J nodes = J::array(), assertions = J::array(), actions = J::array(), concepts = J::array();
    J tags = J::array(), variants = J::array(), materials = J::object(), atmosphere = J::object(),
      anatomies = J::object();
    std::string assetRole, assetStyle;
    std::set<std::string> ids;
    size_t synthetic{};

    const Token& peek() const { return tokens.at(cursor); }
    Token take() { return tokens.at(cursor++); }
    bool accept(const std::string& s) {
        if (peek().text == s && !peek().string) {
            take();
            return true;
        }
        return false;
    }
    [[noreturn]] void fail(const Token& t, const std::string& m) const {
        throw LanguageError(t.line, t.column,
                            filename + ":" + std::to_string(t.line) + ":" +
                                std::to_string(t.column) + ": " + m);
    }
    Token expect(const std::string& text) {
        if (peek().text != text || peek().string) {
            fail(peek(), "expected '" + text + "', got '" + peek().text + "'");
        }
        return take();
    }
    std::string name() {
        auto t = take();
        if (t.string || t.number || t.text.empty() ||
            (!std::isalpha(static_cast<unsigned char>(t.text[0])) && t.text[0] != '_')) {
            fail(t, "expected a name");
        }
        return t.text;
    }
    std::string string() {
        if (!peek().string) {
            fail(peek(), "expected a quoted path or string");
        }
        return take().text;
    }
    void separators() {
        while (accept(";")) {
        }
    }

    Value value() {
        Token t = take();
        if (t.text == "[" && !t.string) {
            J array = J::array();
            std::string dimension;
            while (peek().text != "]" || peek().string) {
                auto v = value();
                if (!v.dimension.empty()) {
                    if (v.dimension == "reference") {
                        fail(v.at, "undefined parameter or symbol '" + v.value.get<std::string>() +
                                       "' inside vector");
                    }
                    if (!dimension.empty() && dimension != v.dimension) {
                        fail(v.at, "mixed units in vector/profile");
                    }
                    dimension = v.dimension;
                }
                array.push_back(v.value);
                if (!accept(",")) {
                    break;
                }
            }
            expect("]");
            return {array, dimension, t};
        }
        if (t.string) {
            return {t.text, "", t};
        }
        if (t.number) {
            double n = std::stod(t.text);
            std::string d;
            const std::map<std::string, std::pair<double, std::string>> units = {
                {"m", {1, "length"}},         {"cm", {.01, "length"}},
                {"mm", {.001, "length"}},     {"m3", {1, "volume"}},
                {"cm3", {.000001, "volume"}}, {"mm3", {1e-9, "volume"}},
                {"s", {1, "time"}},           {"ms", {.001, "time"}},
                {"deg", {1, "angle"}},        {"rad", {180 / 3.141592653589793, "angle"}}};
            if (!peek().string) {
                auto it = units.find(peek().text);
                if (it != units.end()) {
                    take();
                    n *= it->second.first;
                    d = it->second.second;
                }
            }
            if (!std::isfinite(n)) {
                fail(t, "number must be finite");
            }
            return {n, d, t};
        }
        if (t.text == "true" || t.text == "false") {
            return {t.text == "true", "", t};
        }
        if (!t.text.empty() &&
            (std::isalpha(static_cast<unsigned char>(t.text[0])) || t.text[0] == '_')) {
            auto pit = params.find(t.text);
            if (pit != params.end() && peek().text != ".") {
                return {pit->second.value, pit->second.dimension, t};
            }
            if ((t.text == "human" || t.text == "joinery" || t.text == "profiles" ||
                 t.text == "std") &&
                peek().text == "." && !peek().string) {
                std::string qualified = t.text;
                while (accept(".")) {
                    qualified += "." + name();
                }
                double cval = 0.0;
                std::string cdim;
                if (lookupStdConstant(qualified, cval, cdim)) {
                    return {cval, cdim, t};
                }
                std::vector<std::vector<double>> prof;
                if (lookupStdProfile(qualified, prof)) {
                    return {prof, "length", t};
                }
                fail(t, "unknown standard library entry '" + qualified + "'");
            }
            if (peek().text == "(" && !peek().string) {
                std::string synthId = "_inline_" + std::to_string(++synthetic);
                parseOpCall(synthId, t.text, t);
                return {synthId, "reference", t};
            }
            return {t.text, "reference", t};
        }
        fail(t, "expected a value");
    }

    Value parseOverrideLiteral(const std::string& paramName, const std::string& raw,
                               const Token& at) {
        Parser sub(raw, "<override:" + paramName + ">", {});
        sub.params = params;
        auto v = sub.value();
        sub.expect("<eof>");
        if (v.dimension == "reference") {
            if (!sub.nodes.empty())
                fail(at, "override for parameter '" + paramName + "' must be a literal");
            // Unquoted string override (such as --variant damaged -> state=damaged)
            return {v.value.get<std::string>(), "", at};
        }
        return v;
    }

    void end() {
        if ((peek().text != "}" || peek().string) && peek().text != "<eof>" && !accept(";")) {
            fail(peek(), "expected newline or ';'");
        }
        separators();
    }

    std::pair<std::string, std::string> socket() {
        auto n = name();
        expect(".");
        std::string s = name();
        while (accept(".")) {
            s += '.' + name();
        }
        return {n, s};
    }

    void add(J node, Token at) {
        std::string id = node.at("id");
        if (!ids.insert(id).second || params.contains(id)) {
            fail(at, "duplicate node or parameter '" + id + "'");
        }
        node["source"] = {{"file", filename}, {"line", at.line}, {"column", at.column}};
        nodes.push_back(std::move(node));
    }

    void parseParam() {
        Token at = peek();
        std::string pname = name();
        if (params.contains(pname) || ids.contains(pname)) {
            fail(at, "duplicate parameter '" + pname + "'");
        }
        expect("=");
        Value defVal = value();
        if (defVal.dimension == "reference") {
            fail(defVal.at, "parameter default must be a literal or standard constant");
        }
        Value resolved = defVal;
        auto ov = rawOverrides.find(pname);
        if (ov != rawOverrides.end()) {
            resolved = parseOverrideLiteral(pname, ov->second, at);
            if (defVal.value.type() != resolved.value.type() &&
                !(defVal.value.is_number() && resolved.value.is_number())) {
                fail(at, "override for parameter '" + pname + "' expects " +
                             defVal.value.type_name());
            }
            if (!resolved.dimension.empty() && defVal.dimension != resolved.dimension) {
                fail(at, "override unit mismatch for parameter '" + pname + "'");
            }
            if (resolved.dimension.empty()) {
                resolved.dimension = defVal.dimension;
            }
        }
        params.emplace(pname, resolved);
        paramSpecs.push_back({{"name", pname},
                              {"default", defVal.value},
                              {"value", resolved.value},
                              {"dimension", defVal.dimension}});
        end();
    }

    void parseOpCall(const std::string& id, const std::string& op, Token at) {
        expect("(");
        std::map<std::string, Value> args;
        std::vector<Value> positional;
        while (peek().text != ")" || peek().string) {
            if (cursor + 1 < tokens.size() && tokens[cursor + 1].text == ":" &&
                !tokens[cursor + 1].string) {
                std::string key = name();
                expect(":");
                auto v = value();
                if (args.contains(key)) {
                    fail(v.at, "duplicate argument '" + key + "'");
                }
                args.emplace(key, std::move(v));
            } else {
                positional.push_back(value());
            }
            if (!accept(",")) {
                break;
            }
        }
        expect(")");

        if (op == "include") {
            if (positional.size() != 1 || !positional[0].value.is_string()) {
                fail(at, "include requires a quoted recipe path as first argument");
            }
            J overridesObj = J::object();
            for (auto& [k, v] : args) {
                if (v.dimension == "reference") {
                    fail(v.at, "include override '" + k + "' must be a concrete value");
                }
                overridesObj[k] = overrideLiteral(v.value, v.dimension);
            }
            add({{"id", id},
                 {"op", "include"},
                 {"path", positional[0].value},
                 {"overrides", overridesObj},
                 {"inputs", J::array()}},
                at);
            return;
        }

        if (op == "select_state") {
            if (positional.size() != 1 || !positional[0].value.is_string()) {
                fail(at, "select_state requires a state string or state parameter as first arg");
            }
            std::string activeState = positional[0].value.get<std::string>();
            if (args.empty()) {
                fail(at, "select_state requires named state branches");
            }
            J cases = J::object();
            for (auto& [k, v] : args) {
                if (v.dimension != "reference") {
                    fail(v.at, "select_state branch '" + k + "' must name a node");
                }
                cases[k] = v.value;
            }
            if (!cases.contains(activeState)) {
                fail(at, "active state '" + activeState + "' is not handled in select_state");
            }
            std::string chosen = cases.at(activeState).get<std::string>();
            add({{"id", id},
                 {"op", "select_state"},
                 {"selected_state", activeState},
                 {"cases", cases},
                 {"inputs", J::array({chosen})}},
                at);
            return;
        }

        std::map<std::string, std::vector<std::string>> keys = {
            {"box", {"dimensions", "bevel", "material"}},
            {"stone", {"dimensions", "seed", "detail", "weathering", "material"}},
            {"bio_entity",
             {"height",
              "build",
              "pose",
              "exertion",
              "gaze_target",
              "skin_material",
              "garment",
              "garment_material",
              "garment_flare",
              "seam_relief",
              "cloth_thickness",
              "obi_tension",
              "hair",
              "hair_material",
              "hair_density",
              "hair_direction",
              "hair_clump_tightness",
              "anatomy",
              "fit_reference",
              "appearance_from",
              "head_sheet",
              "detail_sheet",
              "wind",
              "time",
              "material"}},
            {"reconstruct_sheet",
             {"turnaround", "details", "height", "resolution", "grid_resolution", "relief",
              "pedestal", "material"}},
            {"extrude", {"profile", "height", "divisions", "twist", "taper", "material"}},
            {"revolve", {"profile", "segments", "degrees", "material"}},
            {"union", {}},
            {"subtract", {}},
            {"intersect", {}},
            {"hull", {}},
            {"paint", {"material"}},
            {"weather", {"age", "seed", "material"}},
            {"displace",
             {"field", "amplitude", "frequency", "octaves", "lobes", "seed", "material"}},
            {"fracture", {"pieces", "seed", "grain", "material"}},
            {"mortise", {"socket", "dimensions", "offset"}},
            {"tenon", {"socket", "dimensions", "offset"}},
            {"ground", {"floor"}},
            {"cut", {"normal", "offset", "side"}},
            {"carve", {"dimensions", "center"}},
            {"transform", {"translation", "rotation_degrees", "scale"}},
            {"mirror", {"normal"}},
            {"linear_array", {"count", "step"}},
            {"radial_array", {"count", "degrees"}},
            {"socket", {"name", "from", "offset", "normal", "tangent"}},
            {"import",
             {"path", "height", "clip", "time", "loop", "reference", "forward", "reproject_pbr"}},
            {"auto_rig", {"path", "height", "archetype", "template", "hands", "material"}},
            {"grip", {"hand", "target", "style"}},
            {"gait", {"style", "speed", "duration", "time", "loop"}},
            {"facial_morphs", {"preset", "active", "weight"}},
            {"drape",
             {"collider", "pin", "duration", "compliance", "bend", "damping", "wind", "floor"}},
            {"secondary_motion",
             {"part", "attach_bone", "prefix", "segments", "stiffness", "damping", "wind", "time",
              "duration"}},
            {"retarget",
             {"source", "clip", "time", "loop", "lock_feet", "grip_offset", "left_hand_target",
              "max_wrist_bend"}},
            {"destructible", {"material", "strength"}}};
        if (!keys.contains(op)) {
            fail(at, "unknown operation '" + op + "'");
        }
        J n = {{"id", id}, {"op", op}, {"inputs", J::array()}};
        size_t p = 0;
        if ((op == "box" || op == "stone") && !positional.empty()) {
            n["dimensions"] = positional[0].value;
            if (!positional[0].dimension.empty() && positional[0].dimension != "length") {
                fail(positional[0].at, op + " dimensions require length");
            }
            p = 1;
        } else if ((op == "import" || op == "auto_rig") && !positional.empty() &&
                   positional[0].value.is_string() && positional[0].dimension != "reference") {
            n["path"] = positional[0].value;
            p = 1;
        } else if (op == "reconstruct_sheet" && !positional.empty() &&
                   positional[0].value.is_string() && positional[0].dimension != "reference") {
            n["turnaround"] = positional[0].value;
            p = 1;
        }
        for (; p < positional.size(); p++) {
            auto& v = positional[p];
            if (v.dimension != "reference") {
                fail(v.at, "positional geometry inputs must be node names; use named parameters");
            }
            n["inputs"].push_back(v.value);
        }
        std::set<std::string> lengths = {
            "detail",    "dimensions",  "bevel",       "profile",
            "height",    "offset",      "center",      "translation",
            "step",      "floor",       "grip_offset", "left_hand_target",
            "amplitude", "gaze_target", "seam_relief", "cloth_thickness"};
        std::set<std::string> angles = {"twist", "degrees", "rotation_degrees", "max_wrist_bend"};
        std::set<std::string> times = {"time", "duration"};
        std::set<std::string> nodeRefArgs = {"target", "collider", "part"};
        for (auto& [key, v] : args) {
            if (std::find(keys[op].begin(), keys[op].end(), key) == keys[op].end()) {
                fail(v.at, "unknown parameter '" + key + "' for " + op);
            }
            if (n.contains(key)) {
                fail(v.at, "duplicate parameter '" + key + "'");
            }
            if (nodeRefArgs.contains(key)) {
                if (v.dimension != "reference") {
                    fail(v.at, "'" + key + "' for " + op + " must reference a geometry node");
                }
                n[key] = v.value;
                continue;
            }
            std::string required = lengths.contains(key)  ? "length"
                                   : angles.contains(key) ? "angle"
                                   : times.contains(key)  ? "time"
                                                          : "";
            if (v.dimension != "reference" && !v.dimension.empty() && v.dimension != required) {
                fail(v.at, "wrong units for '" + key + "'; expected " +
                               (required.empty() ? "unitless value" : required));
            }
            std::string targetKey = (op == "retarget" && key == "source") ? "motion_source" : key;
            if (n.contains(targetKey)) {
                fail(v.at, "duplicate parameter '" + key + "'");
            }
            n[targetKey] = v.value;
        }
        const std::map<std::string, std::vector<std::string>> required = {
            {"box", {"dimensions"}},
            {"stone", {"dimensions"}},
            {"extrude", {"profile", "height"}},
            {"revolve", {"profile"}},
            {"paint", {"material"}},
            {"weather", {"age"}},
            {"fracture", {"pieces"}},
            {"mortise", {"dimensions"}},
            {"tenon", {"dimensions"}},
            {"carve", {"dimensions", "center"}},
            {"cut", {"normal"}},
            {"mirror", {"normal"}},
            {"linear_array", {"count", "step"}},
            {"radial_array", {"count"}},
            {"socket", {"name"}},
            {"import", {"path"}},
            {"reconstruct_sheet", {"turnaround"}},
            {"secondary_motion", {"part"}},
            {"retarget", {"motion_source"}}};
        if (auto r = required.find(op); r != required.end()) {
            for (auto& key : r->second) {
                if (!n.contains(key)) {
                    fail(at, "missing parameter '" + key + "' for " + op);
                }
            }
        }
        size_t count = n["inputs"].size();
        bool primitive = op == "box" || op == "stone" || op == "bio_entity" ||
                         op == "reconstruct_sheet" || op == "extrude" || op == "revolve" ||
                         op == "import" || (op == "auto_rig" && n.contains("path"));
        bool multiple = op == "union" || op == "subtract" || op == "intersect" || op == "hull";
        if ((primitive && count != 0) || (!primitive && !multiple && count != 1) ||
            (multiple && count < 1)) {
            fail(at, "wrong number of geometry inputs for " + op);
        }
        // Append secondary node-ref arguments into inputs[] after primary input for DAG tracking
        for (const char* refKey : {"target", "collider", "part"}) {
            if (n.contains(refKey)) {
                n["inputs"].push_back(n[refKey]);
            }
        }
        for (auto& key : {"count", "segments", "divisions", "pieces", "seed", "octaves", "lobes",
                          "resolution", "grid_resolution"}) {
            if (n.contains(key) &&
                (!n[key].is_number() || std::floor(n[key].get<double>()) != n[key].get<double>())) {
                fail(at, std::string(key) + " must be an integer");
            }
        }
        if (op == "cut" && n.contains("side") && n["side"] != "positive" &&
            n["side"] != "negative") {
            fail(at, "cut side must be positive or negative");
        }
        if (op == "destructible" && n.contains("strength") &&
            (!n["strength"].is_number() || n["strength"].get<double>() <= 0)) {
            fail(at, "strength must be positive");
        }
        if (op == "weather" && (!n["age"].is_number() || n["age"].get<double>() < 0.0 ||
                                n["age"].get<double>() > 1.0)) {
            fail(at, "weather age must be a number in [0, 1]");
        }
        if ((op == "import" || op == "retarget" || op == "gait") && n.contains("loop") &&
            !n["loop"].is_boolean()) {
            fail(at, "loop must be true or false");
        }
        if (op == "import" && n.contains("reproject_pbr") && !n["reproject_pbr"].is_boolean()) {
            fail(at, "reproject_pbr must be true or false");
        }
        if (op == "retarget" && n.contains("lock_feet") && !n["lock_feet"].is_boolean()) {
            fail(at, "lock_feet must be true or false");
        }
        if (op == "reconstruct_sheet" && n.contains("pedestal") && !n["pedestal"].is_boolean()) {
            fail(at, "pedestal must be true or false");
        }
        add(n, at);
    }

    void parseMaterialBlock() {
        Token at = peek();
        std::string matName = peek().string ? string() : name();
        if (materials.contains(matName)) {
            fail(at, "duplicate material definition '" + matName + "'");
        }
        expect("{");
        separators();
        J m = {{"name", matName}};
        const std::set<std::string> allowed = {
            "substrate", "pattern",  "scale",  "bump",         "seam_wear", "cavity_patina",
            "roughness", "metallic", "albedo", "patina_color", "emissive"};
        while (peek().text != "}" || peek().string) {
            if (peek().text == "<eof>") {
                fail(peek(), "missing closing '}' for material '" + matName + "'");
            }
            Token kt = peek();
            std::string k = name();
            if (!allowed.contains(k)) {
                fail(kt, "unknown material property '" + k + "'");
            }
            if (!accept(":")) {
                accept("=");
            }
            auto v = value();
            if (!v.dimension.empty()) {
                fail(v.at, "material property '" + k + "' expects a unitless value");
            }
            m[k] = v.value;
            end();
        }
        expect("}");
        end();
        materials[matName] = std::move(m);
    }

    void parseAnatomyBlock() {
        Token at = peek();
        std::string anatName = peek().string ? string() : name();
        if (anatomies.contains(anatName)) {
            fail(at, "duplicate anatomy definition '" + anatName + "'");
        }
        expect("{");
        separators();
        J a = {{"name", anatName}};
        const std::set<std::string> allowed = {"eyelids",
                                               "lips",
                                               "cheekbones",
                                               "nose",
                                               "jaw",
                                               "ears",
                                               "fingers",
                                               "muscle_tone",
                                               "subcutaneous_fat",
                                               "head_scale",
                                               "shoulder_scale",
                                               "hip_scale",
                                               "waist_scale",
                                               "protected_regions"};
        while (peek().text != "}" || peek().string) {
            if (peek().text == "<eof>") {
                fail(peek(), "missing closing '}' for anatomy '" + anatName + "'");
            }
            Token kt = peek();
            std::string k = name();
            if (!allowed.contains(k)) {
                fail(kt, "unknown anatomy sculpt property '" + k + "'");
            }
            if (!accept(":")) {
                accept("=");
            }
            auto v = value();
            if (!v.dimension.empty()) {
                fail(v.at, "anatomy property '" + k + "' expects a unitless value");
            }
            a[k] = v.value;
            end();
        }
        expect("}");
        end();
        anatomies[anatName] = std::move(a);
    }

    void parseAtmosphereBlock() {
        Token at = peek();
        if (!atmosphere.empty()) {
            fail(at, "duplicate atmosphere block in asset");
        }
        expect("{");
        separators();
        const std::set<std::string> allowed = {
            "preset",        "solve_lighting", "density",        "height_falloff", "anisotropy",
            "color",         "plume",          "gi_bounces",     "sun_direction",  "sun_kelvin",
            "sun_intensity", "contrast",       "rim_separation", "bloom"};
        while (peek().text != "}" || peek().string) {
            if (peek().text == "<eof>") {
                fail(peek(), "missing closing '}' for atmosphere block");
            }
            Token kt = peek();
            std::string k = name();
            if (!allowed.contains(k)) {
                fail(kt, "unknown atmosphere property '" + k + "'");
            }
            if (!accept(":")) {
                accept("=");
            }
            auto v = value();
            if (!v.dimension.empty()) {
                fail(v.at, "atmosphere property '" + k + "' expects a unitless value");
            }
            atmosphere[k] = v.value;
            end();
        }
        expect("}");
        end();
    }

    void binding() {
        Token at = peek();
        accept("let");
        std::string id = name();
        expect("=");
        std::string op = name();
        parseOpCall(id, op, at);
        end();
    }

    void parseRequire() {
        Token checkTok = peek();
        std::string check = name();
        expect("(");
        J c = {{"check", check},
               {"source",
                {{"file", filename}, {"line", checkTok.line}, {"column", checkTok.column}}}};
        std::string expectedDim;
        if (check == "contact") {
            auto a = socket();
            expect(",");
            auto b = socket();
            c["a"] = a.first;
            c["socket_a"] = a.second;
            c["b"] = b.first;
            c["socket_b"] = b.second;
            expectedDim = "length";
        } else if (check == "grounding") {
            c["a"] = name();
            expectedDim = "length";
        } else if (check == "interpenetration") {
            c["a"] = name();
            expect(",");
            c["b"] = name();
            expectedDim = "volume";
        } else if (check == "stability") {
            c["a"] = name();
            if (accept(",")) {
                c["support"] = name();
            }
            expectedDim = "angle_or_length";
        } else if (check == "articulation") {
            c["a"] = name();
            expect(",");
            c["b"] = name();
            while (accept(",")) {
                std::string k = name();
                expect(":");
                auto v = value();
                if (k == "pivot" || k == "slide") {
                    if (!v.dimension.empty() && v.dimension != "length") {
                        fail(v.at, k + " requires length coordinates");
                    }
                    c[k] = v.value;
                } else if (k == "axis") {
                    c[k] = v.value;
                } else if (k == "sweep") {
                    if (!v.dimension.empty() && v.dimension != "angle") {
                        fail(v.at, "sweep requires angle units");
                    }
                    c[k] = v.value;
                } else if (k == "socket") {
                    if (!v.value.is_string()) {
                        fail(v.at, "socket requires a quoted socket name");
                    }
                    c[k] = v.value;
                } else if (k == "steps") {
                    c[k] = v.value;
                } else {
                    fail(v.at, "unknown articulation parameter '" + k + "'");
                }
            }
            expectedDim = "volume";
        } else if (check == "playable") {
            bool first = true;
            while (peek().text != ")" || peek().string) {
                if (!first) {
                    expect(",");
                }
                first = false;
                std::string k = name();
                expect(":");
                auto v = value();
                if (k != "from" && k != "to" && k != "radius" && k != "height" && k != "step") {
                    fail(v.at, "unknown playable parameter '" + k + "'");
                }
                if (!v.dimension.empty() && v.dimension != "length") {
                    fail(v.at, "playable parameter '" + k + "' requires length units");
                }
                c[k] = v.value;
            }
            if (!c.contains("from") || !c.contains("to")) {
                fail(checkTok, "playable requires from: [...] and to: [...]");
            }
            expectedDim = "length";
        } else if (check == "budget") {
            std::string metric = name();
            if (metric != "triangles") {
                fail(checkTok, "budget metric must be triangles");
            }
            c["metric"] = metric;
            expectedDim = "";
        } else if (check == "style_compliance") {
            expectedDim = "";
        } else if (check == "uv_valid") {
            c["a"] = name();
            expectedDim = "";
        } else if (check == "rig_integrity") {
            c["a"] = name();
            expectedDim = "";
        } else if (check == "motion_quality") {
            c["a"] = name();
            expectedDim = "length";
        } else if (check == "grip_quality") {
            c["a"] = name();
            expectedDim = "length";
        } else if (check == "morph_integrity") {
            c["a"] = name();
            expectedDim = "";
        } else if (check == "drape_quality") {
            c["a"] = name();
            expectedDim = "length";
        } else if (check == "pbr_valid") {
            if (peek().text != ")" || peek().string) {
                c["a"] = name();
            }
            expectedDim = "";
        } else if (check == "lighting_quality") {
            expectedDim = "";
        } else if (check == "detail_spectrum") {
            if (peek().text != ")" || peek().string) {
                c["a"] = name();
            }
            expectedDim = "";
        } else if (check == "bio_plausibility") {
            c["a"] = name();
            expectedDim = "";
        } else if (check == "view_consistency") {
            expectedDim = "";
        } else if (check == "reference_fit") {
            c["a"] = name();
            if (accept(",")) {
                c["ref"] = peek().string ? string() : name();
            }
            expectedDim = "";
        } else if (check == "sheet_fidelity") {
            c["a"] = name();
            expectedDim = "";
        } else {
            fail(checkTok, "unknown spatial or lint check '" + check + "'");
        }
        expect(")");
        bool strict = !accept("<=");
        if (strict) {
            expect("<");
        }
        c["strict"] = strict;
        auto v = value();
        if (!v.value.is_number()) {
            fail(v.at, "tolerance must be numeric");
        }
        if (expectedDim == "angle_or_length") {
            if (!v.dimension.empty() && v.dimension != "angle" && v.dimension != "length") {
                fail(v.at, "stability tolerance expects angle (deg) or length (m/cm/mm)");
            }
            c["unit"] = v.dimension.empty() ? "angle" : v.dimension;
        } else if (!v.dimension.empty() && v.dimension != expectedDim) {
            fail(v.at, "wrong tolerance units; expected " +
                           (expectedDim.empty() ? "unitless number" : expectedDim));
        }
        c["tolerance"] = v.value;
        assertions.push_back(c);
        end();
    }

  public:
    Parser(const std::string& source, std::string file,
           std::map<std::string, std::string> overrides)
        : tokens(tokenizeSource(source, file)), filename(std::move(file)),
          rawOverrides(std::move(overrides)) {}

    J parse() {
        separators();
        expect("asset");
        std::string asset = name();
        expect("{");
        separators();
        J outputs = J::array();
        while (peek().text != "}" || peek().string) {
            if (peek().text == "<eof>") {
                fail(peek(), "missing asset closing brace");
            }
            if (accept("param")) {
                parseParam();
            } else if (accept("role")) {
                assetRole = string();
                end();
            } else if (accept("use_style")) {
                assetStyle = string();
                end();
            } else if (accept("tags")) {
                do {
                    tags.push_back(string());
                } while (accept(","));
                end();
            } else if (accept("variants")) {
                do {
                    variants.push_back(string());
                } while (accept(","));
                end();
            } else if (accept("material")) {
                parseMaterialBlock();
            } else if (accept("anatomy")) {
                parseAnatomyBlock();
            } else if (accept("atmosphere")) {
                parseAtmosphereBlock();
            } else if (accept("concept")) {
                std::string id = name(), path = string();
                std::string prompt;
                if (accept("prompt")) {
                    prompt = string();
                }
                concepts.push_back({{"id", id}, {"path", path}, {"prompt", prompt}});
                end();
            } else if (accept("mount")) {
                Token at = peek();
                auto s = socket();
                expect("->");
                auto t = socket();
                expect("flush");
                std::string output;
                if (accept("as")) {
                    output = name();
                } else {
                    fail(peek(), "mount requires 'as placed_name'; source nodes remain immutable");
                }
                add({{"id", output},
                     {"op", "attach"},
                     {"inputs", {s.first, t.first}},
                     {"source_socket", s.second},
                     {"target_socket", t.second}},
                    at);
                end();
            } else if (accept("require")) {
                parseRequire();
            } else if (accept("show")) {
                do {
                    outputs.push_back(name());
                } while (accept(","));
                end();
            } else if (accept("inspect")) {
                J modes = J::array();
                while ((peek().text != ";" || peek().string) &&
                       (peek().text != "}" || peek().string)) {
                    modes.push_back(name());
                }
                actions.push_back({{"kind", "inspect"}, {"modes", modes}});
                end();
            } else if (accept("capture")) {
                J action = {{"kind", "capture"}, {"mode", name()}};
                while ((peek().text != ";" || peek().string) &&
                       (peek().text != "}" || peek().string)) {
                    std::string key = name();
                    expect(":");
                    auto v = value();
                    if (key != "duration" && key != "fps" && key != "loop") {
                        fail(v.at, "unknown capture parameter");
                    }
                    if (key == "duration" && !v.dimension.empty() && v.dimension != "time") {
                        fail(v.at, "capture duration requires seconds");
                    }
                    if (key == "fps" &&
                        (!v.value.is_number() || !v.dimension.empty() ||
                         std::floor(v.value.get<double>()) != v.value.get<double>())) {
                        fail(v.at, "fps must be a unitless integer");
                    }
                    if (key == "loop" && !v.value.is_boolean()) {
                        fail(v.at, "capture loop must be true or false");
                    }
                    action[key] = v.value;
                }
                actions.push_back(action);
                end();
            } else {
                binding();
            }
        }
        expect("}");
        separators();
        expect("<eof>");
        for (const auto& [key, value] : rawOverrides) {
            if (!params.contains(key))
                fail(tokens.front(),
                     "unknown parameter override '" + key + "' in asset '" + asset + "'");
        }
        if (outputs.empty()) {
            fail(tokens[0], "asset requires 'show node, ...' to select its assembled pieces");
        }
        J out = {{"schema", "forge.recipe/1"},
                 {"language", "forge/0.8"},
                 {"asset", asset},
                 {"nodes", nodes},
                 {"outputs", outputs},
                 {"assertions", assertions},
                 {"actions", actions},
                 {"concepts", concepts}};
        if (!materials.empty()) {
            out["materials"] = materials;
        }
        if (!anatomies.empty()) {
            out["anatomies"] = anatomies;
        }
        if (!atmosphere.empty()) {
            out["atmosphere"] = atmosphere;
        }
        if (!paramSpecs.empty()) {
            out["params"] = paramSpecs;
        }
        if (!assetRole.empty()) {
            out["role"] = assetRole;
        }
        if (!assetStyle.empty()) {
            out["style"] = assetStyle;
        }
        if (!tags.empty()) {
            out["tags"] = tags;
        }
        if (!variants.empty()) {
            out["variants"] = variants;
        }
        return out;
    }
};
} // namespace

nlohmann::json compileForge(const std::string& source, const std::string& filename,
                            const std::map<std::string, std::string>& paramOverrides) {
    return Parser(source, filename, paramOverrides).parse();
}
} // namespace forge
