#include "LandMesh.hpp"
#include "forge/DirectoryLock.hpp"
#include "Review.hpp"
#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <nlohmann/json.hpp>
#include <sstream>
#include <stdexcept>
#include <string_view>

namespace fs = std::filesystem;
using Json = nlohmann::json;

namespace forge::land {

namespace {
constexpr auto usage = "forge land inspect|check|locate|capture|bundle FILE.forge "
                       "[--reference ID] [--uv U V] [--walk ROAD] [--out PATH] [--width PIXELS] "
                       "[--stationary] [--seconds N] [--fps N] [--time SECONDS]";
double number(const char* text) {
    std::string_view s(text);
    double value{};
    auto [end, error] = std::from_chars(s.data(), s.data() + s.size(), value);
    if (error != std::errc{} || end != s.data() + s.size() || !std::isfinite(value))
        throw std::invalid_argument("invalid number: " + std::string(s));
    return value;
}
int integer(double v, int lo, int hi) {
    if (v < lo || v > hi || std::floor(v) != v)
        throw std::invalid_argument("integer out of range");
    return int(v);
}
template <class List> const auto& byId(const List& list, const std::string& id) {
    auto i =
        std::find_if(list.begin(), list.end(), [&](const auto& item) { return item.id == id; });
    if (i == list.end())
        throw std::invalid_argument("unknown id: " + id);
    return *i;
}
Json xyz(const Vec3& v) { return {v.x, v.y, v.z}; }
void save(const fs::path& p, const Json& j) {
    std::ofstream f(p);
    f.exceptions(std::ios::badbit | std::ios::failbit);
    f << j.dump(2) << '\n';
    f.close();
}
struct Staging {
    fs::path directory;
    explicit Staging(const fs::path& out) {
        fs::create_directories(out);
        std::string path = (out / ".land-XXXXXX").string();
        if (!mkdtemp(path.data()))
            throw std::runtime_error("cannot stage output in " + out.string());
        directory = path;
    }
    ~Staging() {
        std::error_code ec;
        fs::remove_all(directory, ec);
    }
    void publish(const fs::path& out, const Recipe& r, const fs::path& source) {
        DirectoryLock lock(out);
        std::vector<fs::path> files;
        for (const auto& entry : fs::directory_iterator(directory))
            files.push_back(entry.path().filename());
        std::sort(files.begin(), files.end());
        // Finish with the inspection manifest: it describes which assets this capture produced.
        auto manifest = std::find(files.begin(), files.end(), "inspection.json");
        if (manifest != files.end())
            std::rotate(manifest, manifest + 1, files.end());
        auto targets = files;
        if (manifest != files.end()) {
            std::ifstream previous(out / "inspection.json");
            if (previous) {
                const auto report = Json::parse(previous, nullptr, false);
                for (const std::string kind : {"walk", "stationary"}) {
                    const auto movie = kind + ".mp4";
                    if (report.contains(kind) && report.contains("mesh") &&
                        !fs::exists(directory / movie))
                        targets.emplace_back(movie);
                }
            }
        }
        for (const auto& name : targets) {
            const auto target = fs::weakly_canonical(out / name);
            if (target == fs::weakly_canonical(source))
                throw std::runtime_error("output conflicts with recipe");
            for (const auto& ref : r.references)
                if (target == fs::weakly_canonical(ref.image))
                    throw std::runtime_error("output conflicts with reference image " + ref.id);
            const auto status = fs::symlink_status(out / name);
            if (fs::exists(status) && !fs::is_regular_file(status))
                throw std::runtime_error("output path is not a regular file: " +
                                         (out / name).string());
        }
        // Hard links keep the previous generation recoverable while each file is replaced.
        const auto backup = directory / "previous";
        fs::create_directory(backup);
        for (const auto& name : targets) {
            if (!fs::exists(out / name))
                continue;
            std::error_code error;
            fs::create_hard_link(out / name, backup / name, error);
            if (error)
                fs::copy_file(out / name, backup / name);
        }
        try {
            for (size_t i = files.size(); i < targets.size(); ++i)
                fs::remove(out / targets[i]);
            for (const auto& name : files)
                fs::rename(directory / name, out / name);
        } catch (...) {
            for (const auto& name : targets) {
                if (fs::exists(backup / name))
                    fs::rename(backup / name, out / name);
                else
                    fs::remove(out / name);
            }
            throw;
        }
    }
};
Json routeStats(const detail::Surface& terrain, size_t index) {
    const auto& route = terrain.recipe.routes[index];
    const auto& nodes = terrain.path(index);
    const double len = nodes.back().s;
    const int n = std::max(1, int(std::ceil(len / 0.5)));
    const double startY = terrain.height(route.points.front());
    double lastY = startY, high = 0, climb = 0;
    auto last = route.points.front();
    for (int i = 1; i <= n; ++i) {
        const auto p = detail::sample(nodes, len * i / n);
        const double y = terrain.height(p), run = std::hypot(p.x - last.x, p.z - last.z);
        if (run > 1e-6)
            high = std::max(high, std::abs(y - lastY) / run);
        climb += std::max(0.0, y - lastY);
        last = p;
        lastY = y;
    }
    return {{"length_m", len},       {"width_m", route.width},
            {"wear", route.wear},    {"ascent_m", climb},
            {"max_abs_grade", high}, {"start_ground_m", startY},
            {"end_ground_m", lastY}};
}
std::vector<Mark> measure(const detail::Surface& terrain, const Reference& ref, int width,
                          int height, Json& view) {
    const auto& r = terrain.recipe;
    const auto& cam = byId(r.cameras, ref.camera);
    view = {{"id", ref.id},
            {"image", ref.image.filename().string()},
            {"image_px", {width, height}},
            {"camera",
             {{"id", cam.id},
              {"eye_m", xyz(cam.eye)},
              {"target_m", xyz(cam.target)},
              {"vertical_fov_deg", cam.fov}}},
            {"pins", Json::array()},
            {"pins_in_tolerance", true}};
    std::vector<Mark> marks;
    for (const auto& p : r.pins) {
        if (p.reference != ref.id)
            continue;
        auto world = anchorWorld(terrain, p.feature, p.anchor);
        auto uv = project(cam, world, double(width) / height);
        marks.push_back({p.id, p.u, p.v, uv});
        Json hit = {{"id", p.id},
                    {"feature", p.feature},
                    {"anchor", p.anchor},
                    {"world_m", xyz(world)},
                    {"reference_uv", {p.u, p.v}},
                    {"tolerance_uv", p.tolerance},
                    {"projected_uv", nullptr},
                    {"within_tolerance", false}};
        if (uv) {
            const double du = uv->u - p.u, dv = uv->v - p.v;
            hit["projected_uv"] = {uv->u, uv->v};
            hit["error_uv"] = std::hypot(du, dv);
            hit["error_px"] = std::hypot(du * width, dv * height);
            hit["within_tolerance"] = uv->u >= 0 && uv->u <= 1 && uv->v >= 0 && uv->v <= 1 &&
                                      std::hypot(du, dv) <= p.tolerance;
        }
        if (!hit["within_tolerance"].get<bool>())
            view["pins_in_tolerance"] = false;
        view["pins"].push_back(hit);
    }
    if (marks.empty())
        view["pins_in_tolerance"] = nullptr;
    return marks;
}
// Geometry signatures are independent of global buffer offsets. They let the
// author verify that editing a route preserved a particular named tree.
Json geometryParts(const Scene& scene) {
    Json result = Json::object();
    for (const auto& part : scene.parts) {
        if (!part.indexCount)
            continue;
        auto first = scene.indices.begin() + part.firstIndex;
        auto end = first + part.indexCount;
        const auto [low, high] = std::minmax_element(first, end);
        uint64_t hash = 14695981039346656037ULL;
        auto append = [&](const void* bytes, size_t count) {
            const auto* data = static_cast<const unsigned char*>(bytes);
            for (size_t i = 0; i < count; ++i) {
                hash ^= data[i];
                hash *= 1099511628211ULL;
            }
        };
        static_assert(sizeof(Vertex) == 40);
        append(&scene.vertices.at(*low), size_t(*high - *low + 1) * sizeof(Vertex));
        for (auto it = first; it != end; ++it) {
            uint32_t local = *it - *low;
            append(&local, sizeof(local));
        }
        std::ostringstream key;
        key << std::hex << std::setfill('0') << std::setw(16) << hash;
        result[part.id] = {{"triangles", part.indexCount / 3}, {"mesh_fnv1a64", key.str()}};
    }
    return result;
}
Json inventory(const detail::Surface& terrain) {
    const auto& r = terrain.recipe;
    Json features = Json::array({{{"id", r.terrain.id},
                                  {"kind", "terrain"},
                                  {"size_m", {r.terrain.width, r.terrain.depth}}}});
    auto add = [&](const auto& list, const char* kind) {
        for (const auto& f : list)
            features.push_back({{"id", f.id},
                                {"kind", kind},
                                {"ground_m", xyz(anchorWorld(terrain, f.id, "ground"))}});
    };
    add(r.ridges, "ridge");
    add(r.cedars, "cedar");
    for (const auto& patch : r.groves)
        features.push_back({{"id", patch.id},
                            {"kind", "grove"},
                            {"species", patch.deciduous ? "broadleaf" : "cedar"},
                            {"autumn", patch.autumn},
                            {"ground_m", xyz(anchorWorld(terrain, patch.id, "ground"))}});
    add(r.outcrops, "outcrop");
    add(r.grass, "grass");
    add(r.gates, "gate");
    add(r.halls, "hall");
    for (size_t i = 0; i < r.routes.size(); ++i) {
        const auto& route = r.routes[i];
        auto stats = routeStats(terrain, i);
        stats["id"] = route.id;
        stats["kind"] = route.trail ? "trail" : "road";
        features.push_back(stats);
    }
    Json swatches = Json::array();
    for (const auto& s : r.swatches)
        swatches.push_back({{"id", s.id},
                            {"reference", s.reference},
                            {"material_id", s.material},
                            {"uv_rect", {s.u0, s.v0, s.u1, s.v1}},
                            {"scale_m", s.scale},
                            {"rectify_ground", s.rectifyGround}});
    return {{"land", r.id},
            {"features", features},
            {"material_swatches", swatches},
            {"daylight",
             {{"direction", xyz(r.daylight.direction)},
              {"sunlight", r.daylight.sunlight},
              {"sky_fill", r.daylight.skyFill},
              {"bounce", r.daylight.bounce}}},
            {"views", Json::array()}};
}
} // namespace
int runLand(int argc, char** argv) {
    if (argc < 2)
        throw std::invalid_argument(usage);
    const std::string op = argv[0];
    if (op != "check" && op != "inspect" && op != "locate" && op != "capture" && op != "bundle")
        throw std::invalid_argument(usage);
    const fs::path source = argv[1];
    RenderOptions options;
    fs::path out;
    std::string reference, walk;
    bool stationary = false;
    std::optional<std::pair<double, double>> pick;
    for (int i = 2; i < argc; i++) {
        const std::string arg = argv[i];
        auto next = [&]() {
            if (++i >= argc)
                throw std::invalid_argument("missing value for " + arg);
            return argv[i];
        };
        if (arg == "--reference" && op != "bundle")
            reference = next();
        else if (arg == "--out" && (op == "capture" || op == "bundle"))
            out = next();
        else if (arg == "--walk" && op == "capture")
            walk = next();
        else if (arg == "--stationary" && op == "capture")
            stationary = true;
        else if (arg == "--time" && op == "capture") {
            options.startSeconds = number(next());
            if (options.startSeconds < 0 || !std::isfinite(float(options.startSeconds) * 8.f))
                throw std::invalid_argument("capture start time must be a representable nonnegative time");
        } else if (arg == "--width" && op == "capture")
            options.width = integer(number(next()), 128, 4096);
        else if (arg == "--fps" && op == "capture")
            options.fps = integer(number(next()), 1, 60);
        else if (arg == "--seconds" && op == "capture") {
            options.seconds = number(next());
            if (options.seconds < 1 || options.seconds > 180)
                throw std::invalid_argument("duration must be 1..180 seconds");
        } else if (arg == "--uv" && op == "locate") {
            double u = number(next()), v = number(next());
            if (u < 0 || u > 1 || v < 0 || v > 1)
                throw std::invalid_argument("UV outside image");
            pick = {{u, v}};
        } else
            throw std::invalid_argument("unexpected flag " + arg);
    }
    if (stationary && !walk.empty())
        throw std::invalid_argument("select one camera motion: --stationary or --walk");
    const auto r = loadRecipe(source);
    if (op == "bundle") {
        if (out.empty() || out.extension() != ".glb")
            throw std::invalid_argument("bundle needs --out FILE.glb");
        fs::path parent = out.has_parent_path() ? out.parent_path() : fs::path(".");
        Staging stage(parent);
        auto scene = buildScene(r);
        exportLand(r, scene, stage.directory / out.filename());
        stage.publish(parent, r, source);
        std::cout << Json({{"asset", out.string()},
                           {"vertices", scene.vertices.size()},
                           {"triangles", scene.indices.size() / 3}})
                         .dump(2)
                  << '\n';
        return 0;
    }
    if (!reference.empty())
        byId(r.references, reference);
    if (op == "capture" || op == "locate") {
        if (r.references.empty() || (reference.empty() && r.references.size() != 1))
            throw std::invalid_argument("select one saved reference using --reference ID");
        if (reference.empty())
            reference = r.references.front().id;
    }
    if (op == "locate" && !pick)
        throw std::invalid_argument("locate needs --uv U V");
    const detail::Surface terrain(r);
    auto result = inventory(terrain);
    if (!r.wind.id.empty())
        result["wind"] = {{"id", r.wind.id},
                          {"direction_xz", {r.wind.direction.x, r.wind.direction.z}},
                          {"strength", r.wind.strength}};
    bool ok = true;
    size_t checked = 0;
    result["pins_checked"] = 0;
    result["views_without_pins"] = Json::array();
    result["pins_in_tolerance"] = nullptr;
    for (const auto& ref : r.references) {
        if (!reference.empty() && ref.id != reference)
            continue;
        const auto dims = imageSize(ref.image);
        Json view;
        const auto marks = measure(terrain, ref, dims[0], dims[1], view);
        checked += marks.size();
        if (marks.empty())
            result["views_without_pins"].push_back(ref.id);
        else if (!view.at("pins_in_tolerance").get<bool>())
            ok = false;
        result["pins_checked"] = checked;
        // A measured failure wins. Otherwise an unmeasured view keeps the whole
        // selected set from acquiring a positive alignment verdict.
        result["pins_in_tolerance"] = ok && !result["views_without_pins"].empty()
                                          ? Json(nullptr)
                                          : Json(ok);
        const auto& camera = byId(r.cameras, ref.camera);
        if (op == "locate") {
            const auto [u, v] = *pick;
            Json suggestions = Json::array();
            for (const auto& p : r.pins)
                if (p.reference == ref.id) {
                    const double dist = std::hypot(u - p.u, v - p.v);
                    if (dist <= p.tolerance)
                        suggestions.push_back(
                            {{"pin", p.id},
                             {"feature", p.feature},
                             {"anchor", p.anchor},
                             {"world_m", xyz(anchorWorld(terrain, p.feature, p.anchor))},
                             {"distance_uv", dist}});
                }
            std::sort(suggestions.begin(), suggestions.end(), [](const Json& a, const Json& b) {
                return a["distance_uv"] < b["distance_uv"];
            });
            const auto scene = buildScene(r);
            const double aspect = double(dims[0]) / dims[1];
            const auto surface = pickSurface(scene, camera, aspect, u, v);
            const Json visible = surface ? Json{{"feature", surface->feature},
                                                {"world_m", xyz(surface->world)},
                                                {"material_id", surface->material}}
                                         : Json(nullptr);
            const auto ground = pickSurface(scene, camera, aspect, u, v, r.terrain.id);
            std::cout << Json({{"reference", ref.id},
                               {"uv", {u, v}},
                               {"nearby_reference_pins", suggestions},
                               {"native_visible_surface", visible},
                               {"terrain_ray_hit_m", ground ? xyz(ground->world) : Json(nullptr)}})
                             .dump(2)
                      << '\n';
            return 0;
        }
        if (op == "capture") {
            if (out.empty())
                throw std::invalid_argument("capture needs --out DIRECTORY");
            if (options.width % 2)
                throw std::invalid_argument("capture width must be even");
            const double rawHeight = double(options.width) * dims[1] / dims[0];
            if (rawHeight < 2 || rawHeight > 4096)
                throw std::invalid_argument("reference aspect ratio exceeds capture range");
            options.height = 2 * int(std::lround(rawHeight / 2));
            const Route* route = walk.empty() ? nullptr : &byId(r.routes, walk);
            Staging stage(out);
            auto scene = buildScene(r);
            const auto still = stage.directory / "matched.png";
            if (route)
                renderWalk(r, scene, *route, camera, options, stage.directory / "walk.mp4", still);
            else if (stationary)
                renderStationary(r, scene, camera, options, stage.directory / "stationary.mp4",
                                 still);
            else
                renderStill(r, scene, camera, options, still);
            reviewImages(ref.image, still, marks, stage.directory);
            result["mesh"] = {{"vertices", scene.vertices.size()},
                              {"triangles", scene.indices.size() / 3}};
            result["mesh"]["parts"] = geometryParts(scene);
            result["capture_px"] = {options.width, options.height};
            if (options.startSeconds != 0 || !r.wind.id.empty())
                result["start_seconds"] = options.startSeconds;
            if (route || stationary) {
                const int frames = options.movieFrames(route != nullptr);
                auto& movie = result[route ? "walk" : "stationary"];
                movie = {{"camera", camera.id}, {"duration_s", double(frames) / options.fps},
                         {"frames", frames}, {"fps", options.fps}};
                if (route) {
                    movie["route"] = route->id;
                    movie["eye_height_m"] = options.eyeHeight;
                }
            }
            result["views"].push_back(view);
            save(stage.directory / "inspection.json", result);
            stage.publish(out, r, source);
            std::cout << result.dump(2) << '\n';
            return 0;
        }
        result["views"].push_back(view);
    }
    std::cout << result.dump(2) << '\n';
    return (op == "check" && (!ok || (!reference.empty() && checked == 0))) ? 2 : 0;
}
} // namespace forge::land
