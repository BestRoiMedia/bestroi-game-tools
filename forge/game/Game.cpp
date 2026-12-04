#include "Internal.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <limits>
#include <nlohmann/json.hpp>
#include <random>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace forge::game {
namespace fs = std::filesystem;
using Json = nlohmann::json;

namespace {
void require(bool satisfied, const std::string& message) {
    if (!satisfied) throw std::invalid_argument(message);
}
bool alpha(char c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'); }
bool digit(char c) { return c >= '0' && c <= '9'; }
void validPosition(const Position& coordinates) {
    for (const double n : coordinates) require(std::isfinite(n), "position must be finite");
}
void validName(const std::string& name) {
    require(detail::isName(name), "invalid identifier '" + name + "'");
}
void validResource(const Resource& resource, const std::string& kind) {
    require(!resource.name.empty(), "missing " + kind + " declaration");
    validName(resource.name);
    require(detail::isAssetPath(resource.path.generic_string()), "invalid " + kind + " asset path");
}

std::int64_t readInteger(const Json& value) {
    require(value.is_number_integer(), "expected integer");
    if (value.is_number_unsigned())
        require(value.get<std::uint64_t>() <= std::uint64_t(std::numeric_limits<std::int64_t>::max()),
                "integer outside signed 64-bit range");
    return value.get<std::int64_t>();
}
Position readPosition(const Json& value) {
    require(value.is_array() && value.size() == 3, "position requires three coordinates");
    for (const auto& coordinate : value) require(coordinate.is_number(), "expected a numeric coordinate");
    return value.get<Position>();
}
const Json& member(const Json& obj, const char* key, Json::value_t kind) {
    const auto& result = obj.at(key);
    require(result.type() == kind, std::string("incorrect type for '") + key + "'");
    return result;
}

constexpr const char* schema = "forge.game/1";
Json encode(const Program& p) {
    Json j = {{"schema", schema}, {"name", p.name}, {"initial", p.initial},
              {"events", p.events}, {"bindings", p.bindings}, {"counters", p.counters},
              {"scene", {{"name", p.scene.name}, {"path", p.scene.path.generic_string()}}},
              {"actor", {{"name", p.actor.name}, {"path", p.actor.path.generic_string()}, {"spawn", p.actor.spawn}}},
              {"zones", Json::array()}, {"states", Json::object()}};
    for (const auto& [name, mount] : p.actor.attachments) {
        j["actor"]["attachments"][name] = {{"socket", mount.socket}, {"offset_m", mount.offset},
                                           {"rotation_deg", mount.rotationDegrees}, {"pivot_m", mount.pivot},
                                           {"curls", mount.curls}};
        if (!mount.mesh.empty()) j["actor"]["attachments"][name]["mesh"] = mount.mesh.generic_string();
        if (mount.support) {
            const auto& contact = *mount.support;
            auto& support = j["actor"]["attachments"][name]["support"];
            support = {
                {"socket", contact.socket}, {"point_m", contact.point}, {"clips", contact.clips}};
            if (contact.holdPosition) {
                support["hold_position_m"] = *contact.holdPosition;
                support["hold_rotation_deg"] = *contact.holdRotationDegrees;
                if (contact.baseClip) support["base_clip"] = *contact.baseClip;
                if (contact.settleMeters != 0) support["settle_m"] = contact.settleMeters;
                for (const auto& [clip, pose] : contact.poses) {
                    support["poses"][clip] = {{"position_m", pose.position}, {"rotation_deg", pose.rotationDegrees}};
                    if (pose.settleMeters) support["poses"][clip]["settle_m"] = *pose.settleMeters;
                }
            }
        }
    }
    for (const auto& zone : p.zones)
        j["zones"].push_back({{"name", zone.name}, {"center", zone.center}, {"radius", zone.radius}});
    for (const auto& [name, state] : p.states) {
        Json transitions = Json::object();
        for (const auto& [event, t] : state.on) {
            transitions[event] = {{"target", t.target}};
            if (t.add) transitions[event]["add"] = {{"counter", t.add->counter}, {"amount", t.add->amount}};
        }
        j["states"][name] = {{"status", state.status}, {"on", std::move(transitions)}};
    }
    return j;
}

Program decode(const Json& j) {
    require(j.at("schema") == schema, "unsupported Forge game package version");
    Program p;
    p.name = j.at("name").get<std::string>();
    p.initial = j.at("initial").get<std::string>();
    auto readResource = [](const Json& entry, Resource& resource) {
        resource.name = entry.at("name").get<std::string>();
        resource.path = entry.at("path").get<std::string>();
    };
    readResource(j.at("scene"), p.scene);
    readResource(j.at("actor"), p.actor);
    p.actor.spawn = readPosition(j.at("actor").at("spawn"));
    if (j.at("actor").contains("attachments")) {
        for (const auto& [name, entry] : member(j.at("actor"), "attachments", Json::value_t::object).items()) {
            auto& mount = p.actor.attachments[name];
            mount.socket = member(entry, "socket", Json::value_t::string).get<std::string>();
            if (entry.contains("mesh")) {
                const auto resource = member(entry, "mesh", Json::value_t::string).get<std::string>();
                require(detail::isAssetPath(resource), "invalid attachment mesh path");
                mount.mesh = resource;
            }
            mount.offset = readPosition(entry.at("offset_m"));
            mount.rotationDegrees = readPosition(entry.at("rotation_deg"));
            mount.pivot = readPosition(entry.at("pivot_m"));
            if (entry.contains("support")) {
                const auto& s = member(entry, "support", Json::value_t::object);
                mount.support.emplace();
                mount.support->socket = member(s, "socket", Json::value_t::string).get<std::string>();
                mount.support->point = readPosition(s.at("point_m"));
                if (s.contains("hold_position_m"))
                    mount.support->holdPosition = readPosition(s.at("hold_position_m"));
                if (s.contains("hold_rotation_deg"))
                    mount.support->holdRotationDegrees = readPosition(s.at("hold_rotation_deg"));
                if (s.contains("base_clip"))
                    mount.support->baseClip = member(s, "base_clip", Json::value_t::string).get<std::string>();
                if (s.contains("poses")) {
                    for (const auto& [clip, pose] : member(s, "poses", Json::value_t::object).items()) {
                        auto& p = mount.support->poses[clip];
                        p.position = readPosition(pose.at("position_m"));
                        p.rotationDegrees = readPosition(pose.at("rotation_deg"));
                        if (pose.contains("settle_m")) p.settleMeters = pose.at("settle_m").get<double>();
                    }
                }
                if (s.contains("settle_m")) mount.support->settleMeters = s.at("settle_m").get<double>();
                for (const auto& clip : member(s, "clips", Json::value_t::array))
                    require(mount.support->clips.insert(clip.get<std::string>()).second, "duplicate support clip");
            }
            for (const auto& [finger, value] : member(entry, "curls", Json::value_t::object).items()) {
                require(value.is_number(), "curl must be a number");
                mount.curls.emplace(finger, value.get<double>());
            }
        }
    }
    for (const auto& zone : member(j, "zones", Json::value_t::array))
        p.zones.push_back({zone.at("name").get<std::string>(), readPosition(zone.at("center")),
                           zone.at("radius").get<double>()});
    for (const auto& event : member(j, "events", Json::value_t::array))
        require(p.events.insert(event.get<std::string>()).second, "duplicate event");
    p.bindings = member(j, "bindings", Json::value_t::object).get<decltype(p.bindings)>();
    for (const auto& [name, value] : member(j, "counters", Json::value_t::object).items())
        p.counters.emplace(name, readInteger(value));
    for (auto& [name, obj] : member(j, "states", Json::value_t::object).items()) {
        State& state = p.states[name];
        state.status = obj.at("status").get<std::string>();
        for (auto& [event, value] : member(obj, "on", Json::value_t::object).items()) {
            auto& t = state.on[event];
            t.target = value.at("target").get<std::string>();
            if (value.contains("add")) {
                const auto& effect = value.at("add");
                t.add = Addition{effect.at("counter").get<std::string>(), readInteger(effect.at("amount"))};
            }
        }
    }
    detail::validate(p);
    return p;
}
} // namespace

namespace detail {
bool isName(const std::string& text) {
    if (text.empty() || (!alpha(text.front()) && text.front() != '_')) return false;
    return std::all_of(text.begin(), text.end(), [](char c) { return alpha(c) || digit(c) || c == '_'; });
}
bool isKey(const std::string& text) {
    return !text.empty() && std::all_of(text.begin(), text.end(), [](char c) {
        return (c >= 'a' && c <= 'z') || digit(c) || c == '_';
    });
}
bool isFinger(const std::string& text) {
    return text == "thumb" || text == "index" || text == "middle" || text == "ring" || text == "little";
}
bool isAssetPath(const std::string& text) {
    const fs::path path(text);
    if (text.empty() || path.is_absolute() || path.has_root_name() ||
        text.find_first_of("\\:") != std::string::npos ||
        std::any_of(text.begin(), text.end(), [](unsigned char c) { return c < 32; }))
        return false;
    for (const auto& part : path)
        if (part.empty() || part == "." || part == "..") return false;
    return true;
}
std::string readFile(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open " + path.string());
    std::ostringstream buffer;
    buffer << input.rdbuf();
    if (input.bad()) throw std::runtime_error("cannot read " + path.string());
    return buffer.str();
}
void validate(const Program& p) {
    validName(p.name);
    validResource(p.scene, "scene");
    validResource(p.actor, "actor");
    validPosition(p.actor.spawn);
    for (const auto& [name, mount] : p.actor.attachments) {
        validName(name);
        validName(mount.socket);
        require(mount.mesh.empty() || isAssetPath(mount.mesh.generic_string()), "invalid attachment mesh path");
        validPosition(mount.offset);
        validPosition(mount.rotationDegrees);
        validPosition(mount.pivot);
        if (mount.support) {
            const auto& support = *mount.support;
            validName(support.socket);
            require(support.socket != mount.socket, "support socket must differ from attachment socket");
            validPosition(support.point);
            require(support.holdPosition.has_value() == support.holdRotationDegrees.has_value(),
                    "holdAt and holdRotate must be supplied together");
            if (support.holdPosition) {
                validPosition(*support.holdPosition);
                validPosition(*support.holdRotationDegrees);
            }
            if (support.baseClip) {
                require(support.holdPosition.has_value(), "holdBase requires holdAt and holdRotate");
                validName(*support.baseClip);
            }
            require(!support.clips.empty(), "support contact requires a clip");
            require(std::isfinite(support.settleMeters) && support.settleMeters >= 0 &&
                    (support.settleMeters == 0 || support.holdPosition), "invalid holdSettle distance");
            for (const auto& clip : support.clips) validName(clip);
            for (const auto& [clip, pose] : support.poses) {
                require(support.holdPosition.has_value(), "holdPose requires a default holdAt and holdRotate");
                require(support.clips.contains(clip), "holdPose uses a clip outside the support list: " + clip);
                validPosition(pose.position);
                validPosition(pose.rotationDegrees);
                if (pose.settleMeters)
                    require(std::isfinite(*pose.settleMeters) && *pose.settleMeters >= 0, "invalid settle distance");
            }
        }
        for (const auto& [finger, value] : mount.curls) {
            require(isFinger(finger), "unknown finger '" + finger + "'");
            require(std::isfinite(value) && value >= 0 && value <= 1, "curl must be between 0 and 1");
        }
    }
    require(!p.initial.empty(), "missing initial state");
    require(p.states.contains(p.initial), "unknown initial state '" + p.initial + "'");
    for (const auto& event : p.events) validName(event);
    for (const auto& [key, event] : p.bindings) {
        require(isKey(key), "invalid key '" + key + "'");
        require(p.events.contains(event), "binding references unknown event '" + event + "'");
    }
    std::set<std::string> zoneNames;
    for (const auto& zone : p.zones) {
        require(zoneNames.insert(zone.name).second, "duplicate zone '" + zone.name + "'");
        require(p.events.contains(zone.name), "zone references unknown event '" + zone.name + "'");
        validPosition(zone.center);
        require(std::isfinite(zone.radius) && zone.radius > 0, "zone radius must be positive and finite");
    }
    for (const auto& [name, value] : p.counters) validName(name);
    for (const auto& [name, state] : p.states) {
        validName(name);
        for (const auto& [event, t] : state.on) {
            require(p.events.contains(event), "unknown event '" + event + "'");
            require(p.states.contains(t.target), "unknown target state '" + t.target + "'");
            if (t.add) require(p.counters.contains(t.add->counter), "unknown counter '" + t.add->counter + "'");
        }
    }
}
} // namespace detail

Program loadProgram(const fs::path& path) {
    const auto data = detail::readFile(path);
    try {
        return decode(Json::parse(data));
    } catch (const std::exception& e) {
        throw std::runtime_error(path.string() + ": " + e.what());
    }
}
Program compilePackage(const fs::path& source, const fs::path& output) {
    Program program = compileFile(source);
    if (fs::exists(output) && fs::equivalent(source, output))
        throw std::invalid_argument("game package would overwrite its source recipe: " + output.string());
    writeProgram(program, output);
    return program;
}

void writeProgram(const Program& program, const fs::path& path) {
    detail::validate(program);
    const auto data = encode(program).dump(2) + "\n";
    const auto parent = path.has_parent_path() ? path.parent_path() : fs::path(".");
    auto protectResource = [&](const fs::path& resource) {
        const auto asset = parent / resource;
        if (fs::weakly_canonical(fs::absolute(asset)) == fs::weakly_canonical(fs::absolute(path)) ||
            (fs::exists(asset) && fs::exists(path) && fs::equivalent(asset, path)))
            throw std::invalid_argument("game package conflicts with referenced resource: " + resource.string());
    };
    protectResource(program.scene.path);
    protectResource(program.actor.path);
    for (const auto& [name, attachment] : program.actor.attachments)
        if (!attachment.mesh.empty())
            protectResource(attachment.mesh);
    fs::create_directories(parent);
    // Publish by rename on the same filesystem. Concurrent builds get independent scratch files.
    std::random_device random;
    fs::path staging;
    do {
        staging = parent / (".forge-game-" + std::to_string(random()));
    } while (!fs::create_directory(staging));
    try {
        const auto temp = staging / "package";
        std::ofstream output(temp, std::ios::binary);
        output.exceptions(std::ios::badbit | std::ios::failbit);
        output << data;
        output.close();
        fs::rename(temp, path);
    } catch (...) {
        std::error_code ec;
        fs::remove_all(staging, ec);
        throw;
    }
    fs::remove(staging);
}

Session::Session(Program program) : program_(std::move(program)) {
    detail::validate(program_);
    reset();
}
void Session::reset() {
    counters_ = program_.counters;
    current_ = program_.initial;
}
bool Session::dispatch(const std::string& event) {
    const auto& rules = program_.states.at(current_).on;
    const auto rule = rules.find(event);
    if (rule == rules.end()) return false;
    const Transition& transition = rule->second;
    if (transition.add) {
        auto& value = counters_.at(transition.add->counter);
        const auto amount = transition.add->amount;
        if ((amount > 0 && value > std::numeric_limits<std::int64_t>::max() - amount) ||
            (amount < 0 && value < std::numeric_limits<std::int64_t>::min() - amount))
            throw std::overflow_error("counter '" + transition.add->counter + "' overflow");
        value += amount;
    }
    current_ = transition.target;
    return true;
}
} // namespace forge::game
