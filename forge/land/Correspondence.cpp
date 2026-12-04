#include "Review.hpp"
#include "LandMesh.hpp"
#include <algorithm>
#include <cmath>
#include <numbers>
#include <stdexcept>
namespace forge::land {
namespace {
Vec3 add(Vec3 a, Vec3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
Vec3 sub(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3 mul(Vec3 a, double s) { return {a.x * s, a.y * s, a.z * s}; }
double dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3 cross(Vec3 a, Vec3 b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
Vec3 unit(Vec3 a) { return mul(a, 1 / std::sqrt(dot(a, a))); }
struct Basis {
    Vec3 forward, right, up;
    double halfTan;
};
Basis basis(const Camera& c) {
    const auto f = unit(sub(c.target, c.eye));
    const auto r = unit(cross({0, 1, 0}, f));
    return {f, r, cross(f, r), std::tan(c.fov * std::numbers::pi / 360.0)};
}
} // namespace
Vec3 anchorWorld(const Recipe& r, const std::string& id, const std::string& anchor) {
    return anchorWorld(detail::Surface(r), id, anchor);
}
Vec3 anchorWorld(const detail::Surface& surface, const std::string& id, const std::string& anchor) {
    const auto& r = surface.recipe;
    auto ground = [&](Point p) { return Vec3{p.x, surface.height(p), p.z}; };
    for (const auto& h : r.ridges)
        if (h.id == id)
            return ground(h.center);
    for (const auto& t : r.cedars)
        if (t.id == id) {
            Vec3 p{t.at.x, surface.height(t.at, detail::SurfaceStage::Graded), t.at.z};
            if (anchor == "tip")
                p = add(p, {t.lean.x, t.height, t.lean.z});
            return p;
        }
    for (const auto* group : {&r.gates, &r.halls})
        for (const auto& gate : *group)
            if (gate.id == id) {
                auto p = ground(gate.at);
                if (anchor == "lintel" || anchor == "eaves")
                    p.y += gate.height;
                return p;
            }
    for (const auto* group : {&r.groves, &r.outcrops, &r.grass})
        for (const auto& patch : *group)
            if (patch.id == id)
                return ground(patch.center);
    for (size_t i = 0; i < r.routes.size(); ++i) {
        const auto& path = r.routes[i];
        if (path.id == id) {
            if (anchor == "start")
                return ground(path.points.front());
            if (anchor == "end")
                return ground(path.points.back());
            if (anchor.starts_with("point:"))
                return ground(path.points.at(std::stoul(anchor.substr(6))));
            const auto& nodes = surface.path(i);
            return ground(detail::sample(nodes, nodes.back().s * 0.5));
        }
    }
    throw std::invalid_argument("unknown land feature " + id);
}
std::optional<Projection> project(const Camera& c, Vec3 world, double aspect) {
    const auto b = basis(c);
    const auto delta = sub(world, c.eye);
    const double z = dot(delta, b.forward);
    if (z <= 0.001)
        return std::nullopt;
    return Projection{0.5 + 0.5 * dot(delta, b.right) / (z * b.halfTan * aspect),
                      0.5 - 0.5 * dot(delta, b.up) / (z * b.halfTan), z};
}
Vec3 cameraRay(const Camera& c, double aspect, double u, double v) {
    const auto b = basis(c);
    return unit(add(b.forward, add(mul(b.right, (u * 2 - 1) * b.halfTan * aspect),
                                   mul(b.up, (1 - v * 2) * b.halfTan))));
}
} // namespace forge::land
