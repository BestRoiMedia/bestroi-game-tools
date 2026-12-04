#include "Review.hpp"
#include <algorithm>
#include <cmath>
#include <limits>

namespace forge::land {
namespace {
Vec3 subtract(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
Vec3 cross(Vec3 a, Vec3 b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
double dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec3 position(const Vertex& v) { return {v.x, v.y, v.z}; }
} // namespace
std::optional<SurfaceHit> pickSurface(const Scene& scene, const Camera& camera, double aspect,
                                      double u, double v, std::string_view onlyFeature) {
    if (!(aspect > 0 && u >= 0 && u <= 1 && v >= 0 && v <= 1))
        return {};
    const Vec3 ray = cameraRay(camera, aspect, u, v);
    const Vec3 forward = cameraRay(camera, aspect, .5, .5);
    const double near = .035 / dot(forward, ray); // same optical near plane as the renderer
    double closest = std::numeric_limits<double>::infinity();
    size_t first = 0;
    size_t begin = 0, end = scene.indices.size();
    if (!onlyFeature.empty()) {
        const auto part = std::find_if(scene.parts.begin(), scene.parts.end(),
                                       [&](const Part& p) { return p.id == onlyFeature; });
        if (part == scene.parts.end())
            return {};
        begin = part->firstIndex;
        end = begin + part->indexCount;
    }
    for (size_t i = begin; i + 2 < end; i += 3) {
        // Möller–Trumbore with both winding directions, matching raster culling.
        const Vec3 a = position(scene.vertices[scene.indices[i]]);
        const Vec3 e1 = subtract(position(scene.vertices[scene.indices[i + 1]]), a);
        const Vec3 e2 = subtract(position(scene.vertices[scene.indices[i + 2]]), a);
        const Vec3 p = cross(ray, e2);
        const double det = dot(e1, p);
        if (std::abs(det) < 1e-12)
            continue;
        const Vec3 d = subtract(camera.eye, a);
        const double beta = dot(d, p) / det;
        if (beta < 0 || beta > 1)
            continue;
        const Vec3 q = cross(d, e1);
        const double gamma = dot(ray, q) / det;
        if (gamma < 0 || beta + gamma > 1)
            continue;
        const double t = dot(e2, q) / det;
        if (t >= near && t < closest) {
            closest = t;
            first = i;
        }
    }
    if (!std::isfinite(closest))
        return {};
    SurfaceHit hit{{},
                   {camera.eye.x + ray.x * closest, camera.eye.y + ray.y * closest,
                    camera.eye.z + ray.z * closest},
                   scene.vertices[scene.indices[first]].material};
    for (const auto& part : scene.parts) {
        if (first >= part.firstIndex && first - part.firstIndex < part.indexCount) {
            hit.feature = part.id;
            break;
        }
    }
    return hit;
}
} // namespace forge::land
