#include "Land.hpp"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string_view>

namespace fs = std::filesystem;
using forge::land::loadRecipe;

namespace {
const std::string allKinds = R"(# The pinned feature and camera appear after their references.
land 1 approach {
pin entry reference painting feature roof anchor eaves uv 0.49 0.27 tolerance 0.02
pin bend reference painting feature road anchor point:1 uv 0.61 0.65 tolerance 0.04
swatch grain reference painting material timber uv 0.12 0.25 0.51 0.56 scale 2.0
swatch limewash reference painting material plaster uv 0.62 0.25 0.95 0.56 scale 1.5
reference painting camera view image "../references/source image.png"
camera view from 2 1.6 -3 to 0 1.4 12 fov 56
terrain ground size 60 90 spacing 0.8 seed 4294967295
daylight morning direction -1 1 2 sunlight 1.3 sky_fill 2.4 bounce 3
wind breeze direction 3 4 strength 0.8
ridge rise at 5 3 radii 12 18 height -3
road road width 2.8 points 0 -24 4 -8 0 14
trail shortcut width 1.4 points -3 -2 -6 12
cedar tall at -4 3 height 11 lean 1.5 -0.2
grove pines at 9 2 radii 5 9 count 8 size 7 species broadleaf autumn 0.6
grass verge at -3 2 radii 3 5 count 24 size 0.4
outcrop stones at 3 7 radii 2 3 count 4 size 1
gate portal at 0 10 width 3.4 height 3 yaw -18 walls 8 2
hall roof at 8 9 width 6 height 4 yaw 22
}
)";

void require(bool condition, const std::string& message) {
    if (!condition)
        throw std::runtime_error(message);
}
void write(const fs::path& path, const std::string& data) {
    std::ofstream file(path, std::ios::binary);
    file.exceptions(std::ios::failbit | std::ios::badbit);
    file << data;
}
void run(const fs::path& root) {
    fs::create_directory(root / "references");
    fs::create_directory(root / "source");
    const fs::path path = root / "source/site.forge";
    // Parsing resolves the reference path. Image decoding is a separate inspector contract.
    write(root / "references/source image.png", "reference path fixture");
    write(path, allKinds);
    const auto r = loadRecipe(path);
    require(r.id == "approach" && r.terrain.seed == UINT32_MAX, "header and terrain");
    require(r.wind.direction.x == .6 && r.wind.direction.z == .8 && r.wind.strength == .8,
            "normalized wind in the horizontal plane");
    require(r.ridges.size() == 1 && r.ridges[0].height == -3, "signed terrain contribution");
    require(r.routes.size() == 2 && !r.routes[0].trail && r.routes[1].trail, "routes");
    require(r.cedars.size() == 1 && r.groves.size() == 1 && r.grass.size() == 1 &&
                r.outcrops.size() == 1,
            "patches");
    require(r.daylight.id == "morning" && r.daylight.sunlight == 1.3 && r.daylight.skyFill == 2.4 &&
                r.daylight.bounce == 3,
            "authored daylight");
    require(r.groves.front().deciduous && r.groves.front().autumn == .6, "broadleaf autumn grove");
    require(r.gates.front().walls && (*r.gates.front().walls)[0] == 8, "flanking walls");
    require(r.halls.size() == 1 && r.gates.size() == 1 && r.halls[0].yaw == 22, "buildings");
    require(r.pins.size() == 2 && r.references.size() == 1 && r.cameras[0].fov == 56,
            "reference bindings");
    require(r.references[0].image == root / "references/source image.png", "relative image path");
    require(r.swatches.size() == 2 && r.swatches.back().material == forge::land::Plaster &&
                r.swatches.front().material == forge::land::Timber &&
                r.swatches.front().reference == "painting" && r.swatches.front().scale == 2 &&
                r.swatches.front().v1 == .56,
            "forward material swatch reference and metre scale");
    auto reject = [&](const std::string& from, const std::string& to, std::string_view contains) {
        auto data = allKinds;
        const auto pos = data.find(from);
        require(pos != std::string::npos, "invalid fixture edit " + from);
        data.replace(pos, from.size(), to);
        write(path, data);
        try {
            (void)loadRecipe(path);
        } catch (const std::exception& e) {
            require(std::string_view(e.what()).starts_with(path.string() + ":"),
                    "missing source location");
            require(std::string_view(e.what()).find(contains) != std::string::npos,
                    std::string(e.what()));
            return;
        }
        throw std::runtime_error("invalid recipe accepted: " + to);
    };
    reject("species broadleaf", "species unknown", "expected cedar or broadleaf");
    reject("autumn 0.6", "autumn 1.1", "out of range");
    reject("direction -1 1 2", "direction -1 0 2", "above the horizon");
    reject("bounce 3", "bounce -1", "out of range");
    reject("direction 3 4", "direction 0 0", "nonzero");
    reject("strength 0.8", "strength 1.1", "out of range");
    reject("strength 0.8", "strength 0.8\nwind other direction 1 0 strength 0.1", "only one wind");
    reject("land 1", "land 2", "unsupported land version");
    reject("ridge rise", "ridge ground", "duplicate id");
    reject("terrain ground", "# terrain ground", "missing terrain");
    reject("fov 56", "fov 180", "field of view");
    reject("from 2 1.6 -3", "from 0 2.0 12", "nonvertical");
    reject("spacing 0.8", "spacing 0.000001", "grid samples");
    reject("count 8", "count 4000", "4000 cedar");
    reject("count 4 size 1", "count 4.5 size 1", "instance count");
    reject("radii 12 18", "radii -1 18", "X radius");
    reject("height 11", "height nan", "finite number");
    reject("points 0 -24 4 -8 0 14", "points 0 -24", "at least two points");
    reject("points 0 -24 4 -8", "points 0 -24 0 -24", "successive route");
    reject("camera view image", "camera road image", "must name a camera");
    reject("camera view image", "camera missing image", "unknown id");
    reject("eaves uv", "tip uv", "invalid anchor");
    reject("feature roof", "feature missing", "unknown id");
    reject("feature roof", "feature ground", "not a pinnable feature");
    reject("entry reference painting", "entry reference ground", "must name a reference");
    reject("point:1", "point:3", "anchor index");
    reject("point:1", "point:-1", "anchor index");
    reject("uv 0.49", "uv 1.01", "pin U");
    reject("source image.png", "missing.png", "missing reference image");
    reject("grain reference painting", "grain reference typo", "unknown id");
    reject("grain reference painting", "grain reference road", "must name a reference");
    reject("material timber", "material water", "unknown land material");
    reject("0.12 0.25 0.51 0.56", "0.12 0.25 0.12 0.56", "positive width and height");
    reject("0.12 0.25 0.51 0.56", "0.12 0.85 0.51 0.56", "positive width and height");
    reject("0.12 0.25 0.51 0.56", "0.12 0.25 1.51 0.56", "swatch U1");
    reject("scale 2.0", "scale 0", "swatch scale");
    reject("scale 2.0",
           "scale 2.0\nswatch repeat reference painting material timber uv 0 0 1 1 scale 1",
           "duplicate swatch");
    reject("feature roof", "feature grain", "not a pinnable feature");
    reject("../references/source image.png", "/tmp/external.png", "relative path");
    reject("yaw 22", "yaw 22 yaw 7", "unexpected token");
    reject("}\n", "", "missing closing");
}
} // namespace

int main() {
    fs::path root;
    std::random_device entropy;
    do {
        root = fs::temp_directory_path() / ("forge-land-recipe-test-" + std::to_string(entropy()));
    } while (!fs::create_directory(root));
    try {
        run(root);
        fs::remove_all(root);
        return 0;
    } catch (const std::exception& e) {
        fs::remove_all(root);
        std::cerr << e.what() << '\n';
        return 1;
    }
}
