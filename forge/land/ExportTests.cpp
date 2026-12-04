#include "Swatches.hpp"
#define CGLTF_IMPLEMENTATION
#include "cgltf.h"

#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <memory>
#include <random>
#include <set>
#include <stdexcept>

using namespace forge::land;
namespace fs = std::filesystem;
namespace {
void require(bool value, const std::string& message) {
    if (!value)
        throw std::runtime_error(message);
}
void close(float v, float expected, const std::string& message) {
    require(std::isfinite(v) && std::abs(v - expected) < 1e-5f, message);
}
void sourceImage(const fs::path& path) {
    SwatchImage swatch;
    swatch.rgba.resize(tilePixels * tilePixels * 4);
    for (int y = 0; y < tilePixels; ++y)
        for (int x = 0; x < tilePixels; ++x) {
            auto* p = swatch.rgba.data() + 4 * (y * tilePixels + x);
            int v = (x / 8 + y / 13) % 2 ? 100 : 188;
            p[0] = uint8_t(v);
            p[1] = uint8_t(v - 18);
            p[2] = uint8_t(v - 25);
            p[3] = 255;
            if (x >= tilePixels / 2)
                p[0] = p[1] = p[2] = 170;
        }
    const auto bytes = swatchPng(swatch);
    std::ofstream out(path, std::ios::binary);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.write(reinterpret_cast<const char*>(bytes.data()), std::streamsize(bytes.size()));
}
using Model = std::unique_ptr<cgltf_data, decltype(&cgltf_free)>;
Model read(const fs::path& file) {
    cgltf_options options{};
    cgltf_data* raw = nullptr;
    require(cgltf_parse_file(&options, file.c_str(), &raw) == cgltf_result_success, "parse GLB");
    Model model(raw, cgltf_free);
    require(cgltf_load_buffers(&options, raw, file.c_str()) == cgltf_result_success,
            "load GLB chunks");
    require(cgltf_validate(raw) == cgltf_result_success, "validate GLB");
    return model;
}
void checkImage(const cgltf_image& img) {
    require(img.buffer_view && !img.uri && std::string(img.mime_type) == "image/png",
            "self-contained PNG");
    const auto* bytes = cgltf_buffer_view_data(img.buffer_view);
    auto data = CFDataCreate(kCFAllocatorDefault, bytes, img.buffer_view->size);
    auto src = CGImageSourceCreateWithData(data, nullptr);
    CFRelease(data);
    require(src != nullptr, "embedded PNG source");
    auto image = CGImageSourceCreateImageAtIndex(src, 0, nullptr);
    CFRelease(src);
    require(image != nullptr, "embedded PNG decode");
    require(CGImageGetWidth(image) == tilePixels && CGImageGetHeight(image) == tilePixels,
            "processed tile dimensions");
    std::vector<uint8_t> rgba(tilePixels * tilePixels * 4);
    auto cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    auto ctx = CGBitmapContextCreate(rgba.data(), tilePixels, tilePixels, 8, tilePixels * 4, cs,
                                     CGBitmapInfo(kCGBitmapByteOrder32Big) |
                                         CGBitmapInfo(kCGImageAlphaPremultipliedLast));
    CGColorSpaceRelease(cs);
    require(ctx != nullptr, "decode texture samples");
    CGContextDrawImage(ctx, CGRectMake(0, 0, tilePixels, tilePixels), image);
    CGContextRelease(ctx);
    CGImageRelease(image);
    int low = 255, high = 0;
    for (size_t i = 0; i < rgba.size(); i += 4) {
        low = std::min(low, int(rgba[i]));
        high = std::max(high, int(rgba[i]));
    }
    if (std::string(img.name) == "wood") {
        require(high - low <= 2 && low >= 114 && high <= 123,
                "flat neutral swatch lost its base paint");
    } else {
        require(high - low >= 25, "patterned swatch lost its reference detail");
    }
}
void run(const fs::path& dir) {
    const fs::path reference = dir / "detail.png", file = dir / "export.glb";
    sourceImage(reference);
    Recipe recipe;
    recipe.references.push_back({"src", "eye", reference});
    // Reverse material ID order to catch mismatches between BIN order and JSON bufferViews.
    recipe.swatches = {{"wood", "src", Timber, .5, 0, 1, .25, 2},
                       {"grit", "src", Road, 0, 0, .5, 1, 1}};
    Scene scene;
    auto triangle = [&](Material mat, std::array<float, 3> n,
                        std::array<std::array<float, 3>, 3> xyz) {
        for (auto p : xyz) {
            const float factor = scene.indices.size() % 3 ? 1.f : .5f;
            scene.indices.push_back(uint32_t(scene.vertices.size()));
            scene.vertices.push_back({p[0], p[1], p[2], n[0], n[1], n[2], .5f * factor,
                                      .4f * factor, .2f * factor, mat});
        }
    };
    triangle(Timber, {0, 0, 1}, {{{2, 2, 4}, {3, 2, 4}, {2, 3, 4}}});
    triangle(Timber, {1, 0, 0}, {{{2, 2, 4}, {2, 3, 4}, {2, 2, 5}}});
    triangle(Plaster, {0, 1, 0}, {{{4, 1, 6}, {5, 1, 6}, {4, 1, 7}}});
    scene.parts.push_back({"hall", 0, 9});
    triangle(Road, {0, 1, 0}, {{{1, 1, 2}, {2, 1, 2}, {1, 1, 3}}});
    scene.parts.push_back({"lane", 9, 3});
    exportLand(recipe, scene, file);
    const auto model = read(file);
    require(model->nodes_count == 2 && std::string(model->nodes[0].name) == "hall" &&
                std::string(model->nodes[1].name) == "lane",
            "feature nodes");
    require(model->images_count == 2 && model->textures_count == 2 && model->materials_count == 3,
            "material batching");
    for (size_t i = 0; i < model->images_count; ++i)
        checkImage(model->images[i]);
    std::set<std::string> covered;
    for (size_t n = 0; n < model->nodes_count; ++n) {
        const auto* mesh = model->nodes[n].mesh;
        for (size_t i = 0; i < mesh->primitives_count; ++i) {
            const auto& p = mesh->primitives[i];
            const std::string mat = p.material->name;
            require(p.material->double_sided && p.indices->count == 3,
                    "indexed double-sided primitive");
            const auto* colors = cgltf_find_accessor(&p, cgltf_attribute_type_color, 0);
            float c[3]{};
            require(cgltf_accessor_read_float(colors, 0, c, 3), "read vertex color");
            for (const auto value : c)
                require(std::isfinite(value) && value >= 0 && value <= 1, "legal vertex factor");
            const auto* uv = cgltf_find_accessor(&p, cgltf_attribute_type_texcoord, 0);
            const auto* t = p.material->pbr_metallic_roughness.base_color_texture.texture;
            if (mat == "plaster") {
                require(!uv && !t, "unswatched plaster fallback");
                close(c[0], .050876f, "linear unswatched paint");
                covered.insert(mat);
                continue;
            }
            require(uv && t && t->sampler->wrap_s == cgltf_wrap_mode_mirrored_repeat &&
                        t->sampler->wrap_t == cgltf_wrap_mode_mirrored_repeat,
                    "UVs and mirrored sampler");
            float v[2];
            require(cgltf_accessor_read_float(uv, 0, v, 2), "read UV");
            if (mat == "timber") {
                require(std::string(t->image->name) == "wood", "wrong timber texture");
                float normal[3];
                require(cgltf_accessor_read_float(
                            cgltf_find_accessor(&p, cgltf_attribute_type_normal, 0), 0, normal, 3),
                        "read normal");
                close(v[0], normal[0] > 0.5f ? 2.f : 1.f, "dominant-axis wood U");
                close(v[1], -2, "vertical texture aspect and scale");
                covered.insert(normal[0] > 0.5f ? "wood_side" : "wood_front");
            } else {
                require(mat == "road" && std::string(t->image->name) == "grit",
                        "wrong road texture");
                close(v[0], .961f + 2 * .276f, "ground-plane U");
                close(v[1], (.961f * 2 - .276f) * .5f, "ground-plane V");
                covered.insert(mat);
            }
        }
    }
    require(covered == std::set<std::string>{"wood_side", "wood_front", "road", "plaster"},
            "material coverage");
    exportLand(scene, file);
    const auto fallback = read(file);
    require(fallback->images_count == 0 && fallback->nodes_count == 2, "texture-free overload");

    scene.indices[0] = UINT32_MAX;
    bool rejected = false;
    try {
        exportLand(scene, file);
    } catch (const std::invalid_argument&) {
        rejected = true;
    }
    require(rejected && read(file)->nodes_count == 2, "preserve valid file on export failure");
}
} // namespace
int main() {
    fs::path dir;
    std::random_device entropy;
    do {
        dir = fs::temp_directory_path() / ("forge-land-glb-" + std::to_string(entropy()));
    } while (!fs::create_directory(dir));
    try {
        run(dir);
        fs::remove_all(dir);
        return 0;
    } catch (const std::exception& e) {
        fs::remove_all(dir);
        std::cerr << e.what() << '\n';
        return 1;
    }
}
