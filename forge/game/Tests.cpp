#include "forge/game/Game.hpp"
#include "forge/LanguageError.hpp"
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>

using namespace forge::game;

namespace {
const std::string dojo = R"(
game training {
    // World and input declarations can follow the rules.
    state waiting {
        status "Guard at the mark"
        on mark -> posed
    }
    state posed { on guard -> done add points 1 }
    state done { status "Complete" }
    scene hall "room/dojo.scene"
    actor kenshi "cast/samurai.bin" at [-50cm, 0m, 1200mm]
    initial waiting
    zone mark at [0m, 0m, 1m] radius 75cm
    bind guard "g"
    counter points 0
}
)";

void check(bool value, const char* message) {
    if (!value) throw std::runtime_error(message);
}

template<class F>
void fails(F&& fn, const std::string& expected) {
    try {
        fn();
    } catch (const std::exception& error) {
        if (std::string(error.what()).find(expected) != std::string::npos) return;
        throw std::runtime_error("wanted '" + expected + "', got '" + error.what() + "'");
    }
    throw std::runtime_error("expected failure: " + expected);
}

std::string replace(std::string text, const std::string& from, const std::string& to) {
    auto pos = text.find(from);
    check(pos != std::string::npos, "invalid fixture replacement");
    text.replace(pos, from.size(), to);
    return text;
}

void expectLocation(const std::string& source, const std::string& marker, const std::string& detail) {
    const auto position = source.find(marker);
    check(position != std::string::npos, "missing diagnostic marker");
    const auto line = size_t(1 + std::count(source.begin(), source.begin() + position, '\n'));
    const auto newline = source.rfind('\n', position);
    const auto column = newline == std::string::npos ? position + 1 : position - newline;
    try {
        compile(source, "marked.forge");
    } catch (const forge::LanguageError& error) {
        check(error.line == line && error.column == column, "wrong source coordinates");
        check(std::string(error.what()).find(detail) != std::string::npos, "wrong diagnostic");
        return;
    }
    throw std::runtime_error("expected positioned diagnostic");
}

void checkDojo(const Program& p) {
    check(p.scene.path == "room/dojo.scene" && p.actor.name == "kenshi", "asset resolution");
    check(p.actor.spawn == Position{-0.5, 0, 1.2}, "length conversion");
    check(p.zones.size() == 1 && p.zones.front().radius == 0.75, "zone conversion");
    Session s(p);
    check(!s.dispatch("guard") && !s.dispatch("unknown"), "premature or unknown events");
    check(s.dispatch("mark") && s.stateName() == "posed", "enter zone");
    check(s.dispatch(p.bindings.at("g")) && s.status() == "Complete", "bound input");
    check(!s.dispatch("guard") && s.counters().at("points") == 1, "duplicate scoring");
    s.reset();
    check(s.status() == "Guard at the mark" && s.counters().at("points") == 0, "session reset");
}

void run(const std::filesystem::path& dir) {
    auto p = compile(dojo, "dojo.forge");
    checkDojo(p);
    const auto pkg = dir / "training.fgame";
    const auto sourcePath = dir / "training.forge";
    std::ofstream(sourcePath) << dojo;
    compilePackage(sourcePath, pkg);
    checkDojo(loadProgram(pkg));
    const auto alias = dir / "linked.fgame";
    std::filesystem::create_hard_link(sourcePath, alias);
    for (const auto& dest : {sourcePath, alias})
        fails([&] { compilePackage(sourcePath, dest); }, "overwrite its source recipe");
    checkDojo(compileFile(sourcePath));
    auto collided = p;
    collided.scene.path = pkg.filename();
    fails([&] { writeProgram(collided, pkg); }, "conflicts with referenced resource");
    checkDojo(loadProgram(pkg));

    const std::string mount = R"(attachment lantern on RightHand {
        mesh "props/lantern.scene"
        offset [2cm, -5mm, 0m] rotate [90deg, 0rad, -45deg]
        pivot [0m, 0m, 1cm] curl thumb 0.6 curl little 1
        support LeftHand at [15mm, 0m, 0m] during [carry, examine]
    })";
    auto withMount = replace(dojo, "scene hall", mount + "\n    scene hall");
    writeProgram(compile(withMount), pkg);
    const auto loaded = loadProgram(pkg);
    const auto& lantern = loaded.actor.attachments.at("lantern");
    check(lantern.socket == "RightHand" && lantern.mesh == "props/lantern.scene" &&
          lantern.offset == Position{.02, -.005, 0} &&
          lantern.rotationDegrees == Position{90, 0, -45} && lantern.pivot == Position{0, 0, .01} &&
          lantern.curls.at("thumb") == .6 && lantern.curls.at("little") == 1, "attachment round trip");
    check(lantern.support && lantern.support->socket == "LeftHand" &&
          lantern.support->clips.contains("examine") && lantern.support->point == Position{.015, 0, 0},
          "secondary contact round trip");
    check(!lantern.support->holdPosition && !lantern.support->holdRotationDegrees && !lantern.support->baseClip,
          "older support contact has no actor-space override");
    const std::string support = "support LeftHand at [15mm, 0m, 0m] during [carry, examine]";
    const std::string holdAt = "holdAt [20cm, 1m, -250mm]";
    const std::string holdRotate = "holdRotate [-60deg, 0rad, 15deg]";
    const auto hold = replace(withMount, support, holdRotate + " holdBase idle " + support + " " + holdAt);
    writeProgram(compile(hold), pkg);
    auto held = loadProgram(pkg);
    const auto& pose = *held.actor.attachments.at("lantern").support;
    check(pose.holdPosition == Position{.2, 1., -.25} && pose.holdRotationDegrees == Position{-60, 0, 15}
          && pose.baseClip == "idle" && pose.clips == std::set<std::string>{"carry", "examine"},
          "actor-space hold and base clip round trip");
    auto noBase = compile(replace(hold, "holdBase idle", ""));
    check(!noBase.actor.attachments.at("lantern").support->baseClip, "hold base is optional");
    const std::string variant = "holdPose examine at [0m, 1.2m, -38cm] rotate [5deg, 0deg, 60deg] settle 3cm";
    const auto varied = replace(hold, holdAt, holdAt + " holdSettle 12mm " + variant);
    writeProgram(compile(varied), pkg);
    const auto controls = *loadProgram(pkg).actor.attachments.at("lantern").support;
    check(controls.poseFor("examine")->position == Position{0, 1.2, -.38} &&
          controls.poseFor("examine")->rotationDegrees[2] == 60 &&
          controls.poseFor("carry")->position == *controls.holdPosition && !controls.poseFor("walk") &&
          controls.poseFor("examine")->settleMeters == .03 && controls.poseFor("carry")->settleMeters == .012,
          "clip-specific hold with authored fallback");
    fails([&] { compile(replace(varied, "holdPose examine", "holdPose jump")); }, "outside the support list");
    expectLocation(replace(varied, "holdPose examine", "holdPose jump"), "jump at",
                   "outside the support list");
    expectLocation(replace(withMount, "support LeftHand", "support RightHand"), "RightHand at",
                   "support socket must differ");
    expectLocation(replace(varied, "settle 3cm", "settle -3cm"), "-3cm", "invalid settle");
    expectLocation(replace(varied, "holdSettle 12mm", "holdSettle -1m"), "-1m", "invalid holdSettle");
    fails([&] { compile(replace(varied, variant, variant + " " + variant)); }, "duplicate declaration");
    fails([&] { compile(replace(varied, "settle 3cm", "settle -3cm")); }, "invalid settle");
    fails([&] { compile(replace(varied, "holdSettle 12mm", "holdSettle -1m")); }, "invalid holdSettle");
    fails([&] { compile(replace(hold, holdAt, "")); }, "must be supplied together");
    fails([&] { compile(replace(hold, holdRotate, "")); }, "must be supplied together");
    fails([&] { compile(replace(hold, support, "")); }, "requires support");
    fails([&] { compile(replace(withMount, support, support + " holdBase idle")); }, "holdBase requires");
    fails([&] { compile(replace(hold, "20cm", "20deg")); }, "expected a length");
    fails([&] { compile(replace(hold, "-60deg", "-60cm")); }, "expected an angle");
    fails([&] { compile(replace(hold, holdAt, holdAt + " " + holdAt)); }, "duplicate declaration");
    held.actor.attachments.at("lantern").support->holdRotationDegrees.reset();
    fails([&] { writeProgram(held, pkg); }, "must be supplied together");
    std::ifstream validHoldPackage(pkg);
    std::string encodedPose{std::istreambuf_iterator<char>(validHoldPackage), {}};
    const auto malformedHoldPackage = dir / "unpaired-hold.fgame";
    std::ofstream(malformedHoldPackage) << replace(encodedPose, "hold_position_m", "unpaired_position");
    fails([&] { loadProgram(malformedHoldPackage); }, "must be supplied together");
    fails([&] { compile(replace(withMount, "support LeftHand", "support RightHand")); }, "differ");
    check(p.actor.attachments.empty(), "existing games have no implicit attachments");
    fails([&] { compile(replace(withMount, "90deg", "90mm")); }, "expected an angle");
    fails([&] { compile(replace(withMount, "props/lantern.scene", "../outside")); }, "package-relative");
    fails([&] { compile(replace(withMount, "little 1", "little 1.1")); }, "between 0 and 1");
    fails([&] { compile(replace(withMount, "little 1", "thumb 1")); }, "duplicate declaration");
    fails([&] { compile(replace(withMount, "little 1", "other 1")); }, "unknown finger");
    fails([&] { compile(replace(withMount, mount, mount + mount)); }, "duplicate declaration 'lantern'");

    // Changing a rule must change the package's behavior without changing the host.
    const auto harder = replace(dojo, "add points 1", "add points 3");
    writeProgram(compile(harder), pkg);
    Session changed(loadProgram(pkg));
    changed.dispatch("mark");
    changed.dispatch("guard");
    check(changed.counters().at("points") == 3, "recompiled language edit");

    // A non-3D host sends the goal event when every crate is on a marked tile.
    Session puzzle(compile(R"(
game crates {
    scene board "board.tiles"
    actor cursor "cursor.sprite" at [0m,0m,0m]
    bind step "right"
    event all_goals
    initial play
    counter moves 0
    state play { on step -> play add moves 1; on all_goals -> solved }
    state solved { status "Solved" }
}
)"));
    check(puzzle.dispatch("step") && puzzle.dispatch("step"), "turn based inputs");
    check(puzzle.dispatch("all_goals") && !puzzle.dispatch("step"), "puzzle end condition");
    check(puzzle.status() == "Solved" && puzzle.counters().at("moves") == 2, "puzzle result");

    auto malformed = [&](const char* before, const char* after, const char* message) {
        fails([&] { compile(replace(dojo, before, after), "dojo.forge"); }, message);
    };
    malformed("on mark", "on unknown", "dojo.forge:6:12: unknown event");
    malformed("-> posed", "-> missing", "unknown state 'missing'");
    malformed("add points 1", "add missing 1", "unknown counter 'missing'");
    malformed("on mark -> posed", "on mark -> posed; on mark -> done", "duplicate declaration 'mark'");
    malformed("75cm", "-1m", "radius must be positive");
    malformed("1200mm", "2s", "expected a length");
    malformed("[-50cm, 0m, 1200mm]", "[1m, 2m]", "expected ','");
    malformed("room/dojo.scene", "../old.scene", "package-relative");
    malformed("cast/samurai.bin", "/tmp/file", "package-relative");
    malformed("bind guard", "event guard bind guard", "duplicate declaration 'guard'");
    malformed("counter points 0", "counter points 9223372036854775808", "64-bit integer");
    malformed("initial waiting", "", "missing initial");
    malformed("status \"Complete\"", "unknown \"Complete\"", "unknown state statement");

    Session limit(compile(replace(dojo, "counter points 0", "counter points 9223372036854775807")));
    limit.dispatch("mark");
    fails([&] { limit.dispatch("guard"); }, "overflow");
    check(limit.stateName() == "posed" && limit.counters().at("points") == INT64_MAX, "overflow atomicity");

    auto invalid = p;
    invalid.initial = "no_such_state";
    fails([&] { writeProgram(invalid, pkg); }, "unknown initial state");
    check(loadProgram(pkg).states.at("posed").on.at("guard").add->amount == 3, "keep good package");
    std::ofstream(pkg) << "{\"schema\":\"forge.game/22\"}";
    fails([&] { loadProgram(pkg); }, "unsupported Forge game package version");
    std::ofstream(pkg) << "{";
    fails([&] { loadProgram(pkg); }, pkg.string());
}
} // namespace

int main() {
    namespace fs = std::filesystem;
    fs::path dir;
    std::random_device random;
    do {
        dir = fs::temp_directory_path() / ("forge-game-test-" + std::to_string(random()));
    } while (!fs::create_directory(dir));
    try {
        run(dir);
        fs::remove_all(dir);
        std::cout << "Forge game language contracts passed\n";
        return 0;
    } catch (const std::exception& error) {
        fs::remove_all(dir);
        std::cerr << error.what() << '\n';
        return 1;
    }
}
