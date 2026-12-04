#pragma once
#include "forge/Core.hpp"
#include <array>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace forge::land {
struct Point {
    double x{}, z{};
};
struct Terrain {
    std::string id;
    double width{}, depth{}, spacing{};
    uint32_t seed{};
};
struct Ridge {
    std::string id;
    Point center, radii;
    double height{}, ruggedness{};
};
struct Route {
    std::string id;
    bool trail{};
    double width{};
    std::vector<Point> points;
    double wear{0.5};
};
struct Cedar {
    std::string id;
    Point at;
    double height{};
    Point lean;
}; // tip offset in metres
struct Patch {
    std::string id;
    Point center, radii;
    unsigned count{};
    double size{};
    bool deciduous{};
    double autumn{};
}; // size = typical height m
struct Gate {
    std::string id;
    Point at;
    double width{}, height{}, yaw{};
    std::optional<std::array<double, 2>> walls; // left and right flanking wall lengths in metres
}; // yaw 0 spans X
struct Camera {
    std::string id;
    Vec3 eye, target;
    double fov{};
}; // vertical FOV deg, Y up, +Z forward
struct Reference {
    std::string id, camera;
    std::filesystem::path image;
}; // resolved against recipe
struct Swatch {
    std::string id, reference;
    uint32_t material;
    double u0{}, v0{}, u1{}, v1{}, scale{};
    bool rectifyGround{};
};
struct Pin {
    std::string id, reference, feature, anchor;
    double u{}, v{}, tolerance{};
};
struct Daylight {
    std::string id;
    Vec3 direction{-.55, .34, .76}; // from the surface toward the sun, Y up
    double sunlight{1}, skyFill{1}, bounce{1};
};
struct Wind {
    std::string id;
    Point direction{1, 0}; // normalized horizontal direction of travel
    double strength{};     // 0 = still air, 1 = strongest bend
};
struct Recipe {
    std::string id;
    Terrain terrain;
    std::vector<Ridge> ridges;
    std::vector<Route> routes;
    std::vector<Cedar> cedars;
    std::vector<Patch> groves, outcrops, grass;
    std::vector<Gate> gates, halls;
    std::vector<Camera> cameras;
    std::vector<Reference> references;
    std::vector<Pin> pins;
    std::vector<Swatch> swatches;
    Daylight daylight;
    Wind wind;
};
enum Material : uint32_t {
    Ground,
    Road,
    Grass,
    Bark,
    Needles,
    Stone,
    Timber,
    Tile,
    Plaster,
    Leaves,
    ActorAlbedo
};
struct Vertex {
    float x, y, z, nx, ny, nz, r, g, b;
    uint32_t material;
}; // colors in sRGB
struct Part {
    std::string id;
    size_t firstIndex{}, indexCount{};
};
struct Scene {
    std::vector<Vertex> vertices;
    std::vector<uint32_t> indices;
    std::vector<Part> parts;
    // Vertex ranges sharing one grass root. Only needed for wind-enabled sites.
    struct GrassRoot {
        size_t first, end;
        float y;
    };
    std::vector<GrassRoot> grassRoots;
};
Recipe loadRecipe(const std::filesystem::path& path);
double heightAt(const Recipe&, Point);
double routeLength(const Route&);
Point sampleRoute(const Route&, double distance); // distance along smoothed centerline in metres
Scene buildScene(const Recipe&);
void exportLand(const Scene&, const std::filesystem::path&);
void exportLand(const Recipe&, const Scene&, const std::filesystem::path&);
struct RenderOptions {
    int width{960}, height{540}, fps{24};
    double seconds{12}, eyeHeight{1.65};
    double startSeconds{};
    int movieFrames(bool walk) const;
};
// Uploads the fixed landscape and sky visibility once. Draw returns top-down
// BGRA8 pixels valid until the next frame. Overlay vertices share landscape
// coordinates and lighting. ActorAlbedo vertices use the provided texture and
// per-vertex UVs, which may omit an untextured tail of the vertex buffer.
class FrameRenderer {
  public:
    FrameRenderer(const Recipe&, const Scene&, int width, int height,
                  const std::filesystem::path& albedo = {});
    ~FrameRenderer();
    const std::vector<uint8_t>& draw(const Camera&, const Scene& overlay,
                                     std::span<const std::array<float, 2>> uvs = {});
    const std::vector<uint8_t>& draw(const Camera&, const Scene& overlay,
                                     std::span<const std::array<float, 2>> uvs, double seconds);

  private:
    struct Impl;
    std::unique_ptr<Impl> impl;
};
void renderStill(const Recipe&, const Scene&, const Camera&, const RenderOptions&,
                 const std::filesystem::path&);
void renderWalk(const Recipe&, const Scene&, const Route&, const Camera& startingView,
                const RenderOptions&, const std::filesystem::path&,
                const std::filesystem::path& firstFramePNG = {});
void renderStationary(const Recipe&, const Scene&, const Camera&, const RenderOptions&,
                      const std::filesystem::path&, const std::filesystem::path& firstFramePNG);
int runLand(int argc, char** argv); // arguments after "forge land"
} // namespace forge::land
