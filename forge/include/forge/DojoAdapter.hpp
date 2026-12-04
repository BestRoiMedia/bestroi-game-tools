#pragma once
#include "Core.hpp"
namespace forge {
struct ScenePart {
    Mesh mesh;
    Vec3 position;
    uint32_t material{};
    bool root{true};
    std::vector<int32_t> supports;
    Vec3 color{.22, .105, .045};
    double strength{80};
    uint32_t flags{}; // bits: 0 decorative/no collider, 1 require every listed support
    int32_t parent{-1};
};
void writeDojoAssembly(const std::vector<ScenePart>& parts, const std::string& path,
                       bool replace = false);
void writeDojoScene(const Mesh& mesh, const std::string& path, Vec3 position = {0, 1.9, 0},
                    bool replace = false);
} // namespace forge
