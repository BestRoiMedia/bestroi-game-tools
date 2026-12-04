#include "LandDressing.hpp"
#include "LandMesh.hpp"

namespace forge::land::detail {
namespace {
Vec3 horizontal(double angle) { return {std::cos(angle), 0, std::sin(angle)}; }
Point place(const Patch& patch, Random& random) {
    const double theta = random.between(0, 2 * pi), radial = std::sqrt(random.unit());
    return {patch.center.x + patch.radii.x * radial * std::cos(theta),
            patch.center.z + patch.radii.z * radial * std::sin(theta)};
}
bool inTerrain(const Surface& s, Point p) {
    return std::abs(p.x) < s.recipe.terrain.width * .5 &&
           std::abs(p.z) < s.recipe.terrain.depth * .5;
}
struct Section {
    Vec3 p;
    double radius;
};
void limb(Scene& scene, const std::vector<Section>& sections, int sides, Vec3 col, Material mat,
          double flute = .06) {
    const uint32_t first = uint32_t(scene.vertices.size());
    for (size_t j = 0; j < sections.size(); ++j) {
        const auto& ring = sections[j];
        const Vec3 tangent = normalized(
            minus(sections[std::min(j + 1, sections.size() - 1)].p, sections[j ? j - 1 : 0].p));
        const Vec3 a =
            normalized(cross(tangent, std::abs(tangent.z) < .87 ? Vec3{0, 0, 1} : Vec3{1, 0, 0}));
        const Vec3 b = normalized(cross(tangent, a));
        for (int k = 0; k < sides; ++k) {
            const double t = 2 * pi * k / sides;
            Vec3 n = plus(times(a, std::cos(t)), times(b, std::sin(t)));
            double grain = std::sin(7 * t + .37 * j) * .56 + .44 * std::cos(3 * t + .7);
            double r = ring.radius * (1 + flute * grain);
            vertex(scene, plus(ring.p, times(n, r)), n, times(col, 1 + grain * .19), mat);
            if (j) {
                uint32_t k0 = first + uint32_t((j - 1) * sides + k),
                         k1 = first + uint32_t((j - 1) * sides + (k + 1) % sides);
                face(scene, k0, k1, k0 + sides);
                face(scene, k0 + sides, k1, k1 + sides);
            }
        }
    }
}

// A needle spray has a drooping spine and jagged lateral fans. Folds shade
// independently and leave irregular gaps between neighboring branch tips.
void spray(Scene& scene, Vec3 root, Vec3 direction, double length, double width, Vec3 col,
           Random& rng, int pairs) {
    if (pairs >= 7) {
        // A sugi branchlet is a green axis with short awl-covered shoots on all
        // sides. Their foreshortened, uneven outlines also form the canopy shadow.
        const Vec3 axis = normalized(direction), side = normalized(cross(axis, {0, 1, 0}));
        const Vec3 up = normalized(cross(side, axis));
        const double bend = length * rng.between(-.15, .06);
        auto spine = [&](double t) {
            return plus(
                plus(root, times(axis, length * t)),
                plus(times(up, bend * t * t), times(side, .033 * length * std::sin(pi * t))));
        };
        limb(scene, {{root, width * .056}, {spine(.48), width * .038}, {spine(1.), width * .010}},
             3, times(col, .75), Needles);
        const int shoots = 14;
        double roll = rng.between(-pi, pi);
        for (int i = 0; i < shoots; ++i) {
            const double t = (i + rng.between(.1, .8)) / shoots;
            roll += rng.between(2.1, 2.7);
            Vec3 radial = plus(times(side, std::cos(roll)), times(up, .62 * std::sin(roll)));
            const Vec3 shoot = normalized(plus(times(axis, rng.between(.38, .88)), radial));
            const Vec3 across = normalized(cross(shoot, axis));
            const double len = width * (.6 + 1.35 * std::sin(pi * t)) * rng.between(.62, 1.23);
            const double girth = std::min(len * .21, length * .048);
            const auto shade = times(col, rng.between(.68, 1.16));
            uint32_t left{}, right{};
            for (int j = 0; j <= 6; ++j) {
                const double u = j / 6.;
                const Vec3 mid = plus(plus(spine(t), times(shoot, len * u)),
                                      times(up, len * (.10 * std::sin(pi * u) - .06 * u * u)));
                const double spread = girth * (.04 + std::sin(pi * std::pow(u, .62)));
                const auto a = vertex(scene, plus(mid, times(across, -spread * (j % 2 ? 1. : .56))),
                                      normalized(plus(up, times(across, -.62))),
                                      times(shade, .69 + .47 * u), Needles);
                const auto b = vertex(scene, plus(mid, times(across, spread * (j % 2 ? .57 : 1.))),
                                      normalized(plus(up, times(across, .62))),
                                      times(shade, .85 + .32 * u), Needles);
                if (j) {
                    face(scene, left, right, a);
                    face(scene, a, right, b);
                }
                left = a;
                right = b;
            }
        }
        return;
    }
    const Vec3 lateral = normalized(cross(direction, {0, 1, 0}));
    const auto spine = [&](double t) {
        return plus(plus(root, times(direction, t * length)),
                    {0, length * (.16 * t * t - .08 * std::sin(t * pi)), 0});
    };
    uint32_t previousLeft = 0, previousRidge = 0, previousRight = 0;
    for (int i = 0; i <= pairs; ++i) {
        const double t = double(i) / pairs;
        const Vec3 center = spine(t);
        double span = width * std::pow(std::max(.01, std::sin(pi * std::pow(t, .80))), .62);
        if (i == 0)
            span = width * .08;
        if (i == pairs)
            span = width * .015;
        const double alternate = (i % 2 == 0 ? 1. : .55) * rng.between(.84, 1.1);
        const double d = span * alternate;
        const Vec3 swept = plus(center, times(direction, d * .57));
        const Vec3 down = {0, -d * .42, 0};
        auto left = vertex(scene, plus(plus(swept, times(lateral, -d)), down),
                           normalized(plus({0, .83, 0}, times(lateral, -.45))),
                           times(col, .71 + .27 * t), Needles);
        auto ridge = vertex(scene, center, {0, .98, 0}, times(col, .90 + .22 * t), Needles);
        auto right = vertex(
            scene, plus(plus(swept, times(lateral, d * rng.between(.78, 1.18))), down),
            normalized(plus({0, .83, 0}, times(lateral, .45))), times(col, .78 + .23 * t), Needles);
        if (i) {
            face(scene, previousLeft, previousRidge, left);
            face(scene, left, previousRidge, ridge);
            face(scene, previousRidge, previousRight, ridge);
            face(scene, ridge, previousRight, right);
        }
        previousLeft = left;
        previousRidge = ridge;
        previousRight = right;
    }
}

void needleMass(Scene& scene, Vec3 center, Vec3 direction, double extent, double breadth,
                Vec3 color, Random& rng) {
    // Irregular overlapping masses give a distant crown depth. Fine sprays
    // grow through their outlines rather than leaving an exposed branch grid.
    direction = normalized({direction.x, 0, direction.z});
    const Vec3 lateral = {-direction.z, 0, direction.x};
    const int sides = 8;
    std::array<double, sides> spread, relief;
    for (int j = 0; j < sides; ++j) {
        spread[j] = rng.between(.57, 1.21);
        relief[j] = rng.between(-.24, .23);
    }
    std::array<uint32_t, sides> last{};
    for (int layer = 0; layer < 5; ++layer) {
        std::array<uint32_t, sides> next{};
        const double size = std::array{.14, .78, 1., .75, .07}[layer];
        for (int j = 0; j < sides; ++j) {
            const double theta = j * 2 * pi / sides;
            const double x = std::cos(theta), z = std::sin(theta);
            Vec3 p = plus(center, plus(times(direction, extent * x * size * spread[j]),
                                       times(lateral, breadth * z * size * spread[j])));
            p.y += breadth * (std::array{-.32, -.11, .11, .44, .61}[layer] + relief[j] * size) +
                   extent * .10 * x * size;
            Vec3 n = normalized(plus(plus(times(direction, x * size), times(lateral, z * size)),
                                     {0, (layer - 1.5) * .83, 0}));
            next[j] =
                vertex(scene, p, n, times(color, .74 + .10 * layer + .12 * spread[j]), Needles);
        }
        if (layer)
            for (int j = 0; j < sides; ++j) {
                const int k = (j + 1) % sides;
                face(scene, last[j], next[j], last[k]);
                face(scene, last[k], next[j], next[k]);
            }
        last = next;
    }
}

void cedarTips(Scene& scene, Vec3 center, Vec3 dir, double scale, Vec3 color, Random& rng) {
    // Fans arise from a curved secondary twig. The interior has woody gaps;
    // successive flushes overlap at the tip, where growth reaches the light.
    const Vec3 axis = normalized(dir), side = normalized(cross(axis, {0, 1, 0}));
    auto stem = [&](double t) {
        return plus(plus(center, times(axis, scale * t)),
                    {0, scale * (.10 * t * t - .12 * std::sin(pi * t)), 0});
    };
    limb(scene, {{center, scale * .018}, {stem(.4), scale * .012}, {stem(1), scale * .003}}, 4,
         times(color, .73), Bark);
    for (int j = 0; j < 7; ++j) {
        const double t = (j + rng.between(.15, .85)) / 7.;
        const double turn = 2.40 * j + rng.between(-.42, .42);
        Vec3 d = normalized(plus(plus(times(axis, .66), times(side, std::cos(turn))),
                                 {0, .16 + .58 * std::sin(turn), 0}));
        const double length = scale * rng.between(.52, .83) * (1. - .43 * t);
        // Inner, older needles build a shaded opaque pad. Only its thicker core
        // is represented by a volume. The tips keep their explicit open shoots.
        auto center = plus(stem(t), times(d, length * .46));
        needleMass(scene, center, d, length * .28, length * rng.between(.12, .22),
                   times(color, rng.between(.66, 1.07)), rng);
        spray(scene, stem(t), d, length, length * .33, times(color, rng.between(.77, 1.22)), rng,
              8);
    }
}

void tree(Scene& scene, const Surface& surface, Point at, double h, Point lean, Random& rng,
          bool ancient) {
    // The root wood was established on the graded bed. Traffic can expose
    // and rebury it as the verge wears, with the timber staying in place.
    const auto stage = ancient ? SurfaceStage::Graded : SurfaceStage::Worn;
    const Vec3 base = {at.x, surface.height(at, stage) - .04, at.z};

    const Vec3 bark = times({.34, .28, .205}, rng.between(.82, 1.12));
    const Vec3 foliage =
        times(mix({.18, .265, .155}, {.29, .35, .185}, rng.unit()), rng.between(.77, 1.08));
    const double radius = h * (ancient ? .048 : .019) * rng.between(.90, 1.10);
    const double twist = rng.between(0, 2 * pi);
    const double bow = rng.between(.015, .038) * h;
    const auto trunk = [&](double t) {
        const double bend = ancient
                                ? .12 * t + .88 * std::pow(t, 1.62) + .035 * std::sin(2 * pi * t)
                                : .40 * t + .60 * std::pow(t, 1.5);
        return plus(base, {lean.x * bend + bow * std::sin(pi * t) * std::cos(twist),
                           (h + (ancient ? .04 : 0.)) * t,
                           lean.z * bend + bow * std::sin(pi * t) * std::sin(twist)});
    };
    auto radiusAt = [&](double t) {
        return radius * (.035 + std::pow(1 - t, .88)) *
               (1 + (ancient ? .64 : .30) * std::exp(-24 * t));
    };
    if (!ancient) {
        std::vector<Section> pole;
        for (double t : {0., .035, .10, .22, .38, .56, .72, .89, 1.})
            pole.push_back({trunk(t), radiusAt(t)});
        limb(scene, pole, 8, bark, Bark, .07);
    } else {
        // Bark is a continuous shell. Pressure ridges wind around the root
        // flares, bending and separating around old branch scars. A common
        // position field supplies the silhouette and its true surface normal.
        const uint32_t seed = rng.state;
        struct Scar {
            double angle, t, width, height;
        };
        std::array<Scar, 12> scars;
        for (size_t k = 0; k < scars.size(); ++k) {
            const double station = (k + .5) / scars.size();
            scars[k] = {twist + 2.4 * k, .045 + .74 * std::pow(station, 1.8), rng.between(.13, .26),
                        rng.between(.009, .021)};
        }
        auto wood = [&](double t, double angle) {
            const double x = std::cos(angle), z = std::sin(angle);
            double whorl = 0, cavity = 0, rim = 0;
            for (const auto& scar : scars) {
                if (std::abs(t - scar.t) > scar.height * 2.7)
                    continue;
                const double a = std::remainder(angle - scar.angle, 2 * pi) / scar.width;
                const double b = (t - scar.t) / scar.height;
                const double d = std::hypot(a, b);
                whorl += .19 * b * std::exp(-d * d * .62);
                cavity += std::exp(-2.8 * d * d);
                rim += std::exp(-7.5 * (d - .91) * (d - .91));
            }
            const double drift = angle + whorl +
                                 .21 * (noise(2 * x + 5 * t, 2 * z + 9 * t, seed + 3) - .5) +
                                 .57 * t + .105 * std::sin(2.2 + 7 * t + 3 * angle) +
                                 .062 * std::cos(14 * t - 4 * angle);
            const double twistAngle = drift + .10 * std::sin(11 * t + std::sin(3 * angle));
            const double plate =
                .5 + .5 * std::cos(18 * twistAngle + 1.2 * std::sin(5 * drift + 3 * t));
            const double seam = std::pow(1. - plate, 3);
            const double flare = std::pow(.5 + .5 * std::cos(7 * drift + twist), 2.3);
            const double scar = noise(x * 2.3 + 13 * t, z * 2.3 + 8 * t, seed);
            const double hole = smooth(.63, .91, scar) * (.3 + .7 * seam);
            const double r = radiusAt(t) * (1. + .075 * std::sin(5 * drift + .6) +
                                            .38 * flare * std::exp(-13. * t) - .090 * seam -
                                            .16 * hole + .095 * rim - .22 * cavity);
            const Vec3 p = plus(trunk(t), {r * x, 0, r * z});
            const double mottling = noise(4 * x + 15 * t, 4 * z + 6 * t, seed + 1);
            const double moss = std::clamp(.98 * std::exp(-8 * t) * (.3 + .7 * flare) +
                                               .61 * smooth(.54, .84, mottling) - .22 * seam,
                                           0., .90);
            const Vec3 oldWood = mix(bark, {.54, .48, .40}, .18 + .64 * plate * (1. - hole));
            const Vec3 c = times(mix(oldWood, {.34, .37, .155}, moss),
                                 1. - .29 * seam - .31 * hole - .28 * cavity + .075 * rim);
            return std::pair{p, c};
        };
        constexpr int rings = 100, sides = 150;
        const auto first = uint32_t(scene.vertices.size());
        for (int j = 0; j <= rings; j++) {
            const double t = std::pow(double(j) / rings, 1.38);
            const double before = std::max(0., t - .0004), after = std::min(1., t + .0004);
            for (int k = 0; k < sides; k++) {
                const double angle = 2 * pi * k / sides;
                auto [p, c] = wood(t, angle);
                const Vec3 axis = minus(wood(after, angle).first, wood(before, angle).first);
                const Vec3 around = minus(wood(t, angle + .001).first, wood(t, angle - .001).first);
                vertex(scene, p, cross(axis, around), c, Bark);
                if (j) {
                    const auto a = first + uint32_t((j - 1) * sides + k),
                               b = first + uint32_t((j - 1) * sides + (k + 1) % sides);
                    face(scene, a, a + sides, b);
                    face(scene, b, a + sides, b + sides);
                }
            }
        }
        for (int i = 0; i < 13; ++i) {
            const Vec3 d = horizontal(twist + 2 * pi * i / 13 + rng.between(-.19, .19));
            const Vec3 side = {-d.z, 0, d.x};
            const double extent = radius * rng.between(2.7, 4.8);
            std::vector<Section> root;
            for (int j = 0; j < 12; ++j) {
                const double t = j / 11.;
                const Vec3 along = plus(times(d, radius * .45 + extent * t),
                                        times(side, std::sin(t * pi) * extent * .11));
                const Point pt{at.x + along.x, at.z + along.z};
                root.push_back(
                    {{pt.x,
                      surface.height(pt, stage) +
                          radius * (.12 + .64 * std::exp(-5 * t) - .18 * t - .14 * t * t),
                      pt.z},
                     radius * (.03 + .51 * std::pow(1 - t, 1.50))});
            }
            const Vec3 moss = mix(bark, {.37, .37, .19}, rng.between(.15, .80));
            limb(scene, root, 10, moss, Bark, .25);
            for (int j = 1; j <= 3; ++j) {
                const int n = 3 + j;
                const Vec3 start = root[n].p;
                const Vec3 to = plus(
                    start, plus(times(d, radius * rng.between(.7, 1.6)),
                                times(side, radius * (j % 2 ? 1. : -1.) * rng.between(.32, .85))));
                const Point endAt{to.x, to.z};
                Vec3 end = {to.x, surface.height(endAt, stage) - radius * .13, to.z};
                limb(scene,
                     {{start, root[n].radius * .55},
                      {mix(start, end, .55), root[n].radius * .26},
                      {end, radius * .06}},
                     7, moss, Bark, .18);
            }
        }
    }
    if (ancient) {
        // Old open-grown cedars have low, heavy scaffold branches. The rising
        // elbow and spreading terminal forks break the straight trunk profile.
        Vec3 leanDir =
            std::hypot(lean.x, lean.z) > .001 ? normalized({lean.x, 0, lean.z}) : horizontal(twist);
        Vec3 side = {-leanDir.z, 0, leanDir.x};
        // One lateral settles under its own weight, a higher scaffold arches
        // above it, and a back-facing bough occupies the open side of the crown.
        for (int fork = 0; fork < 3; ++fork) {
            const double level = std::array{.232, .279, .232}[fork];
            const double span = h * std::array{.285, .340, .435}[fork];
            const double azimuth = std::array{.60, -.08, 1.98}[fork];
            const Vec3 out =
                plus(times(leanDir, std::cos(azimuth)), times(side, std::sin(azimuth)));
            const Vec3 crosswise = {-out.z, 0, out.x};
            const Vec3 start = trunk(level);
            const double lift = span * std::array{-.070, .010, -.012}[fork];
            auto scaffold = [&](double t) {
                const double sag = span * (.095 * std::sin(2 * pi * t) + .050 * std::sin(pi * t));
                return plus(plus(start, times(out, span * t)),
                            plus(times(crosswise, span * (.095 * std::sin(1.82 * pi * t) +
                                                          .035 * std::sin(4.4 * pi * t))),
                                 {0, lift * t + sag, 0}));
            };
            std::vector<Section> bough;
            for (int j = 0; j <= 12; ++j) {
                const double t = j / 12.;
                const double r = radius * std::array{.355, .53, .46}[fork] *
                                 (.032 + .97 * std::pow(1. - t, .92));
                bough.push_back({scaffold(t), r});
            }
            limb(scene, bough, 15, bark, Bark, .13);
            for (int k = 0; k < 13; ++k) {
                double station = (k + rng.between(.2, .9)) / 13.;
                const double t = .12 + .87 * station;
                const double sign = k % 2 ? 1. : -1.;
                const Vec3 dir =
                    normalized(plus(plus(times(out, rng.between(.31, .91)),
                                         times(crosswise, sign * rng.between(.64, 1.21))),
                                    {0, rng.between(-.33, .42), 0}));
                const double len = span * rng.between(.25, .54) * (1. - .42 * t);
                const Vec3 join = scaffold(t);
                const Vec3 elbow =
                    plus(plus(join, times(dir, len * .41)), {0, len * rng.between(-.16, .14), 0});
                const Vec3 tip = plus(plus(join, times(dir, len)),
                                      times(crosswise, sign * len * rng.between(-.14, .20)));
                const double stem = radius * (.037 + .10 * (1. - station));
                limb(scene, {{join, stem}, {elbow, stem * .62}, {tip, stem * .12}}, 8, bark, Bark,
                     .12);
                // New growth concentrates around outer terminals; the wood between
                // them leaves irregular windows through which the sun reaches the road.
                for (int twig = 0; twig < 7; ++twig) {
                    double q = (twig + rng.between(.12, .92)) / 7.;
                    Vec3 from =
                        q < .41 ? mix(join, elbow, q / .41) : mix(elbow, tip, (q - .41) / .59);
                    Vec3 twigDir =
                        normalized(plus(plus(dir, times(crosswise, rng.between(-1.1, 1.1))),
                                        {0, rng.between(-.38, .46), 0}));
                    double size = len * rng.between(.34, .61) * (.59 + .41 * q);
                    cedarTips(scene, from, twigDir, size, times(foliage, rng.between(.77, 1.24)),
                              rng);
                }
            }
        }
    }
    const int count = ancient ? 24 : 28;

    for (int i = 0; i < count; ++i) {
        double u = (i + rng.between(.1, .85)) / count;
        const double level = ancient ? .28 + .68 * u : .13 + .83 * u;
        const Vec3 start = trunk(level);
        const double angle = twist + 2.399963 * i + rng.between(-.85, .85);
        Vec3 out = horizontal(angle), side = {-out.z, 0, out.x};
        const double span =
            h * (ancient ? .40 : .23) * std::pow(1 - u, .72) * rng.between(.67, 1.22) + h * .025;
        const double lift = ancient ? span * rng.between(.17, .68) : span * rng.between(-.25, .17);
        const double kink = span * rng.between(-.27, .27);
        const auto branch = [&](double t) {
            return plus(
                plus(plus(start, times(out, span * t)), times(side, kink * std::sin(pi * t))),
                {0, lift * t + span * (ancient ? .18 : -.13) * std::sin(t * pi), 0});
        };
        const double r = radius * (ancient ? .43 : .24) * (1 - .75 * u);
        limb(scene,
             {{start, r}, {branch(.30), r * .75}, {branch(.68), r * .37}, {branch(1), r * .055}},
             ancient ? 9 : 5, bark, Bark);
        if (!ancient) {
            needleMass(scene, branch(.42), out, span * .48, span * .34, foliage, rng);
            for (int tuft = 0; tuft < 4; ++tuft) {
                Vec3 p =
                    plus(branch(rng.between(.33, .92)), times(side, span * rng.between(-.32, .32)));
                p.y += span * rng.between(-.22, .22);
                needleMass(scene, p, out, span * rng.between(.19, .32),
                           span * rng.between(.16, .27), foliage, rng);
            }
        }
        const int twigs = ancient ? 9 : 4;

        for (int j = 0; j < twigs; ++j) {
            const double t = .32 + .65 * double(j) / twigs + rng.between(-.05, .05);
            const double sign = j % 2 ? 1. : -1.;
            Vec3 dir = normalized(plus(
                plus(times(out, rng.between(.35, .80)), times(side, sign * rng.between(.5, .97))),
                {0, rng.between(-.13, .35), 0}));
            Vec3 branchBase = branch(t);
            const double scale = span * rng.between(.30, .57) * (1 - .38 * t) + h * .026;
            Vec3 end = plus(branchBase, times(dir, scale));
            const Vec3 middle = plus(mix(branchBase, end, .52), {0, -scale * .05, 0});
            if (ancient)
                cedarTips(scene, mix(middle, end, .43), dir, scale * .46, foliage, rng);
            if (ancient)
                limb(scene, {{branchBase, r * .24}, {middle, r * .12}, {end, r * .025}}, 6, bark,
                     Bark);
            const int fronds = ancient ? 4 : 3;
            for (int k = 0; k < fronds; ++k) {
                const double tt = (k + rng.between(.0, .75)) / fronds;
                const Vec3 fanDir = normalized(plus(
                    plus(times(dir, .62), times(out, (k % 2 ? 1. : -1.) * rng.between(.33, .95))),
                    {0, rng.between(-.21, .2), 0}));
                const Vec3 c = times(foliage, rng.between(.80, 1.15));
                spray(scene, mix(branchBase, end, tt), fanDir, scale * rng.between(.38, .78),
                      scale * (ancient ? .18 : .31) * rng.between(.80, 1.23), c, rng,
                      ancient ? 7 : 4);
            }
            spray(scene, middle, dir, scale * .75, scale * .19, foliage, rng, ancient ? 7 : 4);
        }
        spray(scene, branch(.75), normalized(plus(out, {0, .26, 0})), span * .42, span * .12,
              foliage, rng, 5);
    }
}

void stone(Scene& scene, Vec3 base, double h, Random& rng) {
    const int sides = 11;
    const double sx = h * rng.between(.80, 1.69), sz = h * rng.between(.53, 1.21),
                 angle = rng.between(0, 2 * pi);
    const double skew = rng.between(-.27, .25) * h;
    const Vec3 gray = mix({.35, .35, .34}, {.54, .51, .47}, rng.unit());
    std::array<double, sides> profile;
    for (auto& x : profile)
        x = rng.between(.78, 1.17);
    std::array<uint32_t, sides> previous{};
    for (int ring = 0; ring < 5; ++ring) {
        const double y = std::array{-.32, .03, .37, .63, .70}[ring] * h;
        const double extent = std::array{.55, 1., .89, .61, .16}[ring];
        std::array<uint32_t, sides> curr{};
        for (int j = 0; j < sides; ++j) {
            const double t = angle + 2 * pi * j / sides;
            Vec3 p = plus(base,
                          {sx * std::cos(t) * extent * profile[j] + skew * ring * .25,
                           y + h * rng.between(-.12, .12), sz * std::sin(t) * extent * profile[j]});
            Vec3 n = normalized({std::cos(t) * extent, (ring - 1.2) * .32, std::sin(t) * extent});
            Vec3 color = mix(times(gray, rng.between(.88, 1.06)), {.39, .40, .22},
                             rng.between(.1, .69) * (ring >= 3 ? 1. : .55));
            curr[j] = vertex(scene, p, n, color, Stone);
        }
        if (ring)
            for (int j = 0; j < sides; ++j) {
                int k = (j + 1) % sides;
                face(scene, previous[j], curr[j], previous[k]);
                face(scene, previous[k], curr[j], curr[k]);
            }
        previous = curr;
    }
    auto top = vertex(scene, plus(base, {skew, .74 * h, 0}), {0, 1, 0}, gray, Stone);
    for (int j = 0; j < sides; ++j)
        face(scene, previous[j], top, previous[(j + 1) % sides]);
}

void fern(Scene& scene, Vec3 base, double size, Random& rng) {
    const Vec3 color = mix({.21, .29, .095}, {.39, .43, .15}, rng.unit());
    const double azimuth = rng.between(0, 2 * pi);
    for (int frond = 0; frond < 3; ++frond) {
        const Vec3 d = horizontal(azimuth + frond * 2.4 + rng.between(-.32, .32));
        const Vec3 side = {-d.z, 0, d.x};
        const double length = size * rng.between(.82, 1.5);
        auto spine = [&](double t) {
            return plus(plus(base, times(d, length * (.54 * t + .40 * t * t))),
                        {0, length * (.76 * t - .47 * t * t), 0});
        };
        limb(scene,
             {{spine(0), length * .015}, {spine(.45), length * .009}, {spine(1), length * .002}}, 3,
             times(color, .82), Grass);
        for (int i = 0; i < 6; ++i) {
            const double t = (i + .37) / 6.;
            for (int sign : {-1, 1}) {
                Vec3 midrib = spine(t + .02 * sign);
                double l = length * .20 * std::sin(pi * (.09 + .84 * t)) * rng.between(.83, 1.16);
                Vec3 tip = plus(plus(midrib, times(side, sign * l)), times(d, .48 * l));
                Vec3 mid = plus(mix(midrib, tip, .45), {0, l * .12, 0});
                Vec3 w = times(d, l * .22);
                const auto a = vertex(scene, midrib, {0, .9, 0}, times(color, .78), Grass);
                const auto b = vertex(scene, minus(mid, w), {-.15, 1, .2}, color, Grass);
                const auto c = vertex(scene, tip, {0, .85, 0}, times(color, 1.12), Grass);
                const auto e = vertex(scene, plus(mid, w), {.15, 1, -.2}, color, Grass);
                face(scene, a, b, c);
                face(scene, a, c, e);
            }
        }
    }
}

// Widely spaced upright clumps expose the soil between them. Perennial swards
// spread through runners; each seeded site owns several short fans at separate
// root points, with bent outer blades that follow the air and the slope.
void sward(Scene& scene, const Surface& ground, Point root, double h, double spread, Vec3 drift,
           Vec3 color, Random& rng) {
    const double roll = rng.between(0, 2 * pi);
    const int fans = 3 + int(rng.unit() * 3);
    for (int j = 0; j < fans; ++j) {
        const Vec3 step = times(horizontal(roll + 2.4 * j + rng.between(-.55, .55)),
                                spread * std::sqrt(rng.unit()));
        const Point p = {root.x + step.x, root.z + step.z};
        const Vec3 base = {p.x, ground.height(p) - .007, p.z};
        const auto first = scene.vertices.size();
        const int blades = 2 + int(rng.unit() * 3);
        const double phase = rng.between(0, 2 * pi);
        for (int k = 0; k < blades; ++k) {
            const Vec3 d = normalized(plus(horizontal(phase + 2.4 * k), drift));
            const Vec3 side = {-d.z, 0, d.x};
            const double l = h * rng.between(.40, 1.26);
            const double reach = l * rng.between(.58, 1.50), width = l * rng.between(.024, .067);
            auto bent = [&](double t) {
                Point at = {p.x + d.x * reach * t, p.z + d.z * reach * t};
                return Vec3{at.x,
                            ground.height(at) + l * (.78 * std::sin(1.97 * t) + .10 * t) - .007,
                            at.z};
            };
            const Vec3 n = normalized({.44 * d.x, .90, .44 * d.z});
            const Vec3 tint = times(color, rng.between(.77, 1.19));
            const auto a =
                vertex(scene, minus(base, times(side, width * .65)), n, times(tint, .62), Grass);
            const auto b =
                vertex(scene, plus(base, times(side, width * .65)), n, times(tint, .68), Grass);
            const auto c =
                vertex(scene, minus(bent(.46), times(side, width)), n, times(tint, .90), Grass);
            const auto e = vertex(scene, plus(bent(.46), times(side, width * .58)), n, tint, Grass);
            const auto f = vertex(scene, bent(1.), n, times(tint, 1.10), Grass);
            face(scene, a, b, c);
            face(scene, b, e, c);
            face(scene, c, e, f);
        }
        if (ground.recipe.wind.strength > 0)
            scene.grassRoots.push_back({first, scene.vertices.size(), float(base.y)});
    }
}

void woodlandHerb(Scene& scene, Vec3 base, double h, Random& rng) {
    // Basal woodland herbs spread folded leaves nearly parallel to the ground.
    // A petiole runs from the common crown into each blade's midrib.
    const double phase = rng.between(0, 2 * pi);
    const auto color = mix({.20, .29, .085}, {.41, .44, .16}, rng.unit());
    const int leaves = 4 + int(rng.unit() * 4);
    for (int k = 0; k < leaves; ++k) {
        Vec3 dir = horizontal(phase + 2.4 * k + rng.between(-.40, .40)), side = {-dir.z, 0, dir.x};
        double l = h * rng.between(.48, 1.25);
        const Vec3 foot = plus(plus(base, times(dir, l * .32)), {0, l * .34, 0});
        const Vec3 mid = plus(plus(base, times(dir, l * .67)), {0, l * .51, 0});
        const Vec3 tip = plus(plus(base, times(dir, l)), {0, l * rng.between(.28, .44), 0});
        const auto c = times(color, rng.between(.75, 1.21));
        auto leaf = [&](Vec3 p, double shade) {
            return vertex(scene, p, {.22 * dir.x, 1, .22 * dir.z}, times(c, shade), Grass);
        };
        auto a = leaf(base, .53), b = leaf(minus(foot, times(side, .042 * l)), .69),
             front = leaf(plus(foot, times(side, .042 * l)), .78),
             ridge = leaf(plus(mid, {0, .05 * l, 0}), 1.07),
             left = leaf(minus(mid, times(side, .19 * l)), .77),
             right = leaf(plus(mid, times(side, .15 * l)), .92), end = leaf(tip, 1.03);
        face(scene, a, b, front);
        face(scene, b, left, ridge);
        face(scene, b, ridge, front);
        face(scene, front, ridge, right);
        face(scene, left, end, ridge);
        face(scene, ridge, end, right);
    }
}
void seedHead(Scene& scene, Vec3 base, double h, Vec3 drift, Random& rng) {
    const Vec3 d = normalized(plus(drift, horizontal(rng.between(0, 2 * pi))));
    const Vec3 side = {-d.z, 0, d.x};
    auto stem = [&](double t) {
        return plus(plus(base, times(d, h * .42 * t * t)), {0, h * (1.35 * t - .3 * t * t), 0});
    };
    const Vec3 straw = mix({.52, .47, .25}, {.77, .69, .46}, rng.unit());
    limb(scene, {{base, h * .009}, {stem(.66), h * .006}, {stem(1.), h * .0015}}, 3,
         times(straw, .80), Grass);
    // A sparse nodding panicle breaks into visible grains in raking light.
    for (int j = 0; j < 8; ++j) {
        const double t = .58 + .39 * j / 8., length = h * (1. - t) * rng.between(.24, .65);
        const double sign = j % 2 ? 1. : -1.;
        const Vec3 axis =
            normalized(plus(plus(times(side, sign * .80), times(d, .64)), {0, .55, 0}));
        Vec3 start = stem(t), tip = plus(start, times(axis, length));
        Vec3 w = times(side, h * rng.between(.011, .021));
        Vec3 mid = plus(mix(start, tip, .64), {0, h * .009, 0});
        const auto a = vertex(scene, start, {0, .8, .2}, times(straw, .79), Grass);
        const auto b = vertex(scene, minus(mid, w), {0, 1, 0}, straw, Grass);
        const auto c = vertex(scene, tip, {0, 1, 0}, times(straw, 1.13), Grass);
        const auto e = vertex(scene, plus(mid, w), {0, 1, 0}, straw, Grass);
        face(scene, a, b, c);
        face(scene, a, c, e);
    }
}

void tussock(Scene& scene, Vec3 base, double h, Random& rng) {

    const int blades = 5 + int(rng.unit() * 7);
    const Vec3 c = mix({.31, .365, .16}, {.58, .54, .29}, rng.unit());
    const double rotation = rng.between(0, 2 * pi);
    for (int i = 0; i < blades; ++i) {
        Vec3 dir = horizontal(rotation + i * 2.39996 + rng.between(-.45, .45));
        Vec3 side = {-dir.z, 0, dir.x};
        const double len = h * rng.between(.55, 1.28), w = len * rng.between(.016, .041);
        const double incline = rng.between(.19, 1.03);
        const Vec3 start = plus(base, times(dir, len * rng.between(.00, .24)));
        const Vec3 center = plus(plus(start, {0, len * .58, 0}), times(dir, len * incline * .30));
        const Vec3 tip =
            plus(plus(start, {0, len * rng.between(.65, 1.), 0}), times(dir, len * incline));
        const Vec3 n = normalized(plus(times(dir, -.7), {0, .55, 0}));
        Vec3 color = times(c, rng.between(.88, 1.13));
        auto a = vertex(scene, minus(start, times(side, w)), n, times(color, .66), Grass);
        auto b = vertex(scene, plus(start, times(side, w)), n, times(color, .72), Grass);
        auto d = vertex(scene, minus(center, times(side, w * .65)), n, color, Grass);
        auto e = vertex(scene, plus(center, times(side, w * .65)), n, color, Grass);
        auto f = vertex(scene, tip, {n.x, .82, n.z}, times(color, 1.13), Grass);
        face(scene, a, b, d);
        face(scene, b, e, d);
        face(scene, d, e, f);
    }
}

struct Site {
    Scene& scene;
    Vec3 origin;
    double yaw;
    Vec3 world(Vec3 p) const {
        return plus(origin, {p.x * std::cos(yaw) + p.z * std::sin(yaw), p.y,
                             -p.x * std::sin(yaw) + p.z * std::cos(yaw)});
    }
    void board(Vec3 p, Vec3 d, Vec3 color, Material mat) const {
        const auto v = [&](int x, int y, int z) {
            return world(plus(p, {d.x * x * .5, d.y * y * .5, d.z * z * .5}));
        };
        quad(scene, v(-1, -1, 1), v(1, -1, 1), v(1, 1, 1), v(-1, 1, 1), color, mat);
        quad(scene, v(1, -1, -1), v(-1, -1, -1), v(-1, 1, -1), v(1, 1, -1), color, mat);
        quad(scene, v(1, -1, 1), v(1, -1, -1), v(1, 1, -1), v(1, 1, 1), color, mat);
        quad(scene, v(-1, -1, -1), v(-1, -1, 1), v(-1, 1, 1), v(-1, 1, -1), color, mat);
        quad(scene, v(-1, 1, 1), v(1, 1, 1), v(1, 1, -1), v(-1, 1, -1), color, mat);
        quad(scene, v(-1, -1, -1), v(1, -1, -1), v(1, -1, 1), v(-1, -1, 1), color, mat);
    }
};

void tiledRoof(const Site& site, double width, double depth, double y, double rise) {
    const Vec3 slate{.325, .331, .335}, facia{.36, .245, .152};
    auto shape = [&](double x, double u, int sign, double offset = 0.) {
        const double lift = rise * .34 * std::pow(std::abs(2 * x / width), 4) * std::pow(u, 1.5);
        return site.world(
            {x, y + rise * (1 - std::pow(u, .72)) + lift + offset, sign * depth * .5 * u});
    };
    const int tiles = std::max(9, int(width / .22)), rows = std::max(4, int(depth / .55));
    for (int side : {-1, 1}) {
        for (int i = 0; i < tiles; ++i) {
            double x0 = width * (i / double(tiles) - .5), x1 = x0 + width / tiles;
            for (int row = 0; row < rows; ++row) {
                double u0 = double(row) / rows, u1 = double(row + 1) / rows;
                Vec3 a = shape(x0, u0, side), b = shape(x1, u0, side),
                     c = shape(x1, u1, side, .018), d = shape(x0, u1, side, .018);
                Vec3 color =
                    times(slate, .85 + .27 * (hash(uint32_t(i * 947 + row * 67)) / 4294967296.));
                if (side == 1)
                    quad(site.scene, d, c, b, a, color, Tile);
                else
                    quad(site.scene, a, b, c, d, color, Tile);
            }
            // Individual convex cover tiles follow the curve of each roof slope.
            std::vector<Section> roll;
            for (int k = 0; k <= 6; ++k)
                roll.push_back({shape(x0, k / 6., side, .025), .046});
            limb(site.scene, roll, 6, times(slate, 1.10), Tile, 0);
            Vec3 a = shape(x0, 1, side), b = shape(x1, 1, side);
            quad(site.scene, a, b, plus(b, {0, -.12, 0}), plus(a, {0, -.12, 0}), facia, Timber);
        }
    }
    // A layered ridge and raised end caps make the shallow roof legible
    // against the tree line from the low approach view.
    site.board({0, y + rise - .03, 0}, {width * 1.026, .12, .23}, slate, Tile);
    for (int end : {-1, 1}) {
        const double x = end * width * .507;
        limb(site.scene,
             {{site.world({x - end * .16, y + rise + .12, 0}), .085},
              {site.world({x + end * .07, y + rise + .18, 0}), .072},
              {site.world({x + end * .12, y + rise + .25, 0}), .04}},
             8, slate, Tile, 0);
    }
    limb(site.scene,
         {{site.world({-width * .505, y + rise + .04, 0}), .10},

          {site.world({width * .505, y + rise + .04, 0}), .10}},
         10, slate, Tile, 0);
}
void building(const Gate& gate, const Surface& s, Scene& scene, bool hall) {
    const double w = gate.width, h = gate.height;
    Site site{scene, {gate.at.x, s.height(gate.at), gate.at.z}, gate.yaw * pi / 180.};
    const Vec3 wood{.40, .282, .174}, dark{.268, .188, .123}, wall{.76, .715, .60},
        stoneColor{.46, .45, .40};
    if (hall) {
        const double depth = w * .64;
        site.board({0, h * .46, 0}, {w, h * .94, depth}, wall, Plaster);
        site.board({0, h * .16, 0}, {w * 1.015, h * .32, depth * 1.025}, dark, Timber);
        // The sill is level while the approach rises across the front.
        // Stone footings descend to the local terrain beneath each bay.
        int blocks = std::max(4, int(w / .65));
        for (int i = 0; i < blocks; ++i)
            for (int edge : {-1, 1}) {
                double x = w * ((i + .5) / blocks - .5);
                const Vec3 left = site.world({x - w / (2 * blocks), 0, edge * depth * .51});
                const Vec3 right = site.world({x + w / (2 * blocks), 0, edge * depth * .51});
                double bottom = std::min(s.height({left.x, left.z}), s.height({right.x, right.z})) -
                                site.origin.y - .10;
                if (bottom < .14)
                    site.board({x, (.14 + bottom) * .5, edge * depth * .51},
                               {w / blocks - .008, .14 - bottom, .39},
                               times(stoneColor, .90 + (i % 5) * .04), Stone);
            }
        const int bays = std::max(3, int(w / 1.55));

        for (int i = 0; i <= bays; ++i)
            for (int end : {-1, 1})
                site.board({w * (i / double(bays) - .5), h * .48, end * depth * .50},
                           {.13, h * .97, .15}, wood, Timber);
        for (int j = 0; j < 4; ++j)
            site.board({0, h * (.07 + .074 * j), -depth * .52}, {w * 1.003, .035, .055}, wood,
                       Timber);
        for (int i = 1; i < bays - 1; ++i) {
            const double bay = w / bays, x = w * ((i + .5) / bays - .5), z = -depth * .51;
            const double panel = bay * .78;
            site.board({x, h * .62, z}, {panel, h * .39, .05}, {.63, .58, .45}, Plaster);
            for (int j = 0; j <= 4; ++j)
                site.board({x + panel * (j / 4. - .5), h * .62, z - .034}, {.023, h * .40, .030},
                           wood, Timber);
            for (int j = 0; j <= 2; ++j)
                site.board({x, h * (.42 + .20 * j), z - .039}, {panel + .04, .032, .032}, wood,
                           Timber);
        }
        site.board({0, h * .91, 0}, {w + .19, .18, depth + .14}, dark, Timber);
        // Plaster gable facing the approaching walker.
        for (int i = 0; i < 24; ++i) {
            const double x = w * ((i + .5) / 24 - .5), gh = h * .36 * (1 - std::abs(2 * x / w));
            site.board({x, h * .94 + gh * .5, 0}, {w / 24 + .003, gh, depth}, wall, Plaster);
        }
        site.board({0, h * .955, -depth * .51}, {w * 1.015, .13, .12}, wood, Timber);
        site.board({0, h * 1.09, -depth * .51}, {.12, h * .33, .13}, wood, Timber);
        for (int sign : {-1, 1}) {
            Vec3 outer = site.world({sign * w * .45, h * .97, -depth * .515});
            Vec3 inner = site.world({0, h * 1.29, -depth * .515});
            limb(scene, {{outer, .065}, {inner, .075}}, 4, wood, Timber, 0);
        }
        Site ridge{scene, site.origin, site.yaw + pi * .5};

        tiledRoof(ridge, depth + 1.15, w + 1.3, h * .98, h * .37);
    } else {
        const double post = std::clamp(w * .087, .20, .51);
        for (int side : {-1, 1}) {
            const double x = side * (w * .5 - post * .5);
            const Vec3 anchor = site.world({x, 0, 0});
            const double floor = s.height({anchor.x, anchor.z}) - site.origin.y;
            site.board({x, floor + .08, 0}, {post * 1.48, .26, post * 1.48}, stoneColor, Stone);
            site.board({x, (h + floor) * .5, 0}, {post, h - floor, post * 1.15}, wood, Timber);
            site.board({x, h - .23, 0}, {post * 1.65, .20, post * 1.60}, dark, Timber);
            site.board({x, h - .03, 0}, {post * 2.1, .18, post * 2.1}, wood, Timber);
            // Low flanking walls leave the full declared opening traversable.
            const double wing = gate.walls ? (*gate.walls)[side > 0 ? 1 : 0] : w * .52;
            if (wing <= 0)
                continue;
            const int sections = std::max(1, int(std::ceil(wing / 3.7)));
            const double span = wing / sections;
            for (int panel = 0; panel < sections; ++panel) {
                const double centerX = side * (w * .5 + (panel + .5) * span);
                const auto middle = site.world({centerX, 0, -.12});
                const double cap = s.height({middle.x, middle.z}) - site.origin.y + h * .46;
                const int bays = std::max(1, int(std::ceil(span / 1.45)));
                const double bay = span / bays;
                for (int j = 0; j < bays; ++j) {
                    const double wallX = centerX + (j + .5 - bays * .5) * bay;
                    const Vec3 pos = site.world({wallX, 0, -.12});
                    const double foot =
                        std::min(cap - .25, s.height({pos.x, pos.z}) - site.origin.y - .28);
                    site.board({wallX, (foot + cap) * .5, -.12}, {bay, cap - foot, .33}, wall,
                               Plaster);
                    const double sill = cap - .31;
                    if (foot < sill) {
                        for (int k = 0; k < 8; ++k) {
                            const double x = wallX + ((k + .5) / 8. - .5) * bay;
                            const auto grain =
                                .83 + .31 * hash(uint32_t(panel * 71 + j * 8 + k)) / 4294967296.;
                            site.board({x, (foot + sill) * .5, -.303},
                                       {bay * .118, sill - foot, .07}, times(wood, grain), Timber);
                        }
                    }
                    site.board({wallX - bay * .5, (foot + cap) * .5, -.302}, {.08, cap - foot, .12},
                               dark, Timber);
                    site.board({wallX, sill, -.31}, {bay, .07, .09}, wood, Timber);
                }
                Site capSite{scene, site.world({centerX, 0, -.12}), site.yaw};
                tiledRoof(capSite, span + .11, .65, cap, .14);
            }
        }
        site.board({0, h, 0}, {w * 1.15, .25, .36}, dark, Timber);
        site.board({0, h + .16, 0}, {w * 1.19, .15, .47}, wood, Timber);
        for (int i = -3; i <= 3; ++i)
            site.board({i * w * .16, h + .22, 0}, {.12, .16, w * .58}, dark, Timber);
        tiledRoof(site, w * 1.31, std::max(1.85, w * .77), h + .28, std::max(.69, h * .50));
    }
}
} // namespace

void vegetation(const Recipe& r, const Surface& s, Scene& scene) {
    auto named = [&](const std::string& id, auto generate) {
        const size_t start = scene.indices.size();
        Random rng{featureSeed(r.terrain.seed, id)};
        generate(rng);
        if (scene.indices.size() > start)
            scene.parts.push_back({id, start, scene.indices.size() - start});
    };
    // Untrampled islands between the wheels and leaf litter at the verge live
    // in route coordinates. The road curves underneath both cart tracks.
    for (size_t routeIndex = 0; routeIndex < r.routes.size(); ++routeIndex) {
        const auto& route = r.routes[routeIndex];
        const auto& path = s.path(routeIndex);
        named(route.id, [&](Random& rng) {
            roadDeposits(scene, s, route, path, rng.state);
            const double length = path.back().s;
            const int attempts = int(std::ceil(length * 6.0));
            for (int i = 0; i < attempts; ++i) {
                Random each{hash(rng.state + unsigned(i))};
                const double along = length * each.unit();
                const Point a = sample(path, std::max(0., along - .18));
                const Point b = sample(path, std::min(length, along + .18));
                const double delta = distance(a, b);
                if (delta < 1.e-7)
                    continue;
                const Point center = sample(path, along);
                const double band = noise(along * .38, 0, rng.state);
                const bool verge = each.unit() < .45 || route.trail;
                const double side = each.unit() < .5 ? -1. : 1.;
                const double across =
                    route.width * side * (verge ? each.between(.45, .57) : each.between(0, .080));
                const Point p{center.x + (b.z - a.z) * across / delta,
                              center.z - (b.x - a.x) * across / delta};
                if (!inTerrain(s, p))
                    continue;
                Vec3 pos{p.x, s.height(p) - .008, p.z};
                if (each.unit() < route.wear * band * (verge ? .75 : 1.)) {
                    const double h =
                        each.between(.045, .14) * (verge ? 1.2 : 1.) * (.4 + .6 * route.wear);
                    const auto first = scene.vertices.size();
                    tussock(scene, pos, h, each);
                    if (r.wind.strength > 0)
                        scene.grassRoots.push_back({first, scene.vertices.size(), float(pos.y)});
                } else if (each.unit() < .41) {
                    // Low, individually seated pebbles catch the raking light.
                    stone(scene, pos, each.between(.014, .050) * (verge ? 1.4 : 1.), each);
                }
            }
        });
    }
    for (const auto& item : r.cedars)
        named(item.id,
              [&](Random& rng) { tree(scene, s, item.at, item.height, item.lean, rng, true); });
    for (const auto& patch : r.groves)
        named(patch.id, [&](Random& rng) {
            for (unsigned i = 0; i < patch.count; ++i) {
                Random each{hash(rng.state + i)};
                Point p = place(patch, each);
                for (int retry = 0; retry < 10 && (!inTerrain(s, p) || s.nearest(p).edge < .85);
                     ++retry)
                    p = place(patch, each);
                if (!inTerrain(s, p) || s.nearest(p).edge < .85)
                    continue;
                double h = patch.size * each.between(.53, 1.35);
                Point lean{each.between(-.10, .10) * h, each.between(-.09, .09) * h};
                if (patch.deciduous)
                    broadleafTree(scene, {p.x, s.height(p), p.z}, h, patch.autumn, each);
                else
                    tree(scene, s, p, h, lean, each, false);
            }
        });
    for (const auto& patch : r.outcrops)
        named(patch.id, [&](Random& rng) {
            for (unsigned i = 0; i < patch.count; ++i) {
                Random each{hash(rng.state + i)};
                auto p = place(patch, each);
                const double h = patch.size * each.between(.35, 1.15);
                if (!inTerrain(s, p) || s.nearest(p).edge < h * .65)
                    continue;
                rockFoot(scene, s, p, h, each.state);
                rockExposure(scene, {p.x, s.height(p) - .09 * h, p.z}, s.normal(p), h,
                             2 * pi * hash(rng.state) / 4294967296., each);
            }
        });
    for (const auto& patch : r.grass)
        named(patch.id, [&](Random& rng) {
            for (unsigned i = 0; i < patch.count; ++i) {
                Random each{hash(rng.state + i)};
                auto p = place(patch, each);
                if (!inTerrain(s, p))
                    continue;
                const auto road = s.nearest(p);
                const double edge = std::clamp((road.edge + .18) / .42, .0, 1.);
                if (each.unit() > edge)
                    continue;
                const double clump = noise(p.x * .49, p.z * .49, r.terrain.seed + 11);
                const double runner = noise(p.x * 2.1, p.z * 2.1, r.terrain.seed + 19);
                const auto normal = s.normal(p);
                const double moist = .62 * clump + .38 * runner;
                const double maturity = each.between(.62, 1.30) * (.54 + .74 * moist);
                const double h = patch.size * maturity * (.52 + .48 * edge);
                const Vec3 drift = {.35 + normal.x * 2.6 + .40 * (clump - .5), 0,
                                    .22 + normal.z * 2.6 + .52 * (runner - .5)};
                Vec3 base{p.x, s.height(p) - .007, p.z};
                const double species = each.unit();
                double canopy = 0;
                for (const auto& cedar : r.cedars)
                    canopy = std::max(canopy,
                                      1. - smooth(.16, .62, distance(cedar.at, p) / cedar.height));
                const auto first = scene.vertices.size();
                if (species < .26 * canopy && moist > .40)
                    woodlandHerb(scene, base, h * each.between(.85, 1.7), each);
                else if (moist > .48 && species < .14 + .08 * canopy)
                    fern(scene, base, h, each);
                else {
                    const double dry = std::clamp(.36 + .50 * (1. - moist) + .18 * normal.x +
                                                      .22 * (each.unit() - .5),
                                                  0., 1.);
                    const Vec3 color = mix({.235, .332, .120}, {.55, .49, .26}, dry);
                    // Keep the road center legible while allowing a few blades
                    // to spill naturally over the surveyed verge.
                    const double radius = std::min(patch.size * (.72 + .80 * runner),
                                                   std::max(.02, road.edge + .055));
                    sward(scene, s, p, h * .71, radius, drift, color, each);
                    if (species > .95 && clump > .52 && moist > .43) {
                        for (int stalk = 0; stalk < 2; ++stalk) {
                            const auto delta =
                                times(horizontal(each.between(0, 2 * pi)), h * stalk * .40);
                            const Point root = {p.x + delta.x, p.z + delta.z};
                            const auto stalkFirst = scene.vertices.size();
                            const double rootY = s.height(root) - .007;
                            seedHead(scene, {root.x, rootY, root.z}, h * each.between(1.6, 2.65),
                                     drift, each);
                            if (r.wind.strength > 0)
                                scene.grassRoots.push_back(
                                    {stalkFirst, scene.vertices.size(), float(rootY)});
                        }
                    }
                    continue; // The grass fans and seed heads have individual root heights.
                }
                if (r.wind.strength > 0)
                    scene.grassRoots.push_back({first, scene.vertices.size(), float(base.y)});
            }
        });
    for (const auto& gate : r.gates)
        named(gate.id, [&](Random&) { building(gate, s, scene, false); });
    for (const auto& hall : r.halls)
        named(hall.id, [&](Random&) { building(hall, s, scene, true); });
}
} // namespace forge::land::detail
