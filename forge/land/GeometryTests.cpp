#include "Review.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <tuple>

namespace {
using namespace forge;
using namespace forge::land;

void require(bool value, const std::string& message) {
    if (!value)
        throw std::runtime_error(message);
}
void close(double actual, double expected, double tolerance, const char* label) {
    if (!std::isfinite(actual) || std::abs(actual - expected) > tolerance)
        throw std::runtime_error(std::string(label) + " expected " + std::to_string(expected) +
                                 ", got " + std::to_string(actual));
}
double distance(Point a, Point b) { return std::hypot(a.x - b.x, a.z - b.z); }

Recipe site() {
    Recipe r;
    r.id = "valley";
    r.terrain = {"soil", 20, 20, 0.8, 713};
    r.ridges = {{"rise", {2, 2}, {3.5, 3}, 1.8}};
    r.routes = {{"lane", false, 2, {{0, -8}, {-2, -4}, {1, 0}, {0, 5}}}};
    r.outcrops = {{"bank", {-6, 3}, {1.0, 1.2}, 4, 0.55}};
    r.gates = {{"arch", {0, 5}, 3.2, 2.4, 0}};
    return r;
}

const Part& byName(const Scene& s, const std::string& id) {
    auto it =
        std::find_if(s.parts.begin(), s.parts.end(), [&](const Part& p) { return p.id == id; });
    require(it != s.parts.end(), "missing part " + id);
    return *it;
}
auto components(const Vertex& v) {
    return std::tie(v.x, v.y, v.z, v.nx, v.ny, v.nz, v.r, v.g, v.b, v.material);
}
bool partsMatch(const Scene& first, const Scene& second, const std::string& id) {
    const Part& a = byName(first, id);
    const Part& b = byName(second, id);
    if (a.indexCount != b.indexCount || a.indexCount == 0)
        return false;
    for (size_t i = 0; i < a.indexCount; ++i) {
        const auto& av = first.vertices.at(first.indices.at(a.firstIndex + i));
        const auto& bv = second.vertices.at(second.indices.at(b.firstIndex + i));
        if (components(av) != components(bv))
            return false;
    }
    return true;
}
void samePart(const Scene& first, const Scene& second, const std::string& id) {
    require(partsMatch(first, second, id), id + " changed its triangles or vertex attributes");
}

void autumnColor() {
    auto site = Recipe{};
    site.terrain = {"soil", 12, 12, .5, 149};
    site.groves = {{"wood", {0, 0}, {2, 2}, 2, 4, true, 0.}};
    const auto green = buildScene(site);
    site.groves.front().autumn = 1.;
    const auto gold = buildScene(site);
    require(gold.indices == green.indices && gold.vertices.size() == green.vertices.size(),
            "seasonal foliage edit moved tree topology");
    size_t changed = 0;
    for (size_t i = 0; i < green.vertices.size(); ++i) {
        const auto& a = green.vertices[i];
        const auto& b = gold.vertices[i];
        require(a.x == b.x && a.y == b.y && a.z == b.z && a.nx == b.nx && a.ny == b.ny &&
                    a.nz == b.nz,
                "seasonal foliage edit moved the tree");
        if (a.r != b.r || a.g != b.g || a.b != b.b) {
            require(a.material == Leaves && b.material == Leaves,
                    "only leaf color should vary by season");
            ++changed;
        }
    }
    require(changed > 0, "broadleaf geometry lacks authored autumn colors");
}
void establishedTreeOnWornVerge() {
    Recipe r = site();
    r.routes = {{"lane", false, 2.4, {{0, -8}, {0, 0}, {0, 7}}, 0}};
    r.cedars = {{"old_tree", {1.10, 0}, 9., {.5, .2}}};
    const auto fresh = buildScene(r);
    const auto anchor = anchorWorld(r, "old_tree", "ground");
    const double freshBed = heightAt(r, r.cedars.front().at);
    close(anchor.y, freshBed, 1.e-7, "unworn ground at established cedar");
    r.routes.front().wear = 1.;
    const auto worn = buildScene(r);
    require(std::abs(heightAt(r, r.cedars.front().at) - freshBed) > .001,
            "fixture needs surface wear at the cedar itself");
    samePart(fresh, worn, "old_tree");
    require(!partsMatch(fresh, worn, "lane") && !partsMatch(fresh, worn, "soil"),
            "wear must change the road and its underlying surface");
    close(anchorWorld(r, "old_tree", "ground").y, anchor.y, 1.e-7, "preserved cedar anchor");
    close(anchorWorld(r, "old_tree", "tip").y, anchor.y + r.cedars.front().height, 1.e-7,
          "preserved cedar tip");

    r.ridges.push_back({"raised_bank", r.cedars.front().at, {4., 4.}, 1.5});
    const auto reshaped = buildScene(r);
    require(anchorWorld(r, "old_tree", "ground").y > anchor.y + .4 &&
                !partsMatch(worn, reshaped, "old_tree"),
            "reshaping the bank must still replant the cedar");
}

void deterministicEdits(const Recipe& r, const Scene& base) {
    const auto repeat = buildScene(r);
    require(repeat.indices == base.indices && repeat.vertices.size() == base.vertices.size(),
            "repeated compilation changed mesh topology");
    require(base.parts.size() == repeat.parts.size(),
            "repeated compilation changed authored parts");
    size_t next = 0;
    for (size_t i = 0; i < base.parts.size(); ++i) {
        const auto& p = base.parts[i];
        require(p.id == repeat.parts[i].id && p.firstIndex == next &&
                    repeat.parts[i].firstIndex == next && p.indexCount % 3 == 0,
                "unstable or overlapping part ranges");
        next += p.indexCount;
        samePart(base, repeat, p.id);
    }
    require(next == base.indices.size(), "triangles missing feature ownership");

    // Insert an earlier feature in the same population on the opposite bank. Raw offsets shift;
    // comparing indexed vertex attributes detects both shared RNG and wrong part bookkeeping.
    auto edit = r;
    edit.outcrops.insert(edit.outcrops.begin(), {"new_bank", {6, -6}, {1, 1}, 3, .6});
    const auto after = buildScene(edit);
    require(byName(after, "new_bank").indexCount > 0, "site edit produced no geometry");
    require(byName(after, "bank").firstIndex > byName(base, "bank").firstIndex,
            "fixture failed to exercise an index relocation");
    for (const auto& part : base.parts)
        samePart(base, after, part.id);
}

void walkingSurface(const Recipe& r, const Scene& scene) {
    const auto& terrain = byName(scene, r.terrain.id);
    size_t road = 0, field = 0;
    // Compare to points on the actual uploaded triangles, including those split at road edges.
    // The evaluator must use the triangle plane, even between non-coplanar grid corners.
    for (size_t i = terrain.firstIndex; i < terrain.firstIndex + terrain.indexCount; i += 3) {
        const auto& a = scene.vertices.at(scene.indices.at(i));
        const auto& b = scene.vertices.at(scene.indices.at(i + 1));
        const auto& c = scene.vertices.at(scene.indices.at(i + 2));
        Point p{.17 * a.x + .31 * b.x + .52 * c.x, .17 * a.z + .31 * b.z + .52 * c.z};
        close(heightAt(r, p), .17 * a.y + .31 * b.y + .52 * c.y, .00002,
              "walking surface height (m)");
        if (a.material == Road)
            ++road;
        if (a.material == Ground)
            ++field;
    }
    require(road > 0 && field > 0, "walking surface test missed the road or field");

    const Point p{5.7, 2};
    const Vec3 goal{p.x, heightAt(r, p), p.z};
    const Camera down{"down", {6.8, goal.y + 5, p.z - 1.5}, goal, 56};
    const auto ground = pickSurface(scene, down, 1.6, .5, .5, r.terrain.id);
    const auto object = pickSurface(scene, down, 1.6, .5, .5);
    require(ground.has_value() && object && object->feature == "soil",
            "downward pick missed terrain");
    close(ground->world.y, goal.y, 2e-5, "ground ray intersection (m)");
    close(object->world.y, ground->world.y, 2e-5, "visible and walkable surfaces disagree");

    const auto lintel = anchorWorld(r, "arch", "lintel");
    const Camera gateView{"gate_view", {0, lintel.y, -5}, lintel, 54};
    const auto gate = pickSurface(scene, gateView, 1.6, .5, .5);
    require(gate && gate->feature == "arch", "visible named gate lost to background geometry");
}

void arcLength(const Route& curve) {
    const double length = routeLength(curve);
    double polygon = 0;
    for (size_t i = 1; i < curve.points.size(); ++i)
        polygon += distance(curve.points[i - 1], curve.points[i]);
    require(std::isfinite(length) && length >= polygon - 1e-6 && length < polygon * 1.25,
            "curve length inconsistent with authored control points");
    require(distance(sampleRoute(curve, -1), curve.points.front()) < 1e-10 &&
                distance(sampleRoute(curve, length + 1), curve.points.back()) < 1e-10,
            "route endpoints did not clamp");
    const Route straight{"straight", false, 1, {{-2, -1}, {1, 3}, {4, 7}}};
    close(routeLength(straight), 10, 1e-9, "straight route length (m)");
    for (int i = 0; i <= 10; ++i) {
        const auto p = sampleRoute(straight, i);
        close(p.x, -2 + .6 * i, 1e-9, "arc-distance sample X (m)");
        close(p.z, -1 + .8 * i, 1e-9, "arc-distance sample Z (m)");
    }
}

void imageCorrespondence() {
    const Camera camera{"front", {0, 0, 0}, {0, 0, 1}, 90};
    // FOV 90 and aspect 2 imply half extents of 8m x 4m at a positive Z depth of 4m.
    const auto p = project(camera, {2, 1, 4}, 2);
    require(p.has_value(), "front-facing point did not project");
    close(p->u, .625, 1e-10, "reference U");
    close(p->v, .375, 1e-10, "reference V");
    close(p->depth, 4, 1e-10, "forward depth");
    const auto ray = cameraRay(camera, 2, p->u, p->v);
    const double length = std::sqrt(21.0);
    close(ray.x, 2 / length, 1e-10, "image ray X");
    close(ray.y, 1 / length, 1e-10, "image ray Y");
    close(ray.z, 4 / length, 1e-10, "image ray Z");
    require(!project(camera, {0, 0, -2}, 2), "point behind camera projected");

    Scene layers;
    auto triangle = [&](const std::string& name, float z, bool reversed, Material material) {
        const auto base = static_cast<uint32_t>(layers.vertices.size());
        auto first = layers.indices.size();
        for (auto p : {Point{-1, -1}, Point{1, -1}, Point{0, 1}}) {
            layers.vertices.push_back({float(p.x), float(p.z), z, 0, 0, 1, 1, 1, 1, material});
        }
        layers.indices.insert(layers.indices.end(),
                              {base, base + (reversed ? 2u : 1u), base + (reversed ? 1u : 2u)});
        layers.parts.push_back({name, first, 3});
    };
    triangle("far", 4, false, Ground);
    triangle("front", 2, true, Timber);
    triangle("clipped", .01, false, Stone);
    auto hit = pickSurface(layers, camera, 2, .5, .5);
    require(hit && hit->feature == "front" && hit->material == Timber,
            "wrong picked surface or material");
    close(hit->world.z, 2, 1e-9, "frontmost double-sided hit (m)");
    require(!pickSurface(layers, camera, 2, .98, .02), "background picked invisible geometry");
}
} // namespace

int main() {
    try {
        auto r = site();
        const auto scene = buildScene(r);
        deterministicEdits(r, scene);
        autumnColor();
        establishedTreeOnWornVerge();
        walkingSurface(r, scene);
        arcLength(r.routes.front());
        imageCorrespondence();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
