#include "LandMesh.hpp"

namespace forge::land::detail {
// Adjacent blocks share the outcrop's strike. The exposed cap dips with the hill;
// the broken side follows a joint. Extend below grade to meet a sloping bank.
void rockExposure(Scene& mesh, Vec3 foot, Vec3 slope, double size, double strike, Random& rng) {
    constexpr int sides = 13, layers = 5;
    const double angle = strike + rng.between(-.48, .48);
    const Vec3 axis{std::cos(angle), 0, std::sin(angle)}, across{-axis.z, 0, axis.x};
    const double length = size * rng.between(.98, 1.46), width = size * rng.between(.63, 1.1);
    const double dip = rng.between(-.13, .27), strikeDip = rng.between(-.10, .12);
    const auto mineral = mix({.30, .295, .27}, {.48, .46, .43}, rng.unit());
    const double joint = rng.between(-pi, pi);
    std::array<std::array<Vec3, sides>, layers> ring;
    for (int i = 0; i < sides; ++i) {
        const double a = 2 * pi * i / sides + rng.between(-.12, .12);
        const double radius = rng.between(.82, 1.15);
        const double x = length * radius * std::cos(a), z = width * radius * std::sin(a);
        const auto radial = plus(times(axis, x), times(across, z));
        const double groundRise =
            -(slope.x * radial.x + slope.z * radial.z) / std::max(.25, slope.y);
        const double tilt = .67 * std::clamp(groundRise, -size, size) + z * dip + x * strikeDip;
        const double broken = smooth(.54, .92, std::cos(a - joint));
        const double crown = rng.between(.49, .77) * size;
        const std::array<double, layers> spans{.84, 1., rng.between(.81, .99),
                                               rng.between(.54, .75) + .12 * broken,
                                               rng.between(.2, .38)};
        const std::array<double, layers> rises{-1.4 * size, -.06 * size,
                                               rng.between(.19, .37) * size, crown * .85, crown};
        for (int k = 0; k < layers; ++k) {
            const double displacement = spans[k];
            ring[k][i] = plus(
                foot, plus(times(radial, displacement), {0, tilt * displacement + rises[k], 0}));
        }
    }
    std::array<std::array<Vec3, sides>, layers> normals{};
    std::array<std::array<Vec3, sides>, layers - 1> faces{};
    for (int k = 0; k < layers - 1; ++k)
        for (int i = 0; i < sides; ++i) {
            const int j = (i + 1) % sides;
            const auto n =
                normalized(cross(minus(ring[k + 1][i], ring[k][i]), minus(ring[k][j], ring[k][i])));
            faces[k][i] = n;
            for (int layer : {k, k + 1})
                for (int ix : {i, j})
                    normals[layer][ix] = plus(normals[layer][ix], n);
        }
    auto finish = [&](int layer, int i, Vec3 face, double fracture) {
        const auto p = ring[layer][i];
        const auto rounded = normalized(normals[layer][i]);
        const auto n = normalized(mix(rounded, face, fracture));
        const auto moss =
            smooth(.36, .9, noise(p.x * 3.2, p.z * 3.2, 318)) * smooth(.2, .87, rounded.y);
        return vertex(mesh, p, n, mix(mineral, {.32, .34, .18}, moss * .71), Stone);
    };
    for (int k = 0; k < layers - 1; ++k)
        for (int i = 0; i < sides; ++i) {
            const int j = (i + 1) % sides;
            const double fracture =
                .06 + .37 * smooth(.65, .96, std::cos(2 * pi * i / sides - joint));
            const auto n = faces[k][i];
            const auto a = finish(k, i, n, fracture), b = finish(k + 1, i, n, fracture);
            const auto c = finish(k + 1, j, n, fracture), d = finish(k, j, n, fracture);
            face(mesh, a, b, c);
            face(mesh, a, c, d);
        }
    const auto center = plus(foot, {0, size * .64, 0});
    const auto hub = vertex(mesh, center, slope, mineral, Stone);
    for (int i = 0; i < sides; ++i) {
        const auto a = finish(layers - 1, i, slope, .5);
        const auto b = finish(layers - 1, (i + 1) % sides, slope, .5);
        face(mesh, hub, b, a);
    }
}
} // namespace forge::land::detail
