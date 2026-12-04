#include "LandMesh.hpp"
#include "Review.hpp"
#include "Swatches.hpp"
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>
#include <nlohmann/json.hpp>
#include <sstream>
#include <stdexcept>

using namespace forge::land;
namespace fs = std::filesystem;
namespace {
void require(bool ok, const char* reason) {
    if (!ok)
        throw std::runtime_error(reason);
}
void verifyCrops(const fs::path& directory) {
    SwatchImage source;
    source.rgba.resize(tilePixels * tilePixels * 4);
    for (int y = 0; y < tilePixels; ++y)
        for (int x = 0; x < tilePixels; ++x) {
            auto* p = source.rgba.data() + 4 * (y * tilePixels + x);
            p[0] = y < tilePixels / 2 ? 230 : 12;
            p[1] = y >= tilePixels / 2 && x >= tilePixels / 2 ? 215 : 9;
            p[2] = y < tilePixels / 2 ? 8 : 185;
            p[3] = 255;
        }
    auto data = swatchPng(source);
    const auto filename = directory / "quadrants.png";
    std::ofstream out(filename, std::ios::binary);
    out.write(reinterpret_cast<const char*>(data.data()), data.size());
    out.close();
    Recipe r;
    r.references = {{"quadrants", "eye", filename}};
    r.swatches = {{"upper", "quadrants", Bark, .03, .03, .38, .25, .9},
                  {"lower", "quadrants", Road, .51, .56, .9, .9, .3}};
    const auto tiles = loadSwatches(r);
    require(tiles.size() == 2 && tiles[0].mean[0] > .88 && tiles[0].mean[2] < .08,
            "top left swatch orientation");
    require(tiles[1].mean[1] > .82 && tiles[1].mean[0] < .10, "bottom right swatch orientation");
}
void verifyGroundSwatch(const fs::path& directory) {
    Recipe recipe;
    recipe.terrain = {"site", 24, 24, .5, 3};
    const detail::Surface surface(recipe);
    const forge::Vec3 aim{0, surface.height({0, 0}), 0};
    const Camera camera{"eye", {0, aim.y + 1.6, -4.8}, aim, 49};
    const auto normal = surface.normal({0, 0});
    const auto dot = [](forge::Vec3 a, forge::Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; };
    SwatchImage painted;
    painted.rgba.resize(tilePixels * tilePixels * 4);
    for (int y = 0; y < tilePixels; ++y)
        for (int x = 0; x < tilePixels; ++x) {
            const auto ray = cameraRay(camera, 1., (x + .5) / tilePixels, (y + .5) / tilePixels);
            const double t = dot(detail::minus(aim, camera.eye), normal) / dot(ray, normal);
            const auto delta = detail::minus(detail::plus(camera.eye, detail::times(ray, t)), aim);
            const bool circle = t > 0 && dot(delta, delta) < .205 * .205;
            auto px = painted.rgba.data() + 4 * (y * tilePixels + x);
            px[0] = circle ? 230 : 20;
            px[1] = circle && delta.z > 0 ? 180 : 20;
            px[2] = circle ? 15 : 176;
            px[3] = 255;
        }
    const auto file = directory / "ground-circle.png";
    const auto bytes = swatchPng(painted);
    std::ofstream out(file, std::ios::binary);
    out.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    out.close();
    recipe.cameras = {camera};
    recipe.references = {{"photo", "eye", file}};
    recipe.swatches = {{"mark", "photo", Ground, .32, .32, .68, .68, 1.}};
    auto ratio = [](const SwatchImage& tile) {
        int l = tilePixels, r = 0, t = tilePixels, b = 0, greenAbove = 0, greenBelow = 0;
        for (int y = 0; y < tilePixels; ++y)
            for (int x = 0; x < tilePixels; ++x) {
                const auto px = tile.rgba.data() + 4 * (y * tilePixels + x);
                if (px[0] < 2 * px[2])
                    continue;
                l = std::min(l, x);
                r = std::max(r, x);
                t = std::min(t, y);
                b = std::max(b, y);
                if (px[1] > 2 * px[2])
                    (y < tilePixels / 2 ? greenAbove : greenBelow)++;
            }
        require(b > t && greenAbove > greenBelow * 2,
                "ground marker missing or vertically flipped");
        return double(r - l + 1) / (b - t + 1);
    };
    require(ratio(loadSwatches(recipe).front()) > 2.,
            "ground circle should be foreshortened in perspective");
    auto& swatch = recipe.swatches.front();
    swatch.rectifyGround = true;
    const auto corrected = loadSwatches(recipe).front();
    require(corrected.aspect == 1. && std::abs(ratio(corrected) - 1.) < .08,
            "rectification must recover a round marker in square ground coordinates");
    swatch.v0 = .01;
    swatch.v1 = .04;
    bool rejected = false;
    try {
        loadSwatches(recipe);
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    require(rejected, "a sky crop cannot be rectified as ground");
}
void verifyProjection(const fs::path& directory) {
    Recipe recipe;
    recipe.terrain = {"plane", 24, 24, .5, 3};
    const Camera camera{"eye", {-.5, 1, -2}, {.3, .75, 2}, 62};
    Scene scene;
    const std::array<forge::Vec3, 3> face{{{-.6, .35, 1}, {.8, .35, 1}, {.1, 1.75, 1}}};
    auto add = [&](const char* id, double scale, Material material, forge::Vec3 color,
                   bool reverse) {
        size_t index = scene.vertices.size(), first = scene.indices.size();
        for (auto v : face) {
            auto p = forge::Vec3{camera.eye.x + (v.x - camera.eye.x) * scale,
                                 camera.eye.y + (v.y - camera.eye.y) * scale,
                                 camera.eye.z + (v.z - camera.eye.z) * scale};
            scene.vertices.push_back({float(p.x), float(p.y), float(p.z), 0, 0, -1, float(color.x),
                                      float(color.y), float(color.z), material});
        }
        scene.indices.insert(scene.indices.end(),
                             {uint32_t(index), uint32_t(index + (reverse ? 2 : 1)),
                              uint32_t(index + (reverse ? 1 : 2))});
        scene.parts.push_back({id, first, 3});
    };
    add("behind", 1.6, Stone, {.05, .1, .95}, true);
    add("foreground", 1., Timber, {.99, .04, .03}, false);
    add("near_clip", .001, Road, {.04, .98, .02}, true);
    RenderOptions options{256, 192, 12, .25, 1.65};
    const double aspect = double(options.width) / options.height;
    double u = 0, v = 0;
    for (const auto& vertex : face) {
        auto p = project(camera, vertex, aspect);
        require(bool(p), "projected front triangle");
        u += p->u / 3.;
        v += p->v / 3.;
    }
    const auto hit = pickSurface(scene, camera, aspect, u, v);
    require(hit && hit->feature == "foreground" && hit->material == Timber,
            "first visible surface");
    require(!pickSurface(scene, camera, aspect, .02, .03), "sky miss");
    const auto output = directory / "matched.png";
    renderStill(recipe, scene, camera, options, output);
    require(imageSize(output) == std::array<int, 2>{256, 192}, "native still dimensions");
    Recipe sample;
    sample.references = {{"native", "eye", output}};
    sample.swatches = {{"all", "native", Road, 0, 0, 1, 1, 1}};
    auto tile = loadSwatches(sample).front();
    double sumU = 0, sumV = 0;
    int pixels = 0;
    for (int y = 0; y < tilePixels; ++y)
        for (int x = 0; x < tilePixels; ++x) {
            const auto* p = tile.rgba.data() + 4 * (y * tilePixels + x);
            if (p[0] <= 3 * std::max(p[1], p[2]))
                continue;
            sumU += (x + .5) / tilePixels;
            sumV += (y + .5) / tilePixels;
            ++pixels;
        }
    require(pixels > 300 && std::abs(sumU / pixels - u) < .012 &&
                std::abs(sumV / pixels - v) < .012,
            "Metal image agrees with projected CPU centroid under yaw and pitch");
    const auto pixel = (size_t(v * tilePixels) * tilePixels + size_t(u * tilePixels)) * 4;
    const auto firstRed = tile.rgba.at(pixel);
    auto unlit = recipe;
    unlit.daylight = {"no_fill", {0, 1, 0}, 0, 0, 0};
    const auto dark = directory / "unlit.png";
    renderStill(unlit, scene, camera, options, dark);
    sample.references.front().image = dark;
    require(firstRed > loadSwatches(sample).front().rgba.at(pixel) + 20,
            "authored illumination should control shaded surface radiance");
    const Route route{"road", false, 2, {{-.5, -2}, {0, 1}, {1, 3}}};
    recipe.routes = {route};
    auto movie = directory / "walk.mp4";
    const auto firstFrame = directory / "walk-start.png";
    renderWalk(recipe, scene, route, camera, options, movie, firstFrame);
    require(fs::file_size(movie) > 500, "encoded walk movie");
    sample.references.front().image = firstFrame;
    require(imageSize(firstFrame) == imageSize(output) &&
                loadSwatches(sample).front().rgba == tile.rgba,
            "walk capture starts at the authored still camera");
}
void verifyOverlay(const fs::path& directory) {
    Recipe recipe;
    recipe.terrain = {"site", 5, 5, 1, 1};
    Camera camera{"front", {0, 1, -2}, {0, 1, 1}, 55};
    auto upright = [](float z, Material material, std::array<float, 3> color) {
        Scene s;
        for (auto [x, y] : {std::pair{-.65f, .45f}, {.65f, .45f}, {0.f, 1.6f}})
            s.vertices.push_back({x, y, z, 0, 0, -1, color[0], color[1], color[2], material});
        s.indices = {0, 1, 2};
        return s;
    };
    auto foreground = upright(0, Plaster, {.12f, .82f, .12f});
    auto moving = upright(-.3f, ActorAlbedo, {1, 1, 1});
    const int side = 96, center = 4 * (side * (side / 2) + side / 2);
    FrameRenderer renderer(recipe, foreground, side, side, directory / "quadrants.png");
    auto read = [&](const Scene& geometry, float u, float v) {
        std::vector<std::array<float, 2>> uvs(geometry.vertices.size(), {u, v});
        auto& pixels = renderer.draw(camera, geometry, uvs);
        return std::array<int, 3>{pixels[center + 2], pixels[center + 1], pixels[center]};
    };
    auto top = read(moving, .2f, .2f), bottom = read(moving, .2f, .8f);
    require(top[0] > top[2] * 3 && bottom[2] > bottom[0] * 3,
            "moving geometry uses the supplied top-left texture coordinates");
    for (auto& vertex : moving.vertices) vertex.z = .3f;
    auto occluded = read(moving, .2f, .2f);
    require(occluded[1] > occluded[0] * 3, "static landscape occludes moving geometry");
    auto clear = read({}, 0, 0);
    require(clear[1] > clear[0] * 3, "empty overlay clears the previous frame");
}
void verifyGrassWind() {
    Recipe recipe;
    recipe.terrain = {"field", 10, 10, .5, 3};
    recipe.wind = {"breeze", {1, 0}, .9};
    const Camera camera{"eye", {0, 1, -2}, {0, .8, 1}, 55};
    Scene grass;
    grass.vertices = {{-.22f, 0, 0, 0, 0, -1, .3f, .8f, .1f, Grass},
                      {.22f, 0, 0, 0, 0, -1, .3f, .8f, .1f, Grass},
                      {0, 1.4f, 0, 0, 0, -1, .3f, .8f, .1f, Grass}};
    grass.indices = {0, 1, 2};
    grass.grassRoots = {{0, 3, 0}};
    FrameRenderer moving(recipe, grass, 96, 96);
    const auto rest = moving.draw(camera, {}, {}, 0);
    const auto later = moving.draw(camera, {}, {}, 2);
    require(later != rest && moving.draw(camera, {}, {}, 0) == rest &&
                moving.draw(camera, {}, {}, 2) == later,
            "wind moves the grass and reproduces the same pose after a backward seek");
    recipe.wind.strength = 0;
    FrameRenderer calm(recipe, grass, 96, 96);
    require(calm.draw(camera, {}, {}, 3) == rest, "wind at time zero must match still air");
    recipe.wind.strength = .9;
    // All three vertices are at or below their respective roots.
    grass.grassRoots = {{0, 2, 0}, {2, 3, 1.4f}};
    FrameRenderer pinned(recipe, grass, 96, 96);
    require(pinned.draw(camera, {}, {}, 2) == rest, "plant roots drifted in wind");
    for (auto& vertex : grass.vertices)
        vertex.material = Stone;
    grass.grassRoots = {{0, 3, 0}};
    FrameRenderer rock(recipe, grass, 96, 96);
    const auto rigid = rock.draw(camera, {}, {}, 0);
    require(rigid == rock.draw(camera, {}, {}, 2), "wind moved rigid scenery");
}
int run(std::vector<std::string> args) {
    std::vector<char*> argv;
    for (auto& arg : args)
        argv.push_back(arg.data());
    return runLand(int(argv.size()), argv.data());
}
void verifyPinCoverage(const fs::path& directory) {
    const auto source = directory / "pins.forge";
    const std::string terrain = "land 1 minimal {\nterrain hillside size 8 8 spacing 1 seed 1\n";
    auto check = [&](const std::string& content, bool selectView, int expectedExit) {
        std::ofstream(source) << terrain << content << "}\n";
        std::vector<std::string> args{"check", source.string()};
        if (selectView)
            args.insert(args.end(), {"--reference", "painting"});
        std::ostringstream output;
        auto* original = std::cout.rdbuf(output.rdbuf());
        int code = 0;
        try {
            code = run(args);
        } catch (...) {
            std::cout.rdbuf(original);
            throw;
        }
        std::cout.rdbuf(original);
        require(code == expectedExit, "unexpected check status for unmeasured reference");
        return nlohmann::json::parse(output.str());
    };
    auto bare = check("", false, 0);
    require(bare.at("pins_in_tolerance").is_null() && bare.at("pins_checked") == 0,
            "terrain with no references claimed measured alignment");
    const std::string view = "camera eye from 0 1 -2 to 0 0 2 fov 55\n"
                             "reference painting camera eye image \"quadrants.png\"\n";
    auto unmeasured = check(view, true, 2);
    require(unmeasured.at("views_without_pins").at(0) == "painting" &&
                unmeasured.at("views").at(0).at("pins_in_tolerance").is_null(),
            "selected reference without pins claimed measured alignment");
    const std::string pin = "road lane width 1 points 0 -2 0 2\n"
                            "pin endpin reference painting feature lane anchor end uv 0.5 0.5 tolerance 1\n";
    auto measured = check(view + pin, true, 0);
    require(measured.at("pins_checked") == 1 && measured.at("pins_in_tolerance") == true,
            "valid pin measurement lost its passing result");
    auto partial = check(view + pin + "reference second camera eye image \"quadrants.png\"\n",
                         false, 0);
    require(partial.at("pins_in_tolerance").is_null() && partial.at("pins_checked") == 1 &&
                partial.at("views_without_pins").at(0) == "second",
            "unmeasured second camera was covered by the first camera's successful pin");
}

void verifyCaptureRefresh(const fs::path& directory) {
    const auto source = directory / "small.forge";
    const auto output = directory / "review";
    std::ofstream(source) << R"(land 1 small {
terrain site size 8 8 spacing 0.5 seed 42
road lane width 1 points 0 -2 0 2
camera view from 0 1 -2 to 0 0 2 fov 55
reference painting camera view image "quadrants.png"
pin misplaced reference painting feature lane anchor end uv 0 0 tolerance 0.01
}
)";
    require(run({"check", source.string()}) == 2, "misaligned reference should fail check");
    std::vector<std::string> still{"capture", source.string(), "--width",
                                   "128",     "--out",         output.string()};
    auto walk = still;
    walk.insert(walk.end(), {"--walk", "lane", "--fps", "2", "--seconds", "1"});
    require(run(walk) == 0 && fs::is_regular_file(output / "walk.mp4"), "walk capture failed");
    auto fixed = still;
    fixed.insert(fixed.end(), {"--stationary", "--time", "0.5", "--fps", "1", "--seconds", "1"});
    require(run(fixed) == 0 && fs::is_regular_file(output / "stationary.mp4") &&
                !fs::exists(output / "walk.mp4"),
            "fixed camera movie and capture replacement");
    const auto report = nlohmann::json::parse(std::ifstream(output / "inspection.json"));
    require(report.at("stationary").at("frames") == 1 &&
                report.at("stationary").at("duration_s") == 1.0,
            "one-frame stationary movie must report its encoded duration");
    std::ofstream(output / "notes.txt") << "author notes";
    require(run(still) == 0 && !fs::exists(output / "walk.mp4") &&
                !fs::exists(output / "stationary.mp4") && fs::file_size(output / "notes.txt") == 12,
            "refresh should remove stale generated clip and keep author notes");
    // If an output was replaced by a directory, validate before overwriting the other assets.
    std::ofstream(output / "matched.png", std::ios::trunc) << "previous";
    fs::remove(output / "reference-pins.png");
    fs::create_directory(output / "reference-pins.png");
    bool rejected = false;
    try {
        run(still);
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    require(rejected && fs::file_size(output / "matched.png") == 8,
            "failed capture partially replaced the previous output");
}
} // namespace
int main() {
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto directory =
        fs::temp_directory_path() / ("forge-land-render-" + std::to_string(nonce));
    try {
        fs::create_directory(directory);
        verifyCrops(directory);
        verifyGroundSwatch(directory);
        verifyProjection(directory);
        verifyOverlay(directory);
        verifyGrassWind();
        verifyPinCoverage(directory);
        verifyCaptureRefresh(directory);
        fs::remove_all(directory);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << " in " << directory << '\n';
        return 1;
    }
}
