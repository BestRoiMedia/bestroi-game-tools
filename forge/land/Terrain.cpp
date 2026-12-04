#include "LandDressing.hpp"
#include <limits>

namespace forge::land::detail {
namespace {
Point curvePoint(const std::vector<Point>& p, size_t i, double t) {
    const Point a = p[i], b = p[i + 1];
    const Point before = i ? p[i - 1] : a, after = i + 2 < p.size() ? p[i + 2] : b;
    const double h = distance(a, b);
    const double left = h / std::max(.000001, distance(before, a) + h);
    const double right = h / std::max(.000001, h + distance(b, after));
    const double t2 = t * t, t3 = t2 * t;
    auto value = [&](double a0, double p0, double p1, double a1) {
        return (2 * t3 - 3 * t2 + 1) * p0 + (t3 - 2 * t2 + t) * left * (p1 - a0) +
               (-2 * t3 + 3 * t2) * p1 + (t3 - t2) * right * (a1 - p0);
    };
    return {value(before.x, a.x, b.x, after.x), value(before.z, a.z, b.z, after.z)};
}
} // namespace
std::vector<PathNode> routeNodes(const Route& r) {
    if (r.points.size() < 2)
        throw std::invalid_argument("land route needs two points");
    std::vector<PathNode> nodes{{r.points.front(), 0, 0}};
    for (size_t i = 0; i + 1 < r.points.size(); ++i) {
        const int subdivisions =
            std::max(4, int(std::ceil(distance(r.points[i], r.points[i + 1]) / .80)));
        for (int j = 1; j <= subdivisions; ++j) {
            const auto p = curvePoint(r.points, i, double(j) / subdivisions);
            const auto& last = nodes.back();
            const double ds = distance(p, last.p);
            if (ds > 1.e-8)
                nodes.push_back({p, last.s + ds, 0});
        }
    }
    if (nodes.size() < 2)
        throw std::invalid_argument("land route has no length");
    return nodes;
}
Point sample(const std::vector<PathNode>& nodes, double s) {
    if (s <= 0)
        return nodes.front().p;
    if (s >= nodes.back().s)
        return nodes.back().p;
    const auto b =
        std::upper_bound(nodes.begin(), nodes.end(), s,
                         [](double length, const PathNode& node) { return length < node.s; });
    const auto& a = *(b - 1);
    const double t = (s - a.s) / (b->s - a.s);
    return {std::lerp(a.p.x, b->p.x, t), std::lerp(a.p.z, b->p.z, t)};
}

namespace {
double rutWeight(const RoadHit& road) {
    if (road.trail)
        return 0;
    const double lane = road.halfWidth * (.50 + .035 * std::sin(road.along * .24));
    return std::exp(-std::pow((road.distance - lane) / std::max(.12, road.halfWidth * .115), 2.));
}
} // namespace
Surface::Surface(const Recipe& r) : recipe(r) {
    nx = std::max(1, int(std::ceil(r.terrain.width / r.terrain.spacing)));
    nz = std::max(1, int(std::ceil(r.terrain.depth / r.terrain.spacing)));
    if (uint64_t(nx + 1) * (nz + 1) > 1500000)
        throw std::invalid_argument("land grid exceeds vertex budget");
    dx = r.terrain.width / nx;
    dz = r.terrain.depth / nz;
    for (const auto& source : r.routes) {
        PreparedRoute road{routeNodes(source), source.width, source.trail, source.wear};
        for (auto& node : road.nodes) {
            // Grade follows the hill along the centerline; a short longitudinal
            // filter removes bumps before the crossfall and verges are formed.
            const double w = source.trail ? .65 : 1.50;
            auto mid = raw(node.p, false);
            node.grade = .5 * mid + .25 * (raw(sample(road.nodes, node.s - w), false) +
                                           raw(sample(road.nodes, node.s + w), false));
        }
        // Fit the nearest grade-limited profile above and below the survey,
        // then split the cut/fill equally. This smooths both climbing and
        // descending bends without imposing a constant pitch on the road.
        auto cut = road.nodes, fill = road.nodes;
        const double maxGrade = road.trail ? .31 : .19;
        auto constrain = [&](size_t to, size_t from) {
            const double rise = maxGrade * std::abs(road.nodes[to].s - road.nodes[from].s);
            cut[to].grade = std::min(cut[to].grade, cut[from].grade + rise);
            fill[to].grade = std::max(fill[to].grade, fill[from].grade - rise);
        };
        for (size_t i = 1; i < road.nodes.size(); ++i)
            constrain(i, i - 1);
        for (size_t i = road.nodes.size() - 1; i > 0; --i)
            constrain(i - 1, i);
        for (size_t i = 0; i < road.nodes.size(); ++i)
            road.nodes[i].grade = .5 * (cut[i].grade + fill[i].grade);
        routes.push_back(std::move(road));
    }
}
double Surface::raw(Point p, bool relief) const {
    const auto seed = recipe.terrain.seed;
    double height = (noise(p.x * .037, p.z * .037, seed) - .5) * .95 +
                    (noise(p.x * .086, p.z * .086, seed + 7) - .5) * .23;
    for (const auto& r : recipe.ridges) {
        // Warped elliptical ridges retain their named summit and taper into
        // gullies. The same coordinate basis works for nearby banks and peaks.
        const double x = (p.x - r.center.x) / r.radii.x, z = (p.z - r.center.z) / r.radii.z;
        const double d = std::hypot(x, z);
        if (d > 3.2)
            continue;
        const double variation = noise(x * 2.7, z * 2.7, featureSeed(seed, r.id)) - .5;
        const double warped = d * (1 + .27 * variation) + .12 * d * std::sin(3.1 * x - 2.4 * z);
        double profile = std::exp(-2.05 * warped * warped);
        if (r.ruggedness > 0) {
            const uint32_t rockSeed = featureSeed(seed, r.id);
            // The crest meanders along the major axis of the feature. The
            // main arête carries secondary summits with descending oblique
            // rock ribs on either side. All offsets vanish at its named center.
            double along = r.radii.x >= r.radii.z ? x : z;
            double across = r.radii.x >= r.radii.z ? z : x;
            const double phase = 2 * pi * noise(3, 8, rockSeed);
            const double crest = .18 * (std::sin(3.6 * along + phase) - std::sin(phase)) +
                                 .10 * (noise(along * 5, 2, rockSeed) - noise(0, 2, rockSeed));
            const double flank = across - crest;
            const double rib = along * (6.4 + .8 * std::cos(phase)) +
                               std::abs(flank) * 1.8 * std::sin(phase + 2.7 * along) +
                               .46 * (noise(4 * along, 4 * across, rockSeed) - .5);
            const double gullies = 1. - std::abs(std::cos(rib * pi));
            const double saddle = .26 * std::pow(std::abs(std::sin(5.8 * along + phase)), 1.3) *
                                  smooth(0, .32, std::abs(along));
            const double spine =
                (1 - saddle) * std::exp(-1.48 * along * along - 2.36 * std::abs(flank));
            const double apron = .65 * std::exp(-1.30 * along * along - 2.1 * flank * flank);
            double alpine =
                std::max(spine, apron) - .31 * gullies * smooth(0, .37, std::abs(flank)) * apron;
            alpine += .09 * (noise(along * 13, across * 9, rockSeed + 17) - .5) *
                      smooth(0, .21, d) * apron;
            profile = std::lerp(profile, alpine, r.ruggedness);
        }
        height += r.height * profile;
    }
    if (relief)
        height += .12 * (noise(p.x * .47, p.z * .47, seed + 34) - .5) +
                  .055 * (noise(p.x * 1.25, p.z * 1.25, seed + 35) - .5);
    return height;
}
namespace {
RoadHit nearestOn(const PreparedRoute& road, Point p, SurfaceStage stage) {
    double d2 = std::numeric_limits<double>::infinity(), s = 0, grade = 0;
    for (size_t i = 1; i < road.nodes.size(); ++i) {
        const auto& a = road.nodes[i - 1];
        const auto& b = road.nodes[i];
        const double x = b.p.x - a.p.x, z = b.p.z - a.p.z;
        const double t =
            std::clamp(((p.x - a.p.x) * x + (p.z - a.p.z) * z) / (x * x + z * z), 0., 1.);
        const double ex = p.x - (a.p.x + t * x), ez = p.z - (a.p.z + t * z),
                     candidate = ex * ex + ez * ez;
        if (candidate < d2) {
            d2 = candidate;
            s = std::lerp(a.s, b.s, t);
            grade = std::lerp(a.grade, b.grade, t);
        }
    }
    const double d = std::sqrt(d2);
    const double wear = stage == SurfaceStage::Graded ? 0. : road.wear;
    const double half =
        road.width * .5 * (1 + wear * (.070 * std::sin(.53 * s) + .12 * std::sin(.14 * s + 1.7)));
    return {d, half, s, grade, d - half, road.trail, wear};
}
} // namespace
RoadHit Surface::nearest(Point p) const {
    RoadHit best;
    for (const auto& road : routes) {
        auto hit = nearestOn(road, p, SurfaceStage::Worn);
        if (hit.edge < best.edge)
            best = hit;
    }
    return best;
}
double Surface::sampledHeight(Point p, SurfaceStage stage) const {
    // At forks the footpath grades into the cart road. Blend by actual verge
    // distance instead of jumping to the bed of the closest centerline.
    std::array<double, 2> weights{}, heights{};
    for (const auto& definition : routes) {
        const auto road = nearestOn(definition, p, stage);
        const double shoulder = road.trail ? .72 : 1.65;
        if (road.edge >= shoulder)
            continue;
        const double crown = .065 * (1 - smooth(0, road.halfWidth, road.distance));
        // Ruts become shallow on firm, stony sections and deepen in soft pockets.
        const double soft =
            noise(road.along * .17, p.x * .32 + p.z * .11, recipe.terrain.seed + 78);
        const double bed =
            road.grade +
            (road.trail ? -.012 - .032 * road.wear
                        : crown * (.35 + .42 * road.wear) -
                              (.040 + .059 * soft) * road.wear * rutWeight(road) - .09) +
            .025 * (noise(p.x * 1.8, p.z * 1.8, recipe.terrain.seed) - .5);
        const size_t i = road.trail ? 0 : 1;
        const double w = 1 - smooth(-.15, shoulder, road.edge);
        weights[i] += w;
        heights[i] += w * bed;
    }
    double y = raw(p, true);
    for (size_t i = 0; i < 2; ++i)
        if (weights[i] > 0)
            y = std::lerp(y, heights[i] / weights[i], std::min(1., weights[i]));
    return y;
}
Point Surface::pos(int x, int z) const {
    return {x * dx - .5 * recipe.terrain.width, z * dz - .5 * recipe.terrain.depth};
}
double Surface::gridHeight(int x, int z, SurfaceStage stage) const {
    if (stage == SurfaceStage::Graded || grid.empty())
        return static_cast<float>(sampledHeight(pos(x, z), stage));
    return grid[size_t(z) * (nx + 1) + x];
}
void Surface::makeGrid() {
    std::vector<float> result(size_t(nx + 1) * (nz + 1));
    for (int z = 0; z <= nz; ++z)
        for (int x = 0; x <= nx; ++x)
            result[size_t(z) * (nx + 1) + x] = float(sampledHeight(pos(x, z), SurfaceStage::Worn));
    grid = std::move(result);
}
double Surface::height(Point p, SurfaceStage stage) const {
    const double gx = std::clamp((p.x + .5 * recipe.terrain.width) / dx, 0., double(nx));
    const double gz = std::clamp((p.z + .5 * recipe.terrain.depth) / dz, 0., double(nz));
    const int x = std::min(int(gx), nx - 1), z = std::min(int(gz), nz - 1);
    const double u = gx - x, v = gz - z;
    const double b = gridHeight(x + 1, z, stage), c = gridHeight(x, z + 1, stage);
    if (u + v <= 1)
        return (1 - u - v) * gridHeight(x, z, stage) + u * b + v * c;
    return (u + v - 1) * gridHeight(x + 1, z + 1, stage) + (1 - u) * c + (1 - v) * b;
}
Vec3 Surface::normal(Point p) const {
    const double delta = std::min(dx, dz) * .5;
    return normalized({height({p.x - delta, p.z}) - height({p.x + delta, p.z}), 2 * delta,
                       height({p.x, p.z - delta}) - height({p.x, p.z + delta})});
}

namespace {
// Duff follows the fall radius of a cedar and the stocking density of a grove.
// Its mottling and gravel fields use world coordinates so their scale survives a camera move.
double duffCover(const Recipe& recipe, Point p) {
    double cover = 0;
    for (const auto& tree : recipe.cedars) {
        const Point fall{tree.at.x + tree.lean.x * .19, tree.at.z + tree.lean.z * .19};
        const double radius = tree.height * .32;
        if (std::abs(p.x - fall.x) > radius * 1.20 || std::abs(p.z - fall.z) > radius * 1.20)
            continue;
        cover = std::max(cover, 1. - smooth(radius * .32, radius * 1.20, distance(p, fall)));
    }
    for (const auto& grove : recipe.groves) {
        const double spread = grove.size * .22;
        const double dx = (p.x - grove.center.x) / (grove.radii.x + spread);
        const double dz = (p.z - grove.center.z) / (grove.radii.z + spread);
        if (std::abs(dx) > 1.10 || std::abs(dz) > 1.10)
            continue;
        const double density =
            std::min(1., grove.count * spread * spread / (grove.radii.x * grove.radii.z));
        cover = std::max(cover, density * (1. - smooth(.45, 1.10, std::hypot(dx, dz))));
    }
    return cover;
}
struct GroundPoint {
    Vec3 pos, normal, fieldColor, roadColor;
    double edge;
    uint32_t groundId, roadId;
};
uint32_t sideVertex(Scene& scene, GroundPoint& point, bool road) {
    auto& id = road ? point.roadId : point.groundId;
    if (id == UINT32_MAX)
        id = vertex(scene, point.pos, point.normal, road ? point.roadColor : point.fieldColor,
                    road ? Road : Ground);
    return id;
}
GroundPoint edgePoint(const GroundPoint& a, const GroundPoint& b) {
    const double t = a.edge / (a.edge - b.edge);
    return {mix(a.pos, b.pos, t),
            normalized(mix(a.normal, b.normal, t)),
            mix(a.fieldColor, b.fieldColor, t),
            mix(a.roadColor, b.roadColor, t),
            0,
            UINT32_MAX,
            UINT32_MAX};
}
void groundTriangle(Scene& scene, GroundPoint& a, GroundPoint& b, GroundPoint& c) {
    GroundPoint* corners[] = {&a, &b, &c};
    if ((a.edge <= 0) == (b.edge <= 0) && (a.edge <= 0) == (c.edge <= 0)) {
        const bool road = a.edge <= 0;
        auto ia = sideVertex(scene, a, road), ib = sideVertex(scene, b, road),
             ic = sideVertex(scene, c, road);
        face(scene, ia, ib, ic);
        return;
    }
    // Split mixed triangles exactly on the traced verge. New vertices lie on
    // the original triangle, keeping the walking surface identical to the mesh.
    for (bool road : {false, true}) {
        std::array<uint32_t, 4> ids{};
        size_t count = 0;
        for (int i = 0; i < 3; ++i) {
            auto& from = *corners[i];
            auto& to = *corners[(i + 1) % 3];
            const bool inside = road ? from.edge <= 0 : from.edge >= 0;
            if (inside)
                ids[count++] = sideVertex(scene, from, road);
            if ((from.edge < 0 && to.edge > 0) || (from.edge > 0 && to.edge < 0)) {
                auto v = edgePoint(from, to);
                ids[count++] = sideVertex(scene, v, road);
            }
        }
        for (size_t i = 2; i < count; ++i)
            face(scene, ids[0], ids[i - 1], ids[i]);
    }
}
void terrainGeometry(const Surface& s, Scene& scene) {
    const auto seed = s.recipe.terrain.seed;
    auto samplePoint = [&](Point p, double y, Vec3 n) {
        auto road = s.nearest(p);
        const double broad = noise(p.x * .10, p.z * .10, seed + 21);
        const double fine = noise(p.x * .86, p.z * .86, seed + 47);
        Vec3 field =
            mix({.29, .32, .17}, {.55, .52, .31}, std::clamp(.65 * broad + .35 * fine, 0., 1.));
        field = mix(field, {.44, .40, .32}, std::clamp((.91 - n.y) * 2.6, 0., .8));
        for (const auto& ridge : s.recipe.ridges) {
            if (ridge.ruggedness == 0)
                continue;
            double rx = (p.x - ridge.center.x) / ridge.radii.x,
                   rz = (p.z - ridge.center.z) / ridge.radii.z;
            double influence = ridge.ruggedness * (1 - smooth(.5, 1.7, std::hypot(rx, rz)));
            if (influence <= 0)
                continue;
            // Cooler wooded folds and lighter exposed faces follow the real
            // surface normal, so ridge coloration also works from the far side.
            double rocky = smooth(.13, .60, 1 - n.y + .18 * noise(p.x * .18, p.z * .18, seed + 91));
            Vec3 mountain = mix({.22, .305, .235}, {.47, .46, .42}, rocky);
            mountain = times(mountain, .83 + .32 * noise(p.x * .15, p.z * .15, seed + 102));
            field = mix(field, mountain, influence * .90);
        }
        const double duff = duffCover(s.recipe, p);
        const double clod = noise(p.x * 3.4, p.z * 3.4, seed + 63);
        const double deposit = .46 * fine + .34 * clod + .20 * broad;
        Vec3 humus = mix({.255, .199, .149}, {.46, .37, .245}, deposit);
        // Turf breaks apart on steep convex banks, exposing broken mineral soil.
        // Small hollows and sheltered ledges retain darker, greener moss.
        const double relief = .25 * (s.height({p.x - .54, p.z}) + s.height({p.x + .54, p.z}) +
                                     s.height({p.x, p.z - .54}) + s.height({p.x, p.z + .54})) -
                              y;
        const double slope = smooth(.07, .52, std::hypot(n.x, n.z));
        const double soilBreak =
            smooth(.30, .67, .51 * clod + .32 * fine + .17 * broad - 3.1 * relief);
        const double moss = smooth(.37, .71, .57 * fine + .25 * clod + .18 * broad + 2.6 * relief);
        const Vec3 sod = mix({.265, .313, .142}, {.441, .45, .208}, clod);
        field = mix(field, sod, moss * (.30 + .53 * slope));
        field = mix(field, mix({.274, .202, .147}, {.456, .36, .243}, deposit),
                    slope * soilBreak * .91);
        field = mix(field, humus, duff * (.57 + .38 * fine));
        Vec3 dirt = mix({.38, .311, .257}, {.595, .519, .442}, smooth(.15, .85, deposit));
        const double wheel = rutWeight(road) * road.wear;
        const double crownGrowth = (1. - smooth(.12, .37, road.distance / road.halfWidth)) *
                                   (road.trail ? 0. : road.wear) *
                                   smooth(.40, .71, .67 * fine + .33 * broad);
        dirt = mix(dirt, mix(humus, field, .34), crownGrowth * .73);
        dirt = mix(dirt, {.625, .543, .475}, wheel * (.20 + .42 * fine));
        const double shoulder = std::min(.85, road.halfWidth * .70);
        // Unmaintained road edges fray in sheets at decimetre and metre scales.
        // Keep the color continuous across the dirt / field material boundary.
        const double edge = road.edge + shoulder * ((fine - .5) * 1.07 + (clod - .5) * .66) *
                                            (.58 + .42 * road.wear);
        const Vec3 shoulderColor =
            mix(mix(dirt, humus, duff * .5), field, smooth(-shoulder, shoulder * 1.28, edge));
        dirt = mix(dirt, shoulderColor, smooth(-shoulder, 0., edge));
        field = mix(field, shoulderColor, 1. - smooth(0., shoulder * 1.28, edge));
        return GroundPoint{{p.x, y, p.z}, n, field, dirt, edge, UINT32_MAX, UINT32_MAX};
    };
    std::vector<GroundPoint> points;
    points.reserve(size_t(s.nx + 1) * (s.nz + 1));
    for (int z = 0; z <= s.nz; ++z)
        for (int x = 0; x <= s.nx; ++x) {
            auto p = s.pos(x, z);
            points.push_back(samplePoint(p, s.gridHeight(x, z), s.normal(p)));
        }
    auto detailTriangle = [&](auto&& self, GroundPoint& a, GroundPoint& b, GroundPoint& c,
                              int depth) -> void {
        if (depth == 0) {
            groundTriangle(scene, a, b, c);
            return;
        }
        auto mid = [&](const GroundPoint& p, const GroundPoint& q) {
            Vec3 v = mix(p.pos, q.pos, .50);
            return samplePoint({v.x, v.z}, v.y, normalized(plus(p.normal, q.normal)));
        };
        auto ab = mid(a, b), ac = mid(a, c), bc = mid(b, c);
        self(self, a, ab, ac, depth - 1);
        self(self, ab, b, bc, depth - 1);
        self(self, ac, bc, c, depth - 1);
        self(self, bc, ac, ab, depth - 1);
    };
    for (int z = 0; z < s.nz; ++z)
        for (int x = 0; x < s.nx; ++x) {
            const size_t i = size_t(z) * (s.nx + 1) + x;
            auto& a = points[i];
            auto& b = points[i + 1];
            auto& c = points[i + s.nx + 1];
            auto& d = points[i + s.nx + 2];
            const double margin = std::max(s.dx, s.dz);
            const double lo = std::min({a.edge, b.edge, c.edge, d.edge});
            const double hi = std::max({a.edge, b.edge, c.edge, d.edge});
            const int resolution = lo < margin ? (hi > -margin ? 3 : 2) : 0;
            detailTriangle(detailTriangle, a, c, b, resolution);
            detailTriangle(detailTriangle, b, c, d, resolution);
        }
}

// Make one partly embedded, broken piece of stone. Each face carries its own
// normal and a little mineral variation; the upper rim follows the ground slope.
void stoneChip(Scene& scene, const Surface& s, Point p, double radius, Random& rng) {
    const double angle = rng.between(-pi, pi), aspect = rng.between(.49, .88);
    const double tone = rng.unit();
    const Vec3 color = mix({.33, .315, .29}, {.59, .56, .50}, tone);
    Vec3 rim[5];
    for (int k = 0; k < 5; ++k) {
        const double a = (k + rng.between(-.17, .17)) * 2 * pi / 5;
        const double x = std::cos(a) * radius * rng.between(.80, 1.12);
        const double z = std::sin(a) * radius * aspect;
        Point q{p.x + x * std::cos(angle) - z * std::sin(angle),
                p.z + x * std::sin(angle) + z * std::cos(angle)};
        rim[k] = {q.x, s.height(q) - radius * .09, q.z};
    }
    const Vec3 top{p.x, s.height(p) + radius * rng.between(.23, .62), p.z};
    for (int k = 0; k < 5; ++k) {
        const Vec3 b = rim[(k + 1) % 5], c = rim[k];
        const Vec3 n = cross(minus(b, top), minus(c, top));
        const Vec3 pigment = times(color, rng.between(.86, 1.08));
        auto i = vertex(scene, top, n, pigment, Stone);
        vertex(scene, b, n, pigment, Stone);
        vertex(scene, c, n, pigment, Stone);
        face(scene, i, i + 1, i + 2);
    }
}

void dryFragment(Scene& scene, const Surface& s, Point p, double size, bool splinter, Random& rng) {
    const double theta = rng.between(0, 2 * pi);
    const double halfWidth = size * (splinter ? rng.between(.014, .034) : rng.between(.13, .26));
    const double curl = size * rng.between(.025, .085);
    const Vec3 color = mix({.285, .181, .098}, {.65, .48, .269}, rng.unit());
    auto tip = [&](double along, double side, double lift) {
        Point q{p.x + along * size * std::cos(theta) - side * halfWidth * std::sin(theta),
                p.z + along * size * std::sin(theta) + side * halfWidth * std::cos(theta)};
        return Vec3{q.x, s.height(q) + .001 + lift * curl, q.z};
    };
    const Vec3 root = tip(-.46, 0, .09), end = tip(.54, .23, .50), ridge = tip(.02, -.04, .91);
    std::array<Vec3, 6> outline{root, tip(-.26, -.75, .20), tip(.15, -1, .23),
                                end,  tip(.20, .60, .12),   tip(-.19, .93, .07)};
    for (size_t k = 0; k < outline.size(); ++k) {
        const Vec3 b = outline[(k + 1) % outline.size()], c = outline[k];
        const Vec3 normal = cross(minus(b, ridge), minus(c, ridge));
        const auto i = vertex(scene, ridge, normal, times(color, 1.06), Timber);
        vertex(scene, b, normal, color, Timber);
        vertex(scene, c, normal, color, Timber);
        face(scene, i, i + 1, i + 2);
    }
}

void mossCushion(Scene& scene, const Surface& s, Point p, double r, Random& rng) {
    const double start = rng.between(0., 2 * pi);
    const Vec3 normal = s.normal(p);
    const Vec3 moss = mix({.22, .27, .11}, {.43, .45, .21}, rng.unit());
    const auto top =
        vertex(scene, {p.x, s.height(p) + r * rng.between(.08, .16), p.z}, normal, moss, Ground);
    for (int i = 0; i < 8; ++i) {
        double angle = start + (i + rng.between(-.18, .18)) * 2 * pi / 8;
        const double spread = r * rng.between(.57, 1.14);
        const double dx = spread * std::cos(angle), dz = spread * std::sin(angle);
        Point q{p.x + dx, p.z + dz};
        vertex(scene, {q.x, s.height(q) - .005, q.z},
               detail::plus(normal, {dx / r * .2, 0, dz / r * .2}),
               times(moss, rng.between(.55, .88)), Ground);
    }
    for (uint32_t i = 0; i < 8; ++i)
        face(scene, top, top + 1 + (i + 1) % 8, top + 1 + i);
}
} // namespace

void rockFoot(Scene& scene, const Surface& s, Point p, double height, uint32_t seed) {
    Random rng{hash(seed + 5271)};
    const auto n = s.normal(p);
    // Soil and trunk litter lodge against the uphill face. Eroded mineral chips
    // settle lower down in several fans, breaking the rock-to-turf seam.
    const double slope = std::hypot(n.x, n.z);
    const double fall = slope > .03 ? std::atan2(n.z, n.x) : rng.between(-pi, pi);
    const unsigned patches = 4 + unsigned(rng.unit() * 5);
    for (unsigned k = 0; k < patches; ++k) {
        const bool vegetated = rng.unit() < .67;
        const double angle = fall + (vegetated ? pi : 0.) + rng.between(-1.56, 1.56);
        const double extent = std::min(height, 2.) * rng.between(.57, 1.40);
        const Point center{p.x + std::cos(angle) * extent, p.z + std::sin(angle) * extent};
        const double radius = std::clamp(height * .47, .085, .52);
        for (unsigned j = 0; j < 12; ++j) {
            Point q{center.x + radius * rng.between(-1., 1.),
                    center.z + radius * rng.between(-1., 1.)};
            if (std::abs(q.x) > s.recipe.terrain.width * .5 ||
                std::abs(q.z) > s.recipe.terrain.depth * .5 || s.nearest(q).edge < -.16)
                continue;
            if (vegetated && rng.unit() < .78) {
                mossCushion(scene, s, q, radius * rng.between(.09, .49), rng);
            } else if (vegetated) {
                dryFragment(scene, s, q, rng.between(.034, .15), rng.unit() < .57, rng);
            } else {
                stoneChip(scene, s, q, radius * rng.between(.06, .35), rng);
            }
        }
    }
}

void roadDeposits(Scene& scene, const Surface& s, const Route& route,
                  const std::vector<PathNode>& path, uint32_t seed) {
    const double length = path.back().s;
    const double strip = std::min(route.width, 3.2), half = .5 * route.width + strip;
    const int candidates = int(std::min(48000., std::ceil(length * 2 * half * 68.)));
    for (int i = 0; i < candidates; ++i) {
        Random rng{hash(seed ^ hash(unsigned(i) + 8321))};
        const double along = length * (i + rng.unit()) / candidates;
        const Point center = sample(path, along);
        const Point a = sample(path, std::max(0., along - .1)),
                    b = sample(path, std::min(length, along + .1));
        const double span = distance(a, b);
        if (span < 1.e-7)
            continue;
        const double offset = rng.between(-half, half);
        const Point p{center.x + offset * (b.z - a.z) / span,
                      center.z - offset * (b.x - a.x) / span};
        if (std::abs(p.x) > s.recipe.terrain.width * .5 ||
            std::abs(p.z) > s.recipe.terrain.depth * .5)
            continue;
        // Rain and wheels sweep loose material out of the travelled lane. The
        // banks and the lee of the cedar accumulate larger, darker fragments.
        const auto road = s.nearest(p);
        const double wheel =
            road.trail ? (1. - smooth(.20, .92, road.distance / road.halfWidth)) : rutWeight(road);
        const double unswept = 1. - wheel * std::lerp(.34, .91, road.wear);
        const double shoulder = smooth(-std::min(.75, strip), .12, road.edge);
        const double duff = duffCover(s.recipe, p);
        const double pocket = smooth(.19, .81,
                                     .63 * noise(p.x * 1.72, p.z * 1.72, seed) +
                                         .37 * noise(p.x * .46, p.z * .46, seed + 29));
        const double reach = std::lerp(std::min(.95, strip), strip, duff);
        const double likelihood = (.10 + .55 * pocket + duff * shoulder * .44) * unswept *
                                  (.57 + .43 * shoulder) *
                                  (1. - smooth(reach * .65, reach, road.edge));
        if (rng.unit() > likelihood)
            continue;
        if (rng.unit() < .055 + duff * (.24 + .58 * shoulder) + .12 * shoulder) {
            const bool woody = rng.unit() < .46;
            const double size = rng.between(.029, .099) * (woody ? rng.between(1.2, 2.3) : 1.);
            dryFragment(scene, s, p, size, woody, rng);
        } else {
            const double size = .006 + .044 * std::pow(rng.unit(), 2.7) * (.55 + .64 * shoulder);
            stoneChip(scene, s, p, size, rng);
        }
    }
}
} // namespace forge::land::detail

namespace forge::land {
double routeLength(const Route& r) { return detail::routeNodes(r).back().s; }
Point sampleRoute(const Route& r, double distance) {
    return detail::sample(detail::routeNodes(r), distance);
}
double heightAt(const Recipe& recipe, Point p) { return detail::Surface(recipe).height(p); }
Scene buildScene(const Recipe& recipe) {
    detail::Surface surface(recipe);
    surface.makeGrid();
    Scene scene;
    detail::terrainGeometry(surface, scene);
    scene.parts.push_back({recipe.terrain.id, 0, scene.indices.size()});
    detail::vegetation(recipe, surface, scene);
    return scene;
}
} // namespace forge::land
