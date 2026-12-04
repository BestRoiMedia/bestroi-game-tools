#include "forge/DojoAdapter.hpp"
#include <cmath>
#include <filesystem>
#include <fstream>
#include <manifold/manifold.h>
#include <stdexcept>
namespace forge {
static manifold::vec3 v(Vec3 p) { return {p.x, p.y, p.z}; }
static void destination(const std::string& path, bool replace) {
    auto p = std::filesystem::path(path);
    if (!replace && std::filesystem::exists(p))
        throw std::invalid_argument("destination exists");
    if (p.has_parent_path())
        std::filesystem::create_directories(p.parent_path());
}
void writeDojoAssembly(const std::vector<ScenePart>& parts, const std::string& path, bool replace) {
    if (parts.empty() || parts.size() > 100000)
        throw std::invalid_argument("assembly requires 1-100000 parts");
    std::vector<Metrics> measured;
    for (const auto& part : parts) {
        if (part.parent < -1 || part.parent >= int32_t(parts.size()) ||
            !std::isfinite(part.color.x + part.color.y + part.color.z + part.strength) ||
            part.strength <= 0)
            throw std::invalid_argument("invalid parent, color or strength");
        if (part.material > 11 ||
            !std::isfinite(part.position.x + part.position.y + part.position.z))
            throw std::invalid_argument("invalid material or position");
        for (auto support : part.supports)
            if (support < 0 || size_t(support) >= parts.size())
                throw std::invalid_argument("support index outside assembly");
        measured.push_back(inspect(part.mesh));
    }
    for (size_t i = 0; i < parts.size(); i++) {
        int parent = parts[i].parent;
        size_t depth = 0;
        while (parent >= 0) {
            if (size_t(parent) == i || ++depth > parts.size())
                throw std::invalid_argument("cyclic scene attachment");
            parent = parts[parent].parent;
        }
    }
    destination(path, replace);
    std::ofstream out(path, std::ios::binary);
    auto write = [&](auto value) {
        out.write(reinterpret_cast<const char*>(&value), sizeof(value));
    };
    bool v3 = false;
    for (auto& p : parts)
        v3 |= p.material > 5 || p.flags || p.parent >= 0;
    out.write(v3 ? "DOJOSC03" : "DOJOSC02", 8);
    write(uint32_t(parts.size()));
    for (size_t index = 0; index < parts.size(); index++) {
        const auto& part = parts[index];
        const auto& stats = measured[index];
        const auto& mesh = part.mesh;
        auto position = part.position;
        Vec3 center{(stats.minimum.x + stats.maximum.x) / 2,
                    (stats.minimum.y + stats.maximum.y) / 2,
                    (stats.minimum.z + stats.maximum.z) / 2};
        float data[19] = {float(position.x + center.x),
                          float(position.y + center.y),
                          float(position.z + center.z),
                          float((stats.maximum.x - stats.minimum.x) / 2),
                          float((stats.maximum.y - stats.minimum.y) / 2),
                          float((stats.maximum.z - stats.minimum.z) / 2),
                          float(part.color.x),
                          float(part.color.y),
                          float(part.color.z),
                          float(part.strength),
                          1,
                          0,
                          0,
                          0,
                          1,
                          0,
                          0,
                          0,
                          1};
        out.write(reinterpret_cast<char*>(data), sizeof(data));
        write(part.material);
        write(uint32_t(part.root));
        write(uint32_t(part.supports.size()));
        for (auto support : part.supports)
            write(support);
        if (v3) {
            write(part.flags);
            write(part.parent);
        }
        write(uint32_t(mesh.triangles.size()));
        std::vector<manifold::vec3> smooth(mesh.positions.size(), manifold::vec3(0.0));
        std::vector<std::vector<manifold::vec3>> adjacent(mesh.positions.size());
        bool curved = part.material == 6 || part.material == 5 || part.material == 10;
        if (curved)
            for (size_t i = 0; i < mesh.triangles.size(); i += 3) {
                auto a = v(mesh.positions[mesh.triangles[i]]),
                     b = v(mesh.positions[mesh.triangles[i + 1]]),
                     c = v(mesh.positions[mesh.triangles[i + 2]]);
                auto n = manifold::la::cross(b - a, c - a);
                for (int k = 0; k < 3; k++) {
                    smooth[mesh.triangles[i + k]] += n;
                    if (part.material != 6)
                        adjacent[mesh.triangles[i + k]].push_back(n);
                }
            }
        for (size_t i = 0; i < mesh.triangles.size(); i += 3) {
            auto a = v(mesh.positions[mesh.triangles[i]]),
                 b = v(mesh.positions[mesh.triangles[i + 1]]),
                 c = v(mesh.positions[mesh.triangles[i + 2]]);
            auto n = manifold::la::normalize(manifold::la::cross(b - a, c - a));
            bool cap = i / 3 < mesh.cutFaces.size() && mesh.cutFaces[i / 3];
            Vec3 regionColor = part.color;
            if (!cap && i / 3 < mesh.faceMaterials.size()) {
                const auto& region = mesh.faceMaterials[i / 3];
                if (region == "crevice_dirt")
                    regionColor = {part.color.x * .48, part.color.y * .48, part.color.z * .48};
                else if (region == "weathered_edge")
                    regionColor = {part.color.x * 1.20 + .01, part.color.y * 1.20 + .01,
                                   part.color.z * 1.20 + .01};
                else if (region == "top_dust")
                    regionColor = {part.color.x * .80 + .025, part.color.y * .80 + .025,
                                   part.color.z * .80 + .025};
                else if (region == "top_moss")
                    regionColor = {part.color.x * .60, part.color.y * .70 + .025,
                                   part.color.z * .55};
            }
            for (int k = 0; k < 3; k++) {
                auto original = v(mesh.positions[mesh.triangles[i + k]]) + v(part.position);
                auto p = v(mesh.positions[mesh.triangles[i + k]]) - v(center);
                auto normal = n;
                if (curved && (part.material != 6 || std::abs(n.y) < .8)) {
                    auto averaged = smooth[mesh.triangles[i + k]];
                    if (part.material != 6) {
                        averaged = manifold::vec3(0.0);
                        // Preserve chipped/slab edges instead of rounding every
                        // stone and footing into a polished pillow.
                        for (auto face : adjacent[mesh.triangles[i + k]]) {
                            auto length = manifold::la::length(face);
                            if (length > 1e-9 && manifold::la::dot(n, face / length) > .75)
                                averaged += face;
                        }
                    }
                    if (manifold::la::length(averaged) > 1e-9)
                        normal = manifold::la::normalize(averaged);
                }
                float u = std::abs(n.y) > .65  ? float(original.z / 1.2)
                          : std::abs(n.x) > .6 ? float(original.z / .8)
                                               : float(original.x / .8);
                float vv = std::abs(n.y) > .65 ? float(original.x / 2.7) : float(original.y / 2.7);
                if (part.material == 0) {
                    auto extent = v(stats.maximum) - v(stats.minimum);
                    if (extent.x > extent.y && extent.x > extent.z) {
                        vv = float(original.x / 2.7);
                        u = std::abs(n.y) > .65 ? float(original.z / .8) : float(original.y / .8);
                    } else if (extent.z > extent.y) {
                        vv = float(original.z / 2.7);
                        u = std::abs(n.y) > .65 ? float(original.x / .8) : float(original.y / .8);
                    }
                }
                float vertex[12] = {float(p.x),
                                    float(p.y),
                                    float(p.z),
                                    cap ? .48f : float(regionColor.x),
                                    cap ? .28f : float(regionColor.y),
                                    cap ? .12f : float(regionColor.z),
                                    float(normal.x),
                                    float(normal.y),
                                    float(normal.z),
                                    u,
                                    vv,
                                    cap ? 7.f : -1.f - float(part.material)};
                out.write(reinterpret_cast<char*>(vertex), sizeof(vertex));
            }
        }
    }
    if (!out)
        throw std::runtime_error("incomplete scene write");
}
void writeDojoScene(const Mesh& mesh, const std::string& path, Vec3 position, bool replace) {
    writeDojoAssembly({ScenePart{mesh, position, 0, true, {}}}, path, replace);
}
} // namespace forge
