#pragma once

#include <array>
#include <cstdint>
#include <filesystem>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <vector>

namespace forge::game {

using Position = std::array<double, 3>;
using Counters = std::map<std::string, std::int64_t>;

struct Resource {
    std::string name;
    std::filesystem::path path;
};
struct HoldPose {
    Position position{}, rotationDegrees{};
    std::optional<double> settleMeters;
};
struct SupportContact {
    std::string socket;
    Position point{};
    std::set<std::string> clips;
    std::optional<Position> holdPosition;
    std::optional<Position> holdRotationDegrees;
    std::optional<std::string> baseClip;
    std::map<std::string, HoldPose> poses;
    double settleMeters{};
    std::optional<HoldPose> poseFor(const std::string& clip) const {
        if (!clips.contains(clip)) return std::nullopt;
        if (auto p = poses.find(clip); p != poses.end()) {
            auto result = p->second;
            if (!result.settleMeters) result.settleMeters = settleMeters;
            return result;
        }
        if (holdPosition && holdRotationDegrees) return HoldPose{*holdPosition, *holdRotationDegrees, settleMeters};
        return std::nullopt;
    }
};
struct Attachment {
    std::string socket;
    std::filesystem::path mesh;
    Position offset{};
    std::array<double, 3> rotationDegrees{};
    Position pivot{};
    std::map<std::string, double> curls;
    std::optional<SupportContact> support;
};
struct Actor : Resource {
    Position spawn{};
    std::map<std::string, Attachment> attachments;
};
struct Zone {
    std::string name;
    Position center{};
    double radius{};
};
struct Addition {
    std::string counter;
    std::int64_t amount{};
};
struct Transition {
    std::string target;
    std::optional<Addition> add;
};
struct State {
    std::string status;
    std::map<std::string, Transition> on;
};
struct Program {
    std::string name;
    Resource scene;
    Actor actor;
    std::vector<Zone> zones;
    std::set<std::string> events;
    std::map<std::string, std::string> bindings;
    Counters counters;
    std::string initial;
    std::map<std::string, State> states;
};

Program compile(const std::string& source, const std::string& filename = "<input>");
Program compileFile(const std::filesystem::path& path);
Program compilePackage(const std::filesystem::path& source, const std::filesystem::path& output);
void writeProgram(const Program& program, const std::filesystem::path& path);
Program loadProgram(const std::filesystem::path& path);

class Session {
  public:
    explicit Session(Program program);
    void reset();
    bool dispatch(const std::string& event);
    const std::string& stateName() const { return current_; }
    const std::string& status() const { return program_.states.at(current_).status; }
    const Counters& counters() const { return counters_; }
    const Program& program() const { return program_; }

  private:
    Program program_;
    std::string current_;
    Counters counters_;
};

} // namespace forge::game
