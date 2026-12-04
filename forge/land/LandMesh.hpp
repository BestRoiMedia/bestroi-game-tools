#pragma once
#include "Land.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

namespace forge::land::detail {
constexpr double pi = 3.14159265358979323846;
inline double smooth(double a, double b, double x) {
    const double t = std::clamp((x - a) / (b - a), 0., 1.);
    return t * t * (3. - 2. * t);
}
inline Vec3 plus(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 minus(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 times(Vec3 a, double s) { return {a.x * s, a.y * s, a.z * s}; }
inline Vec3 mix(Vec3 a, Vec3 b, double t) { return plus(a, times(minus(b, a), t)); }
inline Vec3 cross(Vec3 a, Vec3 b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline Vec3 normalized(Vec3 a) {
    const double length = std::sqrt(a.x * a.x + a.y * a.y + a.z * a.z);
    return length > 1e-12 ? times(a, 1. / length) : Vec3{0, 1, 0};
}
inline double distance(Point a, Point b) { return std::hypot(a.x - b.x, a.z - b.z); }
inline uint32_t hash(uint32_t v) {
    v ^= v >> 16;
    v *= 0x7feb352du;
    v ^= v >> 15;
    v *= 0x846ca68bu;
    return v ^ (v >> 16);
}
inline uint32_t featureSeed(uint32_t seed, const std::string& id) {
    uint32_t h = 2166136261u ^ seed;
    for (unsigned char c : id)
        h = (h ^ c) * 16777619u;
    return hash(h);
}
struct Random {
    uint32_t state;
    double unit() {
        state += 0x9e3779b9u;
        return hash(state) / 4294967296.;
    }
    double between(double a, double b) { return std::lerp(a, b, unit()); }
};
inline double noise(double x, double z, uint32_t seed) {
    const double ix = std::floor(x), iz = std::floor(z);
    const auto x0 = static_cast<uint32_t>(static_cast<int64_t>(ix));
    const auto z0 = static_cast<uint32_t>(static_cast<int64_t>(iz));
    auto corner = [&](unsigned dx, unsigned dz) {
        return hash(seed ^ ((x0 + dx) * 0x9e3779b9u) ^ ((z0 + dz) * 0x85ebca6bu)) / 4294967296.;
    };
    const double fx = smooth(0, 1, x - ix), fz = smooth(0, 1, z - iz);
    return std::lerp(std::lerp(corner(0, 0), corner(1, 0), fx),
                     std::lerp(corner(0, 1), corner(1, 1), fx), fz);
}
inline uint32_t vertex(Scene& mesh, Vec3 p, Vec3 n, Vec3 c, Material m) {
    if (mesh.vertices.size() >= 12000000)
        throw std::runtime_error("landscape vertex budget exceeded");
    n = normalized(n);
    mesh.vertices.push_back({float(p.x), float(p.y), float(p.z), float(n.x), float(n.y), float(n.z),
                             float(std::clamp(c.x, 0., 1.)), float(std::clamp(c.y, 0., 1.)),
                             float(std::clamp(c.z, 0., 1.)), m});
    return uint32_t(mesh.vertices.size() - 1);
}
inline void face(Scene& mesh, uint32_t a, uint32_t b, uint32_t c) {
    mesh.indices.insert(mesh.indices.end(), {a, b, c});
}
inline void quad(Scene& mesh, Vec3 a, Vec3 b, Vec3 c, Vec3 d, Vec3 col, Material mat) {
    const auto normal = normalized(cross(minus(b, a), minus(c, a)));
    const auto i = vertex(mesh, a, normal, col, mat);
    vertex(mesh, b, normal, col, mat);
    vertex(mesh, c, normal, col, mat);
    vertex(mesh, d, normal, col, mat);
    face(mesh, i, i + 1, i + 2);
    face(mesh, i, i + 2, i + 3);
}
struct PathNode {
    Point p;
    double s, grade;
};
std::vector<PathNode> routeNodes(const Route&);
Point sample(const std::vector<PathNode>&, double distance);
struct PreparedRoute {
    std::vector<PathNode> nodes;
    double width;
    bool trail;
    double wear;
};
struct RoadHit {
    double distance = 1.e20, halfWidth = 1, along = 0, grade = 0, edge = 1.e20;
    bool trail = false;
    double wear = .5;
};
enum class SurfaceStage { Graded, Worn };
class Surface {
  public:
    explicit Surface(const Recipe& recipe);
    void makeGrid();
    const std::vector<PathNode>& path(size_t routeIndex) const {
        return routes.at(routeIndex).nodes;
    }
    double height(Point p, SurfaceStage stage = SurfaceStage::Worn) const;
    Vec3 normal(Point p) const;
    RoadHit nearest(Point p) const;
    const Recipe& recipe;
    int nx, nz;
    double dx, dz;
    Point pos(int x, int z) const;
    double gridHeight(int x, int z, SurfaceStage stage = SurfaceStage::Worn) const;

  private:
    std::vector<float> grid;
    std::vector<PreparedRoute> routes;
    double sampledHeight(Point p, SurfaceStage stage) const;
    double raw(Point p, bool relief) const;
};
void rockExposure(Scene&, Vec3 foot, Vec3 slope, double size, double strike, Random&);
void broadleafTree(Scene&, Vec3 base, double height, double autumn, Random&);
void vegetation(const Recipe&, const Surface&, Scene&);
} // namespace forge::land::detail
