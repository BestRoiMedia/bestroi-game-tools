#pragma once
#include "Core.hpp"
#include <array>
#include <cstdint>
#include <string>
#include <vector>
namespace forge {
struct UVMetrics {
    uint32_t atlasWidth{};
    uint32_t atlasHeight{};
    uint32_t chartCount{};
    uint32_t paddingPixels{};
    double uvCoverageRatio{};
    double overlapRatio{};
    double maxStretch{};
    double achievedTexelDensityPxPerM{};
    size_t nanTangents{};
    bool valid{};
};

struct UnwrappedMesh {
    std::vector<Vec3> positions;
    std::vector<Vec3> normals;
    std::vector<std::array<float, 2>> uvs;
    std::vector<std::array<float, 4>> tangents;
    std::vector<uint32_t> triangles;
    std::vector<std::string> faceMaterials;
    UVMetrics metrics;
};

UnwrappedMesh unwrapMeshUV(const Mesh& input, uint32_t resolution = 1024,
                           uint32_t paddingPixels = 6);
} // namespace forge
