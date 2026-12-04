#include "Swatches.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <fstream>
#include <limits>
#include <map>
#include <nlohmann/json.hpp>
#include <random>
#include <set>
#include <stdexcept>
#include <string_view>

namespace forge::land {
namespace {
using Json = nlohmann::json;
namespace fs = std::filesystem;
using Color = std::array<float, 3>;
enum class Plane { None, XZ, XY, ZY };
constexpr std::array<std::string_view, 10> materialNames{
    "ground", "road", "grass", "bark", "needles", "stone", "timber", "tile", "plaster", "leaves"};
static_assert(Leaves + 1 == materialNames.size());

void check(bool okay, std::string_view message) {
    if (!okay)
        throw std::invalid_argument("land GLB: " + std::string(message));
}
float linear(float c) {
    check(std::isfinite(c) && c >= 0 && c <= 1, "invalid sRGB color");
    return c <= .04045f ? c / 12.92f : std::pow((c + .055f) / 1.055f, 2.4f);
}
float luma(const Color& c) { return c[0] * .2126f + c[1] * .7152f + c[2] * .0722f; }

// Explicit little-endian words and fixed-size output buffering for portable, bounded writes.
class Words {
  public:
    explicit Words(std::ostream& output) : output_(output) {}
    void put(uint32_t value) {
        for (int n = 0; n < 32; n += 8)
            bytes_[used_++] = static_cast<char>((value >> n) & 0xff);
        if (used_ == bytes_.size())
            flush();
    }
    void putFloat(float value) { put(std::bit_cast<uint32_t>(value)); }
    void flush() {
        output_.write(bytes_.data(), static_cast<std::streamsize>(used_));
        used_ = 0;
    }

  private:
    std::ostream& output_;
    std::array<char, 65536> bytes_{};
    size_t used_{};
};

struct Texture {
    std::string id;
    double scale{}, aspect{};
    Color maxSrgb{}, maxLinear{};
    std::vector<uint8_t> png;
};
using Textures = std::map<uint32_t, Texture>;

Textures prepareTextures(const Recipe& recipe, const Scene& scene) {
    Textures textures;
    check(recipe.swatches.size() <= materialNames.size(), "too many swatches");
    if (recipe.swatches.empty())
        return textures;
    std::array<Color, materialNames.size()> peaks{};
    for (const auto& v : scene.vertices) {
        check(v.material < peaks.size(), "invalid vertex material");
        const Color c{v.r, v.g, v.b};
        for (size_t k = 0; k < 3; ++k) {
            check(std::isfinite(c[k]) && c[k] >= 0 && c[k] <= 1, "invalid sRGB vertex color");
            peaks[v.material][k] = std::max(peaks[v.material][k], c[k]);
        }
    }
    for (auto& tile : loadSwatches(recipe)) {
        check(tile.material < peaks.size() && !textures.contains(tile.material),
              "invalid swatch material");
        check(tile.rgba.size() == tilePixels * tilePixels * 4, "invalid swatch dimensions");
        check(std::isfinite(tile.scale) && tile.scale > 0 && std::isfinite(tile.aspect) &&
                  tile.aspect > 0,
              "invalid swatch scale");
        Texture t{tile.id, tile.scale, tile.aspect, peaks[tile.material], {}, {}};
        for (size_t k = 0; k < 3; ++k)
            t.maxLinear[k] = linear(t.maxSrgb[k]);

        // Bake relative reference luminance and some source hue into a standard baseColor PNG.
        // COLOR_0 then supplies the original vertex variation in linear space. Dividing by the
        // maximum scene vertex color keeps both factors in glTF's legal [0,1] interval.
        const float mean = std::max(.04f, luma(tile.mean));
        for (size_t i = 0; i < tile.rgba.size(); i += 4) {
            Color pixel{tile.rgba[i] / 255.f, tile.rgba[i + 1] / 255.f, tile.rgba[i + 2] / 255.f};
            const float lum = std::max(.025f, luma(pixel));
            const float brightness = std::lerp(1.f, std::clamp(lum / mean, .32f, 2.3f), .88f);
            for (size_t k = 0; k < 3; ++k) {
                const float tinted =
                    std::lerp(t.maxSrgb[k], luma(t.maxSrgb) * pixel[k] / lum, .41f);
                tile.rgba[i + k] =
                    uint8_t(std::lround(255 * std::clamp(tinted * brightness, 0.f, 1.f)));
            }
        }
        t.png = swatchPng(tile);
        check(!t.png.empty() && t.png.size() < 4 * 1024 * 1024, "invalid encoded tile");
        textures.emplace(tile.material, std::move(t));
    }
    return textures;
}

Plane projection(uint32_t material, const Vertex& a, const Vertex& b, const Vertex& c) {
    if (material == Ground || material == Road || material == Grass)
        return Plane::XZ;
    // One projection per triangle keeps a shared edge from interpolating unrelated UV axes.
    const double x = std::abs(a.nx + b.nx + c.nx), y = std::abs(a.ny + b.ny + c.ny);
    const double z = std::abs(a.nz + b.nz + c.nz);
    if (y >= x && y >= z)
        return Plane::XZ;
    return z >= x ? Plane::XY : Plane::ZY;
}
std::array<float, 2> uv(const Vertex& v, Plane plane, const Texture& t) {
    const double u =
        plane == Plane::XZ ? v.x * .961 + v.z * .276 : (plane == Plane::ZY ? v.z : v.x);
    const double w = plane == Plane::XZ ? v.z * .961 - v.x * .276 : -v.y;
    const std::array<float, 2> result{float(u / t.scale), float(w * t.aspect / t.scale)};
    check(std::isfinite(result[0]) && std::isfinite(result[1]), "UV coordinate overflow");
    return result;
}
struct Batch {
    uint32_t material{};
    Plane plane{};
    std::vector<uint32_t> indices, sourceVertices;
    Color min{}, max{};
};
struct Plan {
    Json json;
    std::vector<Batch> batches;
    Textures textures;
    size_t vertexStride{};
    uint64_t binarySize{};
};

void geometryLimits(const Scene& s) {
    check(!s.vertices.empty() && !s.indices.empty(), "empty scene");
    check(s.vertices.size() <= 12'000'000 && s.indices.size() <= 64'000'000,
          "scene exceeds export budget");
    check(!s.parts.empty() && s.parts.size() <= 8192, "expected 1 to 8192 named parts");
}
Plan makePlan(const Recipe& recipe, const Scene& s) {
    geometryLimits(s);
    Plan plan;
    plan.textures = prepareTextures(recipe, s);
    plan.vertexStride = (plan.textures.empty() ? 9u : 11u) * sizeof(float);
    auto& j = plan.json;
    j = {{"asset", {{"version", "2.0"}, {"generator", "Forge land 1"}}},
         {"scene", 0},
         {"scenes", Json::array({{{"nodes", Json::array()}}})},
         {"nodes", Json::array()},
         {"meshes", Json::array()},
         {"accessors", Json::array()},
         {"materials", Json::array()},
         {"bufferViews", Json::array()}};
    std::set<std::string> names;
    std::map<uint32_t, size_t> usedMaterials;
    std::vector<uint32_t> localIndex(s.vertices.size(), UINT32_MAX);
    size_t nextIndex = 0;
    uint64_t exportedVertices = 0, exportedIndices = 0;
    for (const auto& part : s.parts) {
        check(!part.id.empty() && part.id.size() <= 1024 && names.insert(part.id).second,
              "duplicate or invalid part id");
        check(part.firstIndex == nextIndex && part.indexCount % 3 == 0 &&
                  part.indexCount <= s.indices.size() - nextIndex,
              "invalid part range");
        nextIndex += part.indexCount;
        std::map<std::pair<uint32_t, Plane>, Batch> groups;
        for (size_t i = part.firstIndex; i < nextIndex; i += 3) {
            uint32_t ia = s.indices[i], ib = s.indices[i + 1], ic = s.indices[i + 2];
            check(std::max({ia, ib, ic}) < s.vertices.size(), "index out of range");
            const auto& a = s.vertices[ia];
            const auto& b = s.vertices[ib];
            const auto& c = s.vertices[ic];
            check(a.material < materialNames.size() && a.material == b.material &&
                      a.material == c.material,
                  "a triangle requires a single known material");
            const auto plane =
                plan.textures.contains(a.material) ? projection(a.material, a, b, c) : Plane::None;
            auto& batch = groups[{a.material, plane}];
            batch.material = a.material;
            batch.plane = plane;
            batch.indices.insert(batch.indices.end(), {ia, ib, ic});
        }
        Json node = {{"name", part.id}}, primitives = Json::array();
        for (auto& [key, batch] : groups) {
            check(plan.batches.size() < 65'536, "too many material primitives");
            for (auto& index : batch.indices) {
                auto& local = localIndex[index];
                if (local == UINT32_MAX) {
                    local = static_cast<uint32_t>(batch.sourceVertices.size());
                    batch.sourceVertices.push_back(index);
                    const auto& v = s.vertices[index];
                    const Color p{v.x, v.y, v.z};
                    for (size_t k = 0; k < 3; ++k) {
                        check(std::isfinite(p[k]), "nonfinite position");
                        batch.min[k] = local ? std::min(p[k], batch.min[k]) : p[k];
                        batch.max[k] = local ? std::max(p[k], batch.max[k]) : p[k];
                    }
                }
                index = local;
            }
            for (auto index : batch.sourceVertices)
                localIndex[index] = UINT32_MAX;
            const size_t first = j["accessors"].size();
            auto attribute = [&](size_t offset, const char* type) {
                j["accessors"].push_back(
                    {{"bufferView", 0},
                     {"componentType", 5126},
                     {"byteOffset", exportedVertices * plan.vertexStride + offset},
                     {"count", batch.sourceVertices.size()},
                     {"type", type}});
            };
            attribute(0, "VEC3");
            attribute(12, "VEC3");
            attribute(24, "VEC3");
            j["accessors"][first]["min"] = batch.min;
            j["accessors"][first]["max"] = batch.max;
            Json attributes = {{"POSITION", first}, {"NORMAL", first + 1}, {"COLOR_0", first + 2}};
            if (batch.plane != Plane::None) {
                attributes["TEXCOORD_0"] = j["accessors"].size();
                attribute(36, "VEC2");
            }
            auto [mat, inserted] = usedMaterials.try_emplace(batch.material, usedMaterials.size());
            const size_t indices = j["accessors"].size();
            j["accessors"].push_back({{"bufferView", 1},
                                      {"byteOffset", exportedIndices * 4},
                                      {"count", batch.indices.size()},
                                      {"type", "SCALAR"},
                                      {"componentType", 5125}});
            primitives.push_back({{"attributes", std::move(attributes)},
                                  {"indices", indices},
                                  {"material", mat->second}});
            exportedVertices += batch.sourceVertices.size();
            exportedIndices += batch.indices.size();
            check(exportedVertices <= 24'000'000, "UV seams exceed export vertex budget");
            plan.batches.push_back(std::move(batch));
        }
        j["scenes"][0]["nodes"].push_back(j["nodes"].size());
        if (!primitives.empty()) {
            node["mesh"] = j["meshes"].size();
            j["meshes"].push_back({{"name", part.id}, {"primitives", std::move(primitives)}});
        }
        j["nodes"].push_back(std::move(node));
    }
    check(nextIndex == s.indices.size(), "untagged triangles");
    const uint64_t vertexBytes = exportedVertices * plan.vertexStride;
    const uint64_t indexBytes = exportedIndices * 4;
    j["bufferViews"] = Json::array({{{"buffer", 0},
                                     {"byteOffset", 0},
                                     {"byteLength", vertexBytes},
                                     {"byteStride", plan.vertexStride},
                                     {"target", 34962}},
                                    {{"buffer", 0},
                                     {"byteOffset", vertexBytes},
                                     {"byteLength", indexBytes},
                                     {"target", 34963}}});
    plan.binarySize = vertexBytes + indexBytes;
    for (const auto& [material, slot] : usedMaterials) {
        Json pbr = {{"metallicFactor", 0.0}, {"roughnessFactor", 1.0}};
        if (auto it = plan.textures.find(material); it != plan.textures.end()) {
            const Texture& t = it->second;
            auto image = j.contains("images") ? j["images"].size() : 0;
            j["images"].push_back({{"name", t.id},
                                   {"mimeType", "image/png"},
                                   {"bufferView", j["bufferViews"].size()}});
            j["textures"].push_back({{"name", t.id}, {"sampler", 0}, {"source", image}});
            j["bufferViews"].push_back(
                {{"buffer", 0}, {"byteOffset", plan.binarySize}, {"byteLength", t.png.size()}});
            plan.binarySize += (t.png.size() + 3) & ~size_t(3);
            pbr["baseColorTexture"] = {{"index", image}};
        }
        j["materials"][slot] = {{"name", materialNames[material]},
                                {"doubleSided", true},
                                {"pbrMetallicRoughness", std::move(pbr)}};
    }
    if (j.contains("textures"))
        j["samplers"] = Json::array(
            {{{"magFilter", 9729}, {"minFilter", 9987}, {"wrapS", 33648}, {"wrapT", 33648}}});
    j["buffers"] = Json::array({{{"byteLength", plan.binarySize}}});
    return plan;
}

void writeVertex(Words& out, const Vertex& v, const Batch& batch, const Texture* t, bool hasUV) {
    const double norm = std::hypot(double(v.nx), double(v.ny), double(v.nz));
    check(std::isfinite(norm) && norm > 0, "invalid vertex normal");
    out.putFloat(v.x);
    out.putFloat(v.y);
    out.putFloat(v.z);
    out.putFloat(float(v.nx / norm));
    out.putFloat(float(v.ny / norm));
    out.putFloat(float(v.nz / norm));
    const Color c{v.r, v.g, v.b};
    for (size_t k = 0; k < 3; ++k) {
        const float factor = t ? t->maxLinear[k] : 1.f;
        out.putFloat(factor > 0 ? linear(c[k]) / factor
                                : linear(luma(c)) / std::max(1e-20f, linear(luma(t->maxSrgb))));
    }
    if (hasUV) {
        const auto texcoord = t ? uv(v, batch.plane, *t) : std::array<float, 2>{};
        out.putFloat(texcoord[0]);
        out.putFloat(texcoord[1]);
    }
}
void writeFile(const Scene& scene, const Plan& plan, const fs::path& file) {
    auto json = plan.json.dump();
    while (json.size() % 4)
        json += ' ';
    const uint64_t fileSize = 28 + uint64_t(json.size()) + plan.binarySize;
    check(fileSize <= UINT32_MAX, "file exceeds GLB size limit");
    std::ofstream stream(file, std::ios::binary);
    stream.exceptions(std::ios::failbit | std::ios::badbit);
    Words out(stream);
    out.put(0x46546c67);
    out.put(2);
    out.put(uint32_t(fileSize));
    out.put(uint32_t(json.size()));
    out.put(0x4e4f534a);
    out.flush();
    stream.write(json.data(), std::streamsize(json.size()));
    out.put(uint32_t(plan.binarySize));
    out.put(0x004e4942);
    for (const auto& batch : plan.batches) {
        const auto it = plan.textures.find(batch.material);
        const Texture* t = it == plan.textures.end() ? nullptr : &it->second;
        for (auto src : batch.sourceVertices)
            writeVertex(out, scene.vertices[src], batch, t, !plan.textures.empty());
    }
    for (const auto& batch : plan.batches)
        for (auto local : batch.indices)
            out.put(local);
    out.flush();
    // bufferViews follow material ID order, even if the recipe listed swatches in another order.
    for (const auto& [material, t] : plan.textures) {
        if (std::none_of(plan.batches.begin(), plan.batches.end(),
                         [&](const Batch& b) { return b.material == material; }))
            continue;
        stream.write(reinterpret_cast<const char*>(t.png.data()), std::streamsize(t.png.size()));
        const auto pad = (4 - t.png.size() % 4) % 4;
        stream.write("\0\0\0", std::streamsize(pad));
    }
    stream.close();
}
} // namespace

void exportLand(const Recipe& recipe, const Scene& scene,
                const std::filesystem::path& destination) {
    const auto plan = makePlan(recipe, scene);
    const auto parent = destination.has_parent_path() ? destination.parent_path() : fs::path(".");
    fs::create_directories(parent);
    std::random_device entropy;
    fs::path staging;
    do {
        staging = parent / (".forge-land-export-" + std::to_string(entropy()));
    } while (!fs::create_directory(staging));
    try {
        writeFile(scene, plan, staging / "scene.glb");
        fs::rename(staging / "scene.glb", destination);
    } catch (...) {
        std::error_code ignored;
        fs::remove_all(staging, ignored);
        throw;
    }
    fs::remove(staging);
}
void exportLand(const Scene& scene, const std::filesystem::path& path) {
    exportLand(Recipe{}, scene, path);
}
} // namespace forge::land
