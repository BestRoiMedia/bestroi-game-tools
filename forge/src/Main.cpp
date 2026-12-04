#include "forge/Bundle.hpp"
#include "forge/AnimationExport.hpp"
#include "forge/Core.hpp"
#include "forge/DojoAdapter.hpp"
#include "forge/DirectoryLock.hpp"
#include "forge/GLB.hpp"
#include "forge/game/Game.hpp"
#include "forge/Language.hpp"
#include "forge/Materials.hpp"
#include "forge/Provider.hpp"
#include "forge/Recipe.hpp"
#include "forge/Registry.hpp"
#include "forge/Retarget.hpp"
#include "forge/Rigging.hpp"
#include "forge/SheetReconstruct.hpp"
#include "forge/UV.hpp"
#ifdef FORGE_ANATOMY
#include "forge/anatomy/AnatomyCLI.hpp"
#endif
#ifdef FORGE_PREVIEW
#include "Land.hpp"
#include "forge/Atmosphere.hpp"
#include "forge/Baker.hpp"
#include "forge/FrameCompare.hpp"
#include "forge/Preview.hpp"
#endif
#ifdef FORGE_VIDEO
#include "forge/Video.hpp"
#endif
#include <chrono>
#include <charconv>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <nlohmann/json.hpp>
#include <optional>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdexcept>
#include <sys/wait.h>
#include <unistd.h>
extern char** environ;
using J = nlohmann::json;
namespace fs = std::filesystem;
#ifndef FORGE_SOURCE_DIR
#define FORGE_SOURCE_DIR "."
#endif

static forge::Vec3 vector(const J& a) {
    if (!a.is_array() || a.size() != 3) {
        throw std::invalid_argument("expected vector of three numbers");
    }
    return {a[0].get<double>(), a[1].get<double>(), a[2].get<double>()};
}

static J metrics(const forge::Mesh& mesh) {
    auto s = forge::inspect(mesh);
    return {{"watertight", s.watertight},
            {"volume_m3", s.volume},
            {"surface_area_m2", s.surfaceArea},
            {"vertices", s.vertices},
            {"triangles", s.triangles},
            {"components", s.components},
            {"bounds_m",
             {{s.minimum.x, s.minimum.y, s.minimum.z}, {s.maximum.x, s.maximum.y, s.maximum.z}}}};
}

struct SessionMesh {
    forge::Mesh mesh;
    J measurements;
};

static std::string validateIdString(const std::string& v) {
    constexpr char allowed[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-";
    if (v.empty() || v.size() > 80 || v == "." || v == ".." ||
        v.find_first_not_of(allowed) != std::string::npos) {
        throw std::invalid_argument(
            "id must be 1-80 letters, numbers, underscores, dots or hyphens");
    }
    return v;
}

static std::string id(const J& request) { return validateIdString(request.at("id")); }

static J load(const fs::path& p) {
    std::ifstream in(p);
    if (!in) {
        throw std::runtime_error("cannot read " + p.string());
    }
    return J::parse(in);
}

static void save(const fs::path& p, const J& value) {
    if (p.has_parent_path()) {
        fs::create_directories(p.parent_path());
    }
    auto tmp = p;
    tmp += ".pending";
    std::ofstream out(tmp);
    out << value.dump(2) << '\n';
    out.close();
    if (!out) {
        throw std::runtime_error("cannot save manifest");
    }
    fs::rename(tmp, p);
}

static std::map<std::string, std::string> extractOverrides(const J& q) {
    std::map<std::string, std::string> ov;
    if (q.contains("params")) {
        if (!q.at("params").is_object())
            throw std::invalid_argument("params must be an object of parameter names and values");
        for (auto& [k, v] : q["params"].items()) {
            ov[k] = v.is_string() ? v.get<std::string>() : v.dump();
        }
    }
    if (q.contains("variant")) {
        ov["state"] = J(q.at("variant").get<std::string>()).dump();
    }
    return ov;
}

static J explainRecipe(const J& request) {
    std::string path = request.at("recipe");
    std::ifstream file(path);
    if (!file) {
        throw std::runtime_error("cannot open source");
    }
    std::string source((std::istreambuf_iterator<char>(file)), {});
    return forge::compileForge(source, path, extractOverrides(request));
}

static std::vector<J::json_pointer> responseFields(const J& fields) {
    if (!fields.is_array()) {
        throw std::invalid_argument("fields must be an array of JSON Pointer strings");
    }
    std::vector<J::json_pointer> pointers;
    for (const auto& field : fields) {
        pointers.emplace_back(field.get<std::string>());
    }
    return pointers;
}

static J selectedResponse(const J& response, const std::vector<J::json_pointer>& pointers) {
    J fields = J::object();
    for (const auto& pointer : pointers) {
        try {
            const auto& value = response.at(pointer);
            fields[pointer.to_string()] = value;
        } catch (const J::out_of_range&) {
            // The path is absent in this command's report.
        } catch (const J::parse_error&) {
            // A valid pointer token can still be an invalid index for this array.
        }
    }
    return {{"ok", true}, {"fields", std::move(fields)}};
}

static J process(const std::vector<std::string>& argv, int timeout = 600) {
    if (argv.empty()) {
        throw std::invalid_argument("empty process request");
    }
    int fd[2];
    if (pipe(fd)) {
        throw std::runtime_error("pipe failed");
    }
    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_init(&actions);
    posix_spawn_file_actions_adddup2(&actions, fd[1], STDOUT_FILENO);
    posix_spawn_file_actions_addclose(&actions, fd[0]);
    posix_spawn_file_actions_addclose(&actions, fd[1]);
    std::vector<char*> args;
    for (auto& s : argv) {
        args.push_back(const_cast<char*>(s.c_str()));
    }
    args.push_back(nullptr);
    pid_t pid{};
    int error = posix_spawnp(&pid, args[0], &actions, nullptr, args.data(), environ);
    posix_spawn_file_actions_destroy(&actions);
    close(fd[1]);
    if (error) {
        close(fd[0]);
        throw std::runtime_error("cannot launch process");
    }
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(timeout);
    std::string output;
    int status = 0;
    bool exited = false, closed = false;
    while (!exited || !closed) {
        if (std::chrono::steady_clock::now() > deadline) {
            kill(pid, SIGTERM);
            for (int w = 0; w < 10; w++) {
                if (waitpid(pid, &status, WNOHANG) == pid) {
                    exited = true;
                    break;
                }
                usleep(20000);
            }
            if (!exited) {
                kill(pid, SIGKILL);
                waitpid(pid, &status, 0);
            }
            close(fd[0]);
            throw std::runtime_error(
                "stage timed out; inspect its dispatch record before retrying a paid stage");
        }
        pollfd pfd{fd[0], POLLIN | POLLHUP, 0};
        if (!closed && poll(&pfd, 1, 50) > 0) {
            char buffer[8192];
            ssize_t n = read(fd[0], buffer, sizeof(buffer));
            if (n <= 0) {
                closed = true;
            } else if (output.size() < 4 * 1024 * 1024) {
                output.append(buffer, size_t(n));
            }
        }
        if (!exited) {
            pid_t wp = waitpid(pid, &status, WNOHANG);
            if (wp == pid || wp < 0) {
                exited = true;
            }
        }
    }
    close(fd[0]);
    J result = {{"exit_code", WIFEXITED(status) ? WEXITSTATUS(status) : -1}, {"stdout", output}};
    try {
        result["result"] = J::parse(output);
    } catch (...) {
        auto end = output.find_last_not_of("\r\n ");
        if (end != std::string::npos) {
            auto line = output.rfind('\n', end);
            try {
                result["result"] =
                    J::parse(output.substr(line == std::string::npos ? 0 : line + 1,
                                           end - (line == std::string::npos ? 0 : line + 1) + 1));
            } catch (...) {
            }
        }
    }
    return result;
}

static J glb(const fs::path& path) {
    std::ifstream in(path, std::ios::binary);
    uint32_t header[5]{};
    in.read(reinterpret_cast<char*>(header), 20);
    if (!in || header[0] != 0x46546c67 || header[1] != 2 || header[3] > 64 * 1024 * 1024 ||
        header[4] != 0x4e4f534a) {
        throw std::invalid_argument("expected GLB 2.0 with bounded JSON chunk");
    }
    std::string body(header[3], ' ');
    in.read(body.data(), body.size());
    J root = J::parse(body);
    J clips = J::array(), bones = J::array();
    for (auto& a : root.value("animations", J::array())) {
        clips.push_back(
            {{"name", a.value("name", "")}, {"channels", a.value("channels", J::array()).size()}});
    }
    for (auto& skin : root.value("skins", J::array())) {
        for (auto& bone : skin.value("joints", J::array())) {
            auto i = bone.get<size_t>();
            bones.push_back(root.at("nodes").at(i).value("name", std::to_string(i)));
        }
    }
    return {{"path", fs::absolute(path).string()},
            {"bytes", fs::file_size(path)},
            {"meshes", root.value("meshes", J::array()).size()},
            {"materials", root.value("materials", J::array()).size()},
            {"skins", root.value("skins", J::array()).size()},
            {"bones", bones},
            {"animations", clips}};
}

static fs::path nextTake(fs::path path) {
    if (!fs::exists(path)) {
        return path;
    }
    for (int i = 2; i < 10000; i++) {
        auto candidate = path.parent_path() / (path.stem().string() + "-" + std::to_string(i) +
                                               path.extension().string());
        if (!fs::exists(candidate)) {
            return candidate;
        }
    }
    throw std::runtime_error("too many saved preview takes");
}

static int integerArgument(const std::string& value, const std::string& option) {
    int parsed;
    const char* first = value.data();
    const char* end = first + value.size();
    if (first != end && *first == '+' && first + 1 != end && first[1] >= '0' && first[1] <= '9') ++first;
    auto result = std::from_chars(first, end, parsed);
    if (result.ec != std::errc{} || result.ptr != end)
        throw std::invalid_argument(option + " requires an integer");
    return parsed;
}

static double finiteArgument(const std::string& value, const std::string& option) {
    const auto error = option + " requires a finite number";
    size_t used = 0;
    double number;
    try {
        number = std::stod(value, &used);
    } catch (const std::logic_error&) {
        throw std::invalid_argument(error);
    }
    if (used != value.size() || !std::isfinite(number)) throw std::invalid_argument(error);
    return number;
}

static uint32_t requestedBakeResolution(const J& value) {
    // Preserve the accepted atlas range. The native texture baker fits it to 128–4096.
    if (!value.is_number_integer() || value < 0 || value > 8192 || (value > 0 && value < 64))
        throw std::invalid_argument("bake resolution must be 0 (automatic) or an integer from 64 to 8192");
    return value.get<uint32_t>();
}

static J runBundleFull(const J& q) {
    std::string source = q.at("recipe");
    fs::path out = q.value(
        "out",
        (fs::absolute(source).parent_path() / "forge-bundle" / fs::path(source).stem()).string());
    bool buildVariants = q.value("all_variants", true);
    uint32_t requestedRes = requestedBakeResolution(q.value("bake_resolution", J(0)));
    auto [manifest, baseResult] = forge::exportBundleWithBase(
        source, out.string(), q.value("cache_directory", ""), buildVariants, extractOverrides(q));
#ifdef FORGE_PREVIEW
    manifest["impostor"] = forge::renderImpostorAtlas(baseResult, (out / "impostor").string());
    std::vector<forge::Mesh> mergedParts;
    const forge::SourceTexturedMesh* reprojPtr = nullptr;
    for (const auto& outName : baseResult.outputs) {
        const auto& outAsset = baseResult.assets.at(outName);
        mergedParts.push_back(outAsset.mesh);
        if (!reprojPtr && outAsset.reprojectSource && outAsset.reprojectSource->hasTexture()) {
            reprojPtr = outAsset.reprojectSource.get();
        }
    }
    forge::Mesh merged = forge::combineDisjointMeshes(mergedParts);
    std::map<std::string, forge::LayeredMaterialDef> customMats;
    if (baseResult.recipe.contains("materials") && baseResult.recipe["materials"].is_object()) {
        for (auto& [mName, mJson] : baseResult.recipe["materials"].items()) {
            customMats[mName] = forge::layeredMaterialFromJSON(mJson);
        }
    }
    double texelDensity = 512.0;
    if (baseResult.report.contains("style_lint") &&
        baseResult.report["style_lint"].contains("texel_density_target_px_per_m")) {
        texelDensity =
            baseResult.report["style_lint"]["texel_density_target_px_per_m"].get<double>();
    }
    uint32_t bakeRes = forge::effectiveBakeResolution(merged, requestedRes, texelDensity);
    auto unwrapped = forge::unwrapMeshUV(merged, bakeRes, 6);
    auto baked = forge::bakeRaytracedPBR(unwrapped, merged, (out / "textures").string(),
                                         requestedRes, 48,
                                         customMats, reprojPtr, texelDensity);
    fs::path pbrGlb = out / "baked_pbr.glb";
    forge::writeBakedPBRGLB(unwrapped, baked.baseColorPNG, baked.normalPNG, baked.ormPNG,
                            pbrGlb.string(), true, baked.emissivePNG);
    manifest["pbr_bake"] = baked.report;
    manifest["pbr_bake"]["baked_glb"] = pbrGlb.string();
    save(out / "bundle.json", manifest);
#endif
    return manifest;
}

static double wristLimitArgument(const std::string& argument) {
    size_t used = 0;
    double value = std::stod(argument, &used);
    if (used != argument.size() || !std::isfinite(value) || value <= 0 || value > 180)
        throw std::invalid_argument(
            "max wrist bend must be greater than 0 and at most 180 degrees");
    return value;
}

static J runRetargetCLI(const std::string& targetPath, const std::string& sourcePath,
                        const std::string& outGlbPath, const std::string& clipName, bool lockFeet,
                        double wristLimit) {
    auto targetRig = forge::loadRiggedGLB(targetPath);
    forge::RetargetOptions opts;
    opts.clipName = clipName;
    opts.lockFeet = lockFeet;
    opts.maxWristBendDeg = wristLimit;
    auto ret = forge::retargetAnimation(targetRig, sourcePath, opts);
    J publication = forge::publishRetargetGLB(targetPath, sourcePath, ret, outGlbPath);
    return {{"schema", "forge.retarget/1"},
            {"target_glb", fs::absolute(targetPath).string()},
            {"source_glb", fs::absolute(sourcePath).string()},
            {"output_glb", fs::absolute(outGlbPath).string()},
            {"clip", publication.at("clip")},
            {"animation_export", publication},
            {"ok", publication.at("published")},
            {"duration_seconds", ret.clip.durationSeconds},
            {"frames", ret.clip.frames.size()},
            {"quality",
             {{"mapped_humanoid_bones", ret.quality.mappedHumanoidBones},
              {"mapped_joints", ret.quality.mappedJoints},
              {"max_foot_skate_m", ret.quality.maxFootSkateM},
              {"max_floor_penetration_m", ret.quality.maxFloorPenetrationM},
              {"max_angular_jump_deg", ret.quality.maxAngularJumpDeg},
              {"max_grip_error_m", ret.quality.maxGripErrorM},
              {"wrist_bend", ret.quality.wristBend},
              {"valid", ret.quality.valid},
              {"hint", ret.quality.hint}}}};
}

static J runDiffCommand(const std::string& fileA, const std::string& fileB,
                        const std::string& outDir, const std::string& cacheDir = "") {
    auto before = forge::buildRecipe(fileA, cacheDir);
    auto after = forge::buildRecipe(fileB, cacheDir);
#ifdef FORGE_PREVIEW
    if (!outDir.empty()) {
        return forge::diffVisual(before, after, outDir);
    }
#endif
    J rep = forge::diffRecipes(before, after);
    if (!outDir.empty()) {
        save(fs::absolute(outDir) / "diff.json", rep);
    }
    return rep;
}

static J runRegistryAdd(const std::string& recipePath, const std::string& registryDir) {
    fs::path regDir =
        registryDir.empty() ? fs::current_path() / ".forge-registry" : fs::absolute(registryDir);
    auto built = forge::buildRecipe(recipePath);
#ifdef FORGE_PREVIEW
    if (!built.report.value("spatial_pass", true))
        throw std::runtime_error("cannot register asset failing spatial assertions: " + recipePath);
    // Check the existing format before changing its previews. Upsert rechecks under the writer lock.
    forge::validateRegistry(regDir.string());
    std::string assetName = built.recipe.value("asset", fs::path(recipePath).stem().string());
    fs::path thumbDir = regDir / "thumbnails" / assetName;
    fs::create_directories(thumbDir);
    forge::DirectoryLock thumbnailLock(thumbDir);
    forge::inspectVisual(built, thumbDir.string(), {"clay"});
    return forge::indexAssetInRegistry(built, recipePath, regDir.string(),
                                       (thumbDir / "clay_three_quarter.png").string());
#else
    return forge::indexAssetInRegistry(built, recipePath, regDir.string(), "");
#endif
}

static J runRecipe(const J& q) {
    std::string source = q.at("recipe");
    auto overrides = extractOverrides(q);
    auto result = forge::buildRecipe(source, q.value("cache_directory", ""), {}, overrides, false);
    fs::path out = q.value(
        "out",
        (fs::absolute(source).parent_path() / "forge-output" / fs::path(source).stem()).string());
    forge::exportRecipe(result, out.string());
    J report = result.report;
    report["output_directory"] = fs::absolute(out).string();
    report["execution"] = J::array();
#ifdef FORGE_PREVIEW
    for (auto& action : result.recipe.value("actions", J::array())) {
        if (action.at("kind") == "inspect") {
            auto modes = action.value("modes", std::vector<std::string>{});
            report["execution"].push_back(
                forge::inspectVisual(result, nextTake(out / "inspection").string(), modes));
        } else if (action.at("kind") == "capture") {
            std::string mode = action.at("mode");
            int fps = action.value("fps", 30);
            double duration = action.value("duration", 3.0);
            bool loopClip = action.value("loop", false);
            if (!std::isfinite(duration) || duration <= 0 || duration > 120 || fps < 1 ||
                fps > 120) {
                throw std::invalid_argument("capture needs duration 0-120s and fps 1-120");
            }
            int frames = int(std::round(duration * fps));
            std::function<forge::RecipeResult(double)> sample;
            if (mode == "animation") {
                if (result.report.at("animated_outputs").empty()) {
                    throw std::invalid_argument("animation capture requires a shown output driven "
                                                "by an animated clip, gait, secondary_motion or bio_entity");
                }
                std::string cacheDir = q.value("cache_directory", "");
                sample = [source, cacheDir, overrides, loopClip](double t) {
                    return forge::buildRecipe(source, cacheDir, t, overrides, loopClip);
                };
            }
            report["execution"].push_back(forge::capturePreview(
                result, nextTake(out / (mode + ".mp4")).string(), frames, fps, mode, sample));
        }
    }
#else
    if (!result.recipe.value("actions", J::array()).empty()) {
        throw std::runtime_error("native GPU preview requires the Mac build");
    }
#endif
    save(out / "run.json", report);
    return report;
}

static J buildGame(const fs::path& source, const fs::path& output) {
    const auto program = forge::game::compilePackage(source, output);
    return {{"ok", true}, {"game", program.name}, {"output", output.string()}};
}

static int cli(int argc, char** argv) {
    if (argc == 2 && (std::string(argv[1]) == "--help" || std::string(argv[1]) == "--version")) {
        std::cout << J({{"language", "forge/0.8"},
                        {"implementation", "native C++20, Jolt Physics, meshoptimizer and Metal"},
                        {"commands",
                         {
#ifdef FORGE_PREVIEW
                          "reconstruct TURNAROUND.jpg [--details DETAILS.jpg] [--height M] "
                          "[--res N] [--out DIR]",
                          "land inspect|check|locate|capture|bundle FILE.forge [options]",
                          "compare-frames BEFORE.png AFTER.png [--region X Y W H] [--threshold 0-255] [--max-changed-fraction 0-1] [--out OVERLAY.png]",
                          "rebake INPUT.glb [--out OUT.glb] [--res N]",
#ifdef FORGE_ANATOMY
                          "anatomy parse-registry|audit-coverage|run|diff [options]",
#endif
#endif
                          "game build FILE.forge --out GAME.json",
                          "motion-check MODEL.glb --clip NAME [--max-wrist-bend DEG]",
                          "retarget TARGET.glb SOURCE.glb [--out OUT.glb] [--clip NAME]",
                          "check FILE.forge [--param K=V] [--variant NAME]",
                          "build FILE.forge [--out DIR] [--param K=V] [--variant NAME]",
                          "run FILE.forge [--out DIR] [--param K=V] [--variant NAME]",
                          "bundle FILE.forge [--out DIR] [--no-variants]",
                          "diff BEFORE.forge AFTER.forge [--out DIR]",
                          "registry add FILE.forge [--registry DIR]",
                          "registry query [--role R] [--style S] [--tag T] [--socket SK] "
                          "[--max-tris N] [--registry DIR]",
                          "explain FILE.forge"}},
                        {"reference", std::string(FORGE_SOURCE_DIR) + "/LANGUAGE.md"},
                        {"transport", "JSON lines when called without arguments"}})
                         .dump(2)
                  << std::endl;
        return 0;
    }

    std::string command = argv[1];
#ifdef FORGE_PREVIEW
    if (command == "compare-frames") {
        if (argc < 4) throw std::invalid_argument("compare-frames requires two PNG paths");
        J request = {{"before", argv[2]}, {"after", argv[3]}};
        for (int i = 4; i < argc; ++i) {
            const std::string flag = argv[i];
            if (flag == "--region" && i + 4 < argc) {
                J region = J::array();
                for (int j = 0; j < 4; ++j) region.push_back(J::parse(argv[++i]));
                request["region"] = std::move(region);
            } else if (flag == "--out" && i + 1 < argc) {
                request["out"] = argv[++i];
            } else if ((flag == "--threshold" || flag == "--max-changed-fraction") && i + 1 < argc) {
                request[flag == "--threshold" ? "threshold" : "max_changed_fraction"] = J::parse(argv[++i]);
            } else {
                throw std::invalid_argument("unknown or incomplete compare-frames option: " + flag);
            }
        }
        const auto result = forge::compareFrames(request);
        std::cout << result.dump(2) << std::endl;
        return result.at("ok").get<bool>() ? 0 : 2;
    }
    if (command == "land")
        return forge::land::runLand(argc - 2, argv + 2);
#endif
    if (command == "game") {
        if (argc != 6 || std::string(argv[2]) != "build" || std::string(argv[4]) != "--out") {
            throw std::invalid_argument("Usage: forge game build FILE.forge --out GAME.json");
        }
        std::cout << buildGame(argv[3], argv[5]).dump(2) << '\n';
        return 0;
    }
    if (command == "registry") {
        if (argc < 3) {
            throw std::invalid_argument("Usage: forge registry add|query ...");
        }
        std::string sub = argv[2];
        if (sub == "add") {
            if (argc < 4) {
                throw std::invalid_argument(
                    "Usage: forge registry add FILE.forge [--registry DIR]");
            }
            std::string file = argv[3], regDir;
            for (int i = 4; i < argc; i++) {
                if (std::string(argv[i]) == "--registry" && i + 1 < argc) {
                    regDir = argv[++i];
                } else {
                    throw std::invalid_argument(std::string("unknown option: ") + argv[i]);
                }
            }
            J res = runRegistryAdd(file, regDir);
            res["ok"] = true;
            std::cout << res.dump(2) << std::endl;
            return 0;
        }
        if (sub == "query" || sub == "list") {
            forge::RegistryQuery q;
            std::string regDir;
            for (int i = 3; i < argc; i++) {
                std::string flag = argv[i];
                if (flag == "--registry" && i + 1 < argc) {
                    regDir = argv[++i];
                } else if (flag == "--role" && i + 1 < argc) {
                    q.role = argv[++i];
                } else if (flag == "--style" && i + 1 < argc) {
                    q.style = argv[++i];
                } else if (flag == "--tag" && i + 1 < argc) {
                    q.tag = argv[++i];
                } else if (flag == "--socket" && i + 1 < argc) {
                    q.socket = argv[++i];
                } else if (flag == "--text" && i + 1 < argc) {
                    q.text = argv[++i];
                } else if (flag == "--max-tris" && i + 1 < argc) {
                    q.maxTriangles = size_t(std::stoull(argv[++i]));
                } else {
                    throw std::invalid_argument("unknown registry query option: " + flag);
                }
            }
            J res = forge::queryRegistry(regDir, q);
            res["ok"] = true;
            std::cout << res.dump(2) << std::endl;
            return 0;
        }
        throw std::invalid_argument("unknown registry subcommand: " + sub);
    }

#ifdef FORGE_PREVIEW
    if (command == "reconstruct") {
        if (argc < 3) {
            throw std::invalid_argument(
                "Usage: forge reconstruct TURNAROUND.jpg [--details DETAILS.jpg] [--height 0.42] "
                "[--res 184] [--out DIR]");
        }
        forge::SheetReconstructOptions sopts;
        sopts.turnaroundSheetPath = fs::absolute(argv[2]).string();
        sopts.gridResolution = 184;
        fs::path outDir = fs::current_path() / "forge-output" / "reconstructed_sculpt";
        for (int i = 3; i < argc; i++) {
            std::string flag = argv[i];
            if (flag == "--details" && i + 1 < argc) {
                sopts.detailSheetPath = fs::absolute(argv[++i]).string();
            } else if (flag == "--height" && i + 1 < argc) {
                sopts.targetHeightM = finiteArgument(argv[++i], flag);
            } else if (flag == "--res" && i + 1 < argc) {
                sopts.gridResolution = integerArgument(argv[++i], flag);
            } else if (flag == "--relief" && i + 1 < argc) {
                sopts.reliefStrength = finiteArgument(argv[++i], flag);
            } else if (flag == "--no-pedestal") {
                sopts.keepPedestal = false;
            } else if (flag == "--out" && i + 1 < argc) {
                outDir = fs::absolute(argv[++i]);
            } else {
                throw std::invalid_argument("unknown reconstruct option: " + flag);
            }
        }
        auto sr = forge::reconstructFromReferenceSheets(sopts);
        fs::create_directories(outDir);
        sr.asset.sheetReport = std::make_shared<forge::SheetFidelityReport>(sr.report);
        sr.asset.sheetTurnaroundPath = sopts.turnaroundSheetPath;
        sr.asset.sheetDetailPath = sopts.detailSheetPath;

        fs::path objPath = outDir / "sculpt.obj";
        fs::path glbPath = outDir / "sculpt.glb";
        forge::writeOBJ(sr.asset.mesh, objPath.string(), true);
        forge::writeMeshGLB(sr.asset.mesh, glbPath.string(), true);

        forge::RecipeResult tmpScene;
        tmpScene.outputs = {"sculpt"};
        tmpScene.assets["sculpt"] = std::move(sr.asset);
        auto cmp = forge::renderSheetCompareSuite(tmpScene, outDir.string());
        J rep = {{"schema", "forge.reconstruct/1"},
                 {"ok", sr.report.valid},
                 {"output_directory", outDir.string()},
                 {"obj", objPath.string()},
                 {"glb", glbPath.string()},
                 {"fidelity", forge::sheetFidelityToJSON(sr.report)},
                 {"comparison", cmp}};
        save(outDir / "reconstruct.json", rep);
        std::cout << rep.dump(2) << std::endl;
        return sr.report.valid ? 0 : 2;
    }

#ifdef FORGE_ANATOMY
    if (command == "anatomy" || command == "fana") {
        std::vector<std::string> subArgs;
        for (int i = 2; i < argc; i++) {
            subArgs.emplace_back(argv[i]);
        }
        J rep = forge::anatomy::runAnatomyCLICommand(subArgs);
        std::cout << rep.dump(2) << std::endl;
        return rep.value("ok", true) ? 0 : 2;
    }
#endif

    if (command == "rebake") {
        if (argc < 3) {
            throw std::invalid_argument("Usage: forge rebake INPUT.glb [--out OUT.glb] [--res N]");
        }
        std::string inGlb = argv[2], outGlb;
        uint32_t res = 0;
        for (int i = 3; i < argc; i++) {
            std::string flag = argv[i];
            if (flag == "--out" && i + 1 < argc) {
                outGlb = argv[++i];
            } else if (flag == "--res" && i + 1 < argc) {
                res = requestedBakeResolution(integerArgument(argv[++i], flag));
            } else {
                throw std::invalid_argument("unknown rebake option: " + flag);
            }
        }
        if (outGlb.empty()) {
            outGlb = (fs::absolute(inGlb).parent_path() /
                      (fs::path(inGlb).stem().string() + "_rebaked.glb"))
                         .string();
        }
        if (fs::exists(outGlb) && fs::exists(inGlb) && fs::equivalent(outGlb, inGlb))
            throw std::invalid_argument("rebake output must be separate from the source GLB");
        auto imported = forge::importGLB(inGlb, "", 0, false, true);
        uint32_t targetRes = forge::effectiveBakeResolution(imported.mesh, res, 512.0);
        auto unwrapped = forge::unwrapMeshUV(imported.mesh, targetRes, 6);
        auto baked =
            forge::bakeRaytracedPBR(unwrapped, imported.mesh, "", res, 48, {},
                                    imported.reprojectSource.get(), 512.0);
        forge::writeBakedPBRGLB(unwrapped, baked.baseColorPNG, baked.normalPNG, baked.ormPNG,
                                outGlb, true, baked.emissivePNG);
        J rep = baked.report;
        rep["source_glb"] = fs::absolute(inGlb).string();
        rep["output_glb"] = fs::absolute(outGlb).string();
        rep["ok"] = true;
        std::cout << rep.dump(2) << std::endl;
        return 0;
    }
#endif

    if (command == "motion-check") {
        if ((argc != 5 && argc != 7) || std::string(argv[3]) != "--clip" ||
            (argc == 7 && std::string(argv[5]) != "--max-wrist-bend"))
            throw std::invalid_argument(
                "Usage: forge motion-check MODEL.glb --clip NAME [--max-wrist-bend DEG]");
        double limit =
            argc == 7 ? wristLimitArgument(argv[6]) : forge::RetargetOptions{}.maxWristBendDeg;
        J report = forge::auditGLBMotion(argv[2], argv[4], limit);
        std::cout << report.dump(2) << std::endl;
        return report.at("valid").get<bool>() ? 0 : 2;
    }

    if (command == "retarget") {
        if (argc < 4) {
            throw std::invalid_argument(
                "Usage: forge retarget TARGET.glb SOURCE.glb [--out OUT.glb] [--clip NAME] "
                "[--no-lock-feet] [--max-wrist-bend DEG]");
        }
        std::string targetGlb = argv[2], sourceGlb = argv[3], outGlb, clipName;
        bool lockFeet = true;
        double wristLimit = forge::RetargetOptions{}.maxWristBendDeg;
        for (int i = 4; i < argc; i++) {
            std::string flag = argv[i];
            if (flag == "--out" && i + 1 < argc) {
                outGlb = argv[++i];
            } else if (flag == "--clip" && i + 1 < argc) {
                clipName = argv[++i];
            } else if (flag == "--max-wrist-bend" && i + 1 < argc) {
                wristLimit = wristLimitArgument(argv[++i]);
            } else if (flag == "--no-lock-feet") {
                lockFeet = false;
            } else {
                throw std::invalid_argument("unknown retarget option: " + flag);
            }
        }
        if (outGlb.empty()) {
            outGlb = (fs::absolute(targetGlb).parent_path() /
                      (fs::path(targetGlb).stem().string() + "_retargeted.glb"))
                         .string();
        }
        J res = runRetargetCLI(targetGlb, sourceGlb, outGlb, clipName, lockFeet, wristLimit);
        std::cout << res.dump(2) << std::endl;
        return res["ok"].get<bool>() ? 0 : 2;
    }

    if (command == "diff") {
        if (argc < 4) {
            throw std::invalid_argument(
                "Usage: forge diff BEFORE.forge AFTER.forge [--out DIRECTORY] [--cache DIRECTORY]");
        }
        std::string fileA = argv[2], fileB = argv[3], outDir, cacheDir;
        for (int i = 4; i < argc; i++) {
            std::string flag = argv[i];
            if (flag == "--out" && i + 1 < argc) {
                outDir = argv[++i];
            } else if (flag == "--cache" && i + 1 < argc) {
                cacheDir = argv[++i];
            } else {
                throw std::invalid_argument("unknown diff option: " + flag);
            }
        }
        if (outDir.empty()) {
            outDir = (fs::absolute(fileB).parent_path() / "forge-diff" /
                      (fs::path(fileA).stem().string() + "_vs_" + fs::path(fileB).stem().string()))
                         .string();
        }
        J res = runDiffCommand(fileA, fileB, outDir, cacheDir);
        res["ok"] = true;
        std::cout << res.dump(2) << std::endl;
        return 0;
    }

    if (argc < 3) {
        throw std::invalid_argument("Usage: forge check|build|run|bundle|explain FILE.forge [--out "
                                    "DIRECTORY] [--cache DIRECTORY]");
    }
    std::string file = argv[2];
    J request = {{"recipe", file}, {"params", J::object()}};
    for (int i = 3; i < argc; i++) {
        std::string flag = argv[i];
        if ((flag == "--out" || flag == "--cache") && i + 1 < argc) {
            request[flag == "--out" ? "out" : "cache_directory"] = argv[++i];
        } else if (flag == "--variant" && i + 1 < argc) {
            request["variant"] = argv[++i];
        } else if (flag == "--param" && i + 1 < argc) {
            std::string kv = argv[++i];
            auto eq = kv.find('=');
            if (eq == std::string::npos || eq == 0) {
                throw std::invalid_argument("--param expects KEY=VALUE");
            }
            request["params"][kv.substr(0, eq)] = kv.substr(eq + 1);
        } else if (flag == "--no-variants") {
            request["all_variants"] = false;
        } else {
            throw std::invalid_argument("unknown or incomplete option: " + flag);
        }
    }
    J response;
    if (command == "explain") {
        response = explainRecipe(request);
    } else if (command == "run") {
        response = runRecipe(request);
    } else if (command == "bundle") {
        response = runBundleFull(request);
    } else if (command == "build" || command == "check") {
        auto result = forge::buildRecipe(file, request.value("cache_directory", ""), {},
                                         extractOverrides(request), false);
        if (command == "build") {
            forge::exportRecipe(result,
                                request.value("out", (fs::absolute(file).parent_path() /
                                                      "forge-output" / fs::path(file).stem())
                                                         .string()));
        }
        response = result.report;
    } else {
        throw std::invalid_argument("unknown Forge command: " + command);
    }
    bool passed = response.value("spatial_pass", true);
    response["ok"] = passed;
    std::cout << response.dump(2) << std::endl;
    return passed ? 0 : 2;
}

int main(int argc, char** argv) {
    if (argc > 1) {
        try {
            return cli(argc, argv);
        } catch (const forge::LanguageError& e) {
            std::cout
                << J({{"ok", false}, {"error", e.what()}, {"line", e.line}, {"column", e.column}})
                       .dump()
                << std::endl;
            return 2;
        } catch (const std::exception& e) {
            std::cout << J({{"ok", false}, {"error", e.what()}}).dump() << std::endl;
            return 2;
        }
    }
    std::map<std::string, SessionMesh> meshes;
    std::string line;
    while (std::getline(std::cin, line)) {
        J response;
        std::optional<J> reqId;
        bool quit = false;
        try {
            if (line.size() > 4 * 1024 * 1024) {
                throw std::invalid_argument("request exceeds 4 MiB");
            }
            J q = J::parse(line);
            if (q.contains("request_id")) {
                reqId = q["request_id"];
            }
            std::string command = q.at("cmd");
            std::optional<std::vector<J::json_pointer>> fields;
            if (q.contains("fields")) {
                fields = responseFields(q.at("fields"));
            }
            if (command == "quit") {
                response = {{"ok", true}};
                quit = true;
            } else if (command == "explain") {
                response = explainRecipe(q);
            } else if (command == "run") {
                response = runRecipe(q);
            } else if (command == "game_build") {
                response = buildGame(q.at("recipe").get<std::string>(), q.at("out").get<std::string>());
            } else if (command == "bundle") {
                response = runBundleFull(q);
            } else if (command == "diff") {
                response = runDiffCommand(q.at("before"), q.at("after"), q.value("out", ""),
                                          q.value("cache_directory", ""));
            } else if (command == "motion_check") {
                response = forge::auditGLBMotion(
                    q.at("path"), q.at("clip"),
                    q.value("max_wrist_bend_deg", forge::RetargetOptions{}.maxWristBendDeg));
                response["ok"] = response.at("valid");
            } else if (command == "retarget") {
                response = runRetargetCLI(
                    q.at("target"), q.at("source"), q.at("out"), q.value("clip", ""),
                    q.value("lock_feet", true),
                    q.value("max_wrist_bend_deg", forge::RetargetOptions{}.maxWristBendDeg));
            } else if (command == "registry_add") {
                response = runRegistryAdd(q.at("recipe"), q.value("registry", ""));
            } else if (command == "registry_query") {
                forge::RegistryQuery rq;
                rq.role = q.value("role", "");
                rq.style = q.value("style", "");
                rq.tag = q.value("tag", "");
                rq.socket = q.value("socket", "");
                rq.text = q.value("text", "");
                rq.maxTriangles = q.value("max_triangles", size_t(0));
                response = forge::queryRegistry(q.value("registry", ""), rq);
            }
#ifdef FORGE_PREVIEW
            else if (command == "compare_frames") {
                response = forge::compareFrames(q);
            }
            else if (command == "inspect_visual") {
                auto result = forge::buildRecipe(q.at("recipe"), q.value("cache_directory", ""),
                                                 {}, extractOverrides(q), false);
                response = forge::inspectVisual(result, q.at("out"),
                                                q.value("modes", std::vector<std::string>{}));
            }
#endif
            else if (command == "hello") {
                response = {{"protocol", "forge/1"},
                            {"authoring_language", "forge/0.8"},
                            {"language", "C++20"},
                            {"units", "metres"},
                            {"commands", {"hello", "explain", "check", "build", "run", "bundle",
                                          "diff", "registry_add", "registry_query", "create",
                                          "inspect", "cut", "carve", "export", "assemble", "asset",
                                          "status", "annotate", "adopt_model", "probe_glb", "stage",
                                          "compile", "capture", "game_build", "motion_check", "retarget",
#ifdef FORGE_PREVIEW
                                          "inspect_visual", "compare_frames",
#endif
#ifdef FORGE_VIDEO
                                          "video_test",
#endif
                                          "quit"}},
                            {"response_fields",
                             "optional fields array of JSON Pointers on successful replies"},
                            {"video",
                             {{"exact_frame_times", true},
                              {"preview_codec", "H.264 MP4"},
                              {"master_codec", "ProRes 422 HQ MOV"},
                              {"renderer_adapter", true}}},
                            {"paid_requests_default", 0}};
            } else if (command == "build" || command == "check") {
                auto result = forge::buildRecipe(q.at("recipe"), q.value("cache_directory", ""), {},
                                                 extractOverrides(q), false);
                if (command == "build" && q.contains("out")) {
                    forge::exportRecipe(result, q.at("out"));
                }
                response = result.report;
            } else if (command == "create") {
                auto name = id(q);
                if (meshes.contains(name)) {
                    throw std::invalid_argument("asset id already exists");
                }
                auto dim = vector(q.at("dimensions"));
                auto m = forge::box(dim, q.value("bevel", 0.006));
                if (q.value("mortise", false)) {
                    m = forge::subtractBox(m, {dim.x * .38, dim.y * .11, dim.z * 1.2},
                                           {0, dim.y * .32, 0});
                }
                m = forge::painted(std::move(m), q.value("material", "unassigned"));
                response = metrics(m);
                meshes.emplace(name, SessionMesh{std::move(m), response});
                response["id"] = name;
            } else if (command == "inspect") {
                response = meshes.at(id(q)).measurements;
            } else if (command == "cut") {
                auto name = id(q);
                std::string a = validateIdString(q.at("outputs").at(0));
                std::string b = validateIdString(q.at("outputs").at(1));
                if (a == b || meshes.contains(a) || meshes.contains(b)) {
                    throw std::invalid_argument("cut outputs must be distinct new IDs");
                }
                const auto& source = meshes.at(name);
                auto [left, right] =
                    forge::split(source.mesh, vector(q.at("normal")), q.value("offset", 0.0));
                J lm = metrics(left), rm = metrics(right);
                meshes.emplace(a, SessionMesh{std::move(left), lm});
                meshes.emplace(b, SessionMesh{std::move(right), rm});
                response = {
                    {"source", name},
                    {"outputs", {{"id", a}, {"metrics", lm}}},
                    {"other", {{"id", b}, {"metrics", rm}}},
                    {"volume_conserved",
                     std::abs(lm["volume_m3"].get<double>() + rm["volume_m3"].get<double>() -
                              source.measurements.at("volume_m3").get<double>()) < 1e-6}};
            } else if (command == "carve") {
                auto name = id(q);
                auto& entry = meshes.at(name);
                auto result = forge::subtractBox(entry.mesh, vector(q.at("dimensions")),
                                                 vector(q.at("center")));
                response = metrics(result);
                entry = SessionMesh{std::move(result), response};
            } else if (command == "export") {
                auto name = id(q);
                std::string path = q.at("path"), format = q.value("format", "scene");
                if (format == "obj") {
                    forge::writeOBJ(meshes.at(name).mesh, path, q.value("replace", false));
                } else if (format == "scene") {
                    forge::writeDojoScene(meshes.at(name).mesh, path,
                                          vector(q.value("position", J::array({0, 1.9, 0}))),
                                          q.value("replace", false));
                } else {
                    throw std::invalid_argument("format must be obj or scene");
                }
                response = {{"path", fs::absolute(path).string()},
                            {"metrics", meshes.at(name).measurements}};
            } else if (command == "assemble") {
                std::vector<forge::ScenePart> parts;
                J named = J::array();
                for (const auto& item : q.at("parts")) {
                    std::string source = item.at("mesh");
                    parts.push_back({meshes.at(source).mesh, vector(item.at("position")),
                                     item.value("material", uint32_t(0)), item.value("root", true),
                                     item.value("supports", std::vector<int32_t>{})});
                    named.push_back({{"name", item.at("name")},
                                     {"mesh", source},
                                     {"position", item.at("position")},
                                     {"supports", parts.back().supports}});
                }
                std::string path = q.at("path");
                forge::writeDojoAssembly(parts, path, q.value("replace", false));
                save(path + ".json", {{"schema", "forge.assembly/1"}, {"parts", named}});
                response = {{"scene", fs::absolute(path).string()}, {"named_parts", named}};
            } else if (command == "asset") {
                auto name = id(q);
                fs::path image = q.at("reference"), workspace = q.at("workspace");
                if (!fs::is_regular_file(image)) {
                    throw std::invalid_argument("reference file not found");
                }
                auto manifest = fs::absolute(workspace) / ".forge" / name / "asset.json";
                fs::create_directories(manifest.parent_path());
                forge::DirectoryLock lock(manifest.parent_path());
                if (fs::exists(manifest)) {
                    throw std::invalid_argument("asset manifest already exists; reuse its path");
                }
                J record = {{"schema", "forge.asset/1"},
                            {"id", name},
                            {"role", q.value("role", "prop")},
                            {"reference", fs::absolute(image).string()},
                            {"prompt", q.value("prompt", "")},
                            {"target_height_m", q.value("target_height_m", 1.78)},
                            {"stages", J::object()},
                            {"validation", {{"visual_approval", false}, {"warnings", J::array()}}}};
                save(manifest, record);
                response = {
                    {"manifest", manifest.string()},
                    {"next_actions",
                     {"adopt an existing GLB or explicitly authorize one generation request",
                      "rig/animate characters; compile named pieces for worlds",
                      "capture in the native renderer and inspect frames before approval"}}};
            } else if (command == "status") {
                fs::path manifest = q.at("manifest");
                auto record = load(manifest);
                J next = J::array();
                auto stages = record.at("stages");
                bool hasSource = false;
                for (auto name : {"model", "rig", "animate"})
                    if (stages.contains(name) && !stages.at(name).value("path", "").empty())
                        hasSource = true;
                if (!stages.contains("model")) {
                    next.push_back("adopt_model or plan stage:model");
                } else if (!hasSource) {
                    next.push_back("check stage:model for its provider status and task report");
                } else if (record.at("role") == "character" && !stages.contains("rig")) {
                    next.push_back(
                        "inspect existing skeleton; use rig_check before a new rig request");
                }
                if (hasSource && !stages.contains("compile")) {
                    next.push_back("compile to normalize scale and preserve rig/materials/actions");
                }
                if (!record.value("validation", J::object()).value("visual_approval", false)) {
                    next.push_back(
                        "inspect native-engine stills and video; record defects with annotate");
                }
                response = {{"manifest", fs::absolute(manifest).string()},
                            {"asset", record},
                            {"next_actions", next}};
            } else if (command == "annotate") {
                fs::path manifest = q.at("manifest");
                forge::DirectoryLock lock(fs::absolute(manifest).parent_path());
                auto record = load(manifest);
                std::string note = q.at("note");
                if (note.empty() || note.size() > 8192) {
                    throw std::invalid_argument("review note must be 1-8192 characters");
                }
                if (!record["validation"].contains("reviews")) {
                    record["validation"]["reviews"] = J::array();
                }
                J review = {{"note", note},
                            {"evidence", q.value("evidence", std::vector<std::string>{})},
                            {"status", q.value("status", "needs_attention")}};
                record["validation"]["reviews"].push_back(review);
                record["validation"]["visual_approval"] = false;
                save(manifest, record);
                response = {{"manifest", manifest.string()}, {"review", review}};
            } else if (command == "probe_glb") {
                response = glb(q.at("path").get<std::string>());
            } else if (command == "adopt_model") {
                fs::path manifest = q.at("manifest"), source = q.at("path");
                forge::DirectoryLock lock(fs::absolute(manifest).parent_path());
                auto record = load(manifest);
                auto probe = glb(source);
                record["stages"]["model"] = {{"status", "adopted"},
                                             {"path", fs::absolute(source).string()},
                                             {"probe", probe}};
                if (q.contains("task_id")) {
                    record["stages"]["model"]["task_id"] = q.at("task_id");
                }
                save(manifest, record);
                response = {{"manifest", manifest.string()}, {"model", probe}};
            } else if (command == "stage") {
                response = forge::tripoStage(
                    q,
                    (fs::path(FORGE_SOURCE_DIR).parent_path().parent_path() / "api.env").string());
            } else if (command == "compile") {
                fs::path manifest = q.at("manifest");
                forge::DirectoryLock lock(fs::absolute(manifest).parent_path());
                auto record = load(manifest);
                fs::path source;
                for (auto name : {"animate", "rig", "model"}) {
                    if (record["stages"].contains(name) &&
                        record["stages"][name].contains("path")) {
                        source = record["stages"][name]["path"].get<std::string>();
                        break;
                    }
                }
                if (source.empty()) {
                    throw std::runtime_error("manifest has no model");
                }
                auto path = manifest.parent_path() / "compiled" / "prepared.glb";
                response = forge::prepareGLB(source.string(), path.string(),
                                             record.value("role", "") == "character"
                                                 ? record.value("target_height_m", 1.78)
                                                 : 0);
                record["stages"]["compile"] = {
                    {"status", "prepared"}, {"path", path.string()}, {"report", response}};
                save(manifest, record);
                save(path.parent_path() / "report.json", response);
            } else if (command == "capture") {
                std::string renderer = q.at("renderer"), output = q.at("path");
                int frames = q.value("frames", 180), fps = q.value("fps", 60);
                if (frames < 1 || frames > 36000 || fps < 1 || fps > 240) {
                    throw std::invalid_argument("invalid bounded capture range");
                }
                if (fs::exists(output)) {
                    throw std::invalid_argument("capture destination already exists");
                }
                std::vector<std::string> args{renderer};
                for (auto& value : q.value("args", std::vector<std::string>{})) {
                    args.push_back(value);
                }
                args.insert(args.end(), {"--movie", output, "--frames", std::to_string(frames),
                                         "--fps", std::to_string(fps)});
                if (q.contains("shot")) {
                    args.insert(args.end(), {"--shot", q.at("shot")});
                }
                response = process(args, 1800);
                if (response["exit_code"] != 0 || !fs::exists(output)) {
                    throw std::runtime_error("native renderer capture failed");
                }
                response["video"] = fs::absolute(output).string();
                response["timeline"] = output + ".json";
            }
#ifdef FORGE_VIDEO
            else if (command == "video_test") {
                int width = 320, height = 180, fps = q.value("fps", 24),
                    frames = q.value("frames", 24);
                if (frames < 1 || frames > 240) {
                    throw std::invalid_argument("video test is bounded to 240 frames");
                }
                std::string output = q.at("path");
                forge::VideoRecorder video(
                    {output, width, height, fps, fs::path(output).extension() == ".mov"});
                if (!video.error().empty()) {
                    throw std::runtime_error(video.error());
                }
                std::vector<uint8_t> pixels(width * height * 4);
                for (int frame = 0; frame < frames; frame++) {
                    for (int y = 0; y < height; y++) {
                        for (int x = 0; x < width; x++) {
                            size_t i = (y * width + x) * 4;
                            pixels[i] = uint8_t(x * 255 / width);
                            pixels[i + 1] = uint8_t(y * 255 / height);
                            pixels[i + 2] = uint8_t(frame * 255 / std::max(1, frames - 1));
                            pixels[i + 3] = 255;
                        }
                    }
                    if (!video.pushBGRA(pixels.data(), width * 4)) {
                        throw std::runtime_error(video.error());
                    }
                }
                if (!video.finish()) {
                    throw std::runtime_error(video.error());
                }
                response = {{"path", output},
                            {"frames", video.frames()},
                            {"fps", fps},
                            {"duration_seconds", double(frames) / fps},
                            {"source", "synthetic encoder verification"}};
            }
#endif
            else {
                throw std::invalid_argument("unknown command");
            }
            response["ok"] = response.value("ok", response.value("spatial_pass", true));
            if (fields && response.at("ok").get<bool>()) {
                response = selectedResponse(response, *fields);
            }
        } catch (const forge::LanguageError& error) {
            response = {{"ok", false}, {"error", error.what()},
                        {"line", error.line}, {"column", error.column}};
        } catch (const std::exception& error) {
            response = {{"ok", false}, {"error", error.what()}};
        }
        if (reqId.has_value()) {
            response["request_id"] = *reqId;
        }
        std::cout << response.dump() << std::endl;
        if (quit) {
            break;
        }
    }
    return 0;
}
