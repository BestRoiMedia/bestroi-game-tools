#include "LandMesh.hpp"

namespace forge::land::detail {
namespace {
Vec3 bearing(double angle) { return {std::cos(angle), 0, std::sin(angle)}; }

// Taper a branch along its changing tangent. Transport the ring around the bend so
// that the wood stays continuous when a bough turns upward.
void bough(Scene& scene, Vec3 start, Vec3 elbow, Vec3 end, double radius, Vec3 bark) {
    constexpr int sides = 6;
    const Vec3 across = normalized(cross(minus(end, start), {0, 0, 1}));
    const auto first = uint32_t(scene.vertices.size());
    const std::array<Vec3, 3> points{start, elbow, end};
    constexpr std::array<double, 3> taper{1., .70, .24};
    for (int j = 0; j < 3; ++j) {
        const Vec3 along =
            normalized(minus(points[std::min(j + 1, 2)], points[std::max(j - 1, 0)]));
        const Vec3 perpendicular = normalized(cross(along, across));
        const Vec3 side = normalized(cross(perpendicular, along));
        for (int i = 0; i < sides; ++i) {
            const double angle = (2 * pi / sides) * i;
            const Vec3 n =
                plus(times(side, std::cos(angle)), times(perpendicular, std::sin(angle)));
            vertex(scene, plus(points[j], times(n, radius * taper[j])), n, bark, Bark);
            if (j == 0)
                continue;
            const auto a = first + (j - 1) * sides + i;
            const auto b = first + (j - 1) * sides + (i + 1) % sides;
            face(scene, a, b, a + sides);
            face(scene, a + sides, b, b + sides);
        }
    }
}

void leaf(Scene& scene, Vec3 stem, Vec3 direction, double length, Vec3 color) {
    const Vec3 side = normalized(cross(direction, {0, 1, 0}));
    const Vec3 n = normalized(cross(side, direction));
    const Vec3 tip = plus(plus(stem, times(direction, length)), {0, -.21 * length, 0});
    const Vec3 rib = plus(mix(stem, tip, .48), {0, .10 * length, 0});
    const Vec3 offset = times(side, length * .32);
    const auto a = vertex(scene, stem, n, times(color, .77), Leaves);
    vertex(scene, minus(rib, offset), normalized(plus(n, times(side, -.32))), color, Leaves);
    vertex(scene, rib, n, times(color, 1.08), Leaves);
    vertex(scene, plus(rib, offset), normalized(plus(n, times(side, .32))), color, Leaves);
    vertex(scene, tip, n, times(color, .96), Leaves);
    face(scene, a, a + 1, a + 2);
    face(scene, a, a + 2, a + 3);
    face(scene, a + 1, a + 4, a + 2);
    face(scene, a + 2, a + 4, a + 3);
}

void foliage(Scene& scene, Vec3 center, Vec3 outward, double scale, Vec3 color, Random& rng) {
    // Successive branchlets overlap in three dimensions. Individual glancing leaves
    // break up the outline; the open spaces also transmit sunlight to the ground.
    const double phase = rng.between(0, 2 * pi);
    for (int twig = 0; twig < 10; ++twig) {
        Vec3 d = normalized(plus(bearing(phase + twig * 2.39996 + rng.between(-.35, .35)),
                                 {outward.x * .50, rng.between(-.68, .87), outward.z * .50}));
        const auto end = plus(center, times(d, scale * rng.between(.66, 1.2)));
        const auto elbow = plus(mix(center, end, .53), {0, .10 * scale, 0});
        bough(scene, center, elbow, end, .009 * scale, {.37, .30, .21});
        const Vec3 side = normalized(cross(d, {0, 1, 0}));
        Vec3 twigColor = times(color, rng.between(.85, 1.13));
        for (int pair = 0; pair < 6; ++pair) {
            const double t = .26 + .68 * pair / 5.;
            const auto stem =
                t < .53 ? mix(center, elbow, t / .53) : mix(elbow, end, (t - .53) / .47);
            for (int sign : {-1, 1}) {
                auto dir = plus(times(d, .56), times(side, sign * rng.between(.70, 1.15)));
                dir.y += rng.between(-.65, .28);
                leaf(scene, stem, normalized(dir), scale * rng.between(.24, .47),
                     times(twigColor, rng.between(.91, 1.08)));
            }
        }
    }
}
} // namespace

void broadleafTree(Scene& scene, Vec3 base, double h, double autumn, Random& rng) {
    const double phase = rng.between(0, 2 * pi);
    const auto sway = bearing(phase);
    const auto trunk = [&](double t) {
        return plus(plus(base, {0, h * t, 0}),
                    times(sway, h * (.07 * t * t + .025 * std::sin(t * 4.2))));
    };
    const Vec3 bark = mix({.31, .28, .23}, {.44, .40, .32}, rng.unit());
    const Vec3 green = mix({.24, .34, .13}, {.40, .46, .19}, rng.unit());
    const Vec3 fall = mix({.66, .31, .095}, {.78, .60, .19}, rng.unit());
    const double change = std::clamp(autumn * rng.between(.62, 1.30), 0., 1.);
    bough(scene, trunk(0), trunk(.30), trunk(.70), h * .027, bark);
    for (int limb = 0; limb < 10; ++limb) {
        const double t = double(limb) / 9;
        const auto d = bearing(phase + limb * 2.39996 + rng.between(-.24, .24));
        const auto start = trunk(.19 + .52 * t);
        const double spread = h * (.42 - .22 * t) * rng.between(.80, 1.10);
        const auto elbow = plus(plus(start, times(d, spread * .42)), {0, h * (.11 + .05 * t), 0});
        const auto end = plus(plus(elbow, times(d, spread * .58)), {0, h * (.12 + .10 * t), 0});
        bough(scene, start, elbow, end, h * (.016 - .009 * t), bark);
        const double angle = std::atan2(d.z, d.x);
        for (int branch = 0; branch < 4; ++branch) {
            const auto fork = mix(elbow, end, .18 + .23 * branch);
            const auto heading = bearing(angle + (branch % 2 ? 1 : -1) * rng.between(.34, 1.35));
            const auto outer = plus(plus(fork, times(heading, h * rng.between(.075, .17))),
                                    {0, h * rng.between(.07, .14), 0});
            bough(scene, fork, plus(mix(fork, outer, .60), {0, -.02 * h, 0}), outer, h * .006,
                  bark);
            const auto color = mix(green, fall, smooth(.0, 1., change + rng.between(-.14, .14)));
            foliage(scene, outer, heading, h * rng.between(.072, .11), color, rng);
        }
    }
}
} // namespace forge::land::detail
