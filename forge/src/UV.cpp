#include "forge/UV.hpp"
#include <algorithm>
#include <cmath>
#include <map>
#include <memory>
#include <stdexcept>
#include <xatlas.h>

namespace forge {
namespace {
static Vec3 sub3(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
static Vec3 cross3(Vec3 a, Vec3 b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
static double dot3(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static Vec3 normalizeSafe(Vec3 v, Vec3 fallback = {0, 1, 0}) {
    double l = std::sqrt(dot3(v, v));
    if (!std::isfinite(l) || l < 1e-12) {
        return fallback;
    }
    return {v.x / l, v.y / l, v.z / l};
}
} // namespace

UnwrappedMesh unwrapMeshUV(const Mesh& input, uint32_t resolution, uint32_t paddingPixels) {
    if (input.positions.empty() || input.triangles.empty() || input.triangles.size() % 3) {
        throw std::invalid_argument("cannot UV-unwrap empty or invalid mesh");
    }
    if (resolution < 64 || resolution > 8192 || paddingPixels > 64) {
        throw std::invalid_argument("UV unwrap resolution must be 64-8192 with padding <= 64");
    }

    size_t numFaces = input.triangles.size() / 3;
    // Expand per-corner vertices with crease-aware normals (sharp > 55 deg split cleanly)
    std::vector<float> expandedPos;
    std::vector<float> expandedNorm;
    std::vector<uint32_t> expandedIdx(input.triangles.size());
    expandedPos.reserve(input.triangles.size() * 3);
    expandedNorm.reserve(input.triangles.size() * 3);

    std::vector<Vec3> faceNormals(numFaces);
    double surfaceAreaM2 = 0.0;
    for (size_t f = 0; f < numFaces; f++) {
        Vec3 a = input.positions[input.triangles[f * 3]];
        Vec3 b = input.positions[input.triangles[f * 3 + 1]];
        Vec3 c = input.positions[input.triangles[f * 3 + 2]];
        Vec3 cr = cross3(sub3(b, a), sub3(c, a));
        double len = std::sqrt(dot3(cr, cr));
        surfaceAreaM2 += 0.5 * len;
        faceNormals[f] = len > 1e-12 ? Vec3{cr.x / len, cr.y / len, cr.z / len} : Vec3{0, 1, 0};
    }

    // Smooth normals within ~55 deg cos threshold (cos 55 = 0.5735) per original vertex + material
    std::vector<std::vector<size_t>> vertIncidentFaces(input.positions.size());
    for (size_t f = 0; f < numFaces; f++) {
        for (int k = 0; k < 3; k++) {
            vertIncidentFaces[input.triangles[f * 3 + k]].push_back(f);
        }
    }

    std::map<std::string, uint32_t> materialIds;
    std::vector<uint32_t> faceMatIds(numFaces, 0);
    for (size_t f = 0; f < numFaces; f++) {
        std::string mat = f < input.faceMaterials.size() ? input.faceMaterials[f] : "unassigned";
        auto [it, _] = materialIds.emplace(mat, uint32_t(materialIds.size()));
        faceMatIds[f] = it->second;

        for (int k = 0; k < 3; k++) {
            uint32_t origV = input.triangles[f * 3 + k];
            Vec3 p = input.positions[origV];
            Vec3 smoothN = faceNormals[f];
            for (size_t otherF : vertIncidentFaces[origV]) {
                if (otherF == f) {
                    continue;
                }
                std::string otherMat = otherF < input.faceMaterials.size()
                                           ? input.faceMaterials[otherF]
                                           : "unassigned";
                if (otherMat == mat && dot3(faceNormals[f], faceNormals[otherF]) > 0.5735) {
                    smoothN = {smoothN.x + faceNormals[otherF].x, smoothN.y + faceNormals[otherF].y,
                               smoothN.z + faceNormals[otherF].z};
                }
            }
            smoothN = normalizeSafe(smoothN, faceNormals[f]);
            uint32_t newIdx = uint32_t(expandedPos.size() / 3);
            expandedPos.insert(expandedPos.end(), {float(p.x), float(p.y), float(p.z)});
            expandedNorm.insert(expandedNorm.end(),
                                {float(smoothN.x), float(smoothN.y), float(smoothN.z)});
            expandedIdx[f * 3 + k] = newIdx;
        }
    }

    std::unique_ptr<xatlas::Atlas, decltype(&xatlas::Destroy)> atlas(xatlas::Create(),
                                                                     xatlas::Destroy);
    xatlas::MeshDecl decl;
    decl.vertexCount = uint32_t(expandedPos.size() / 3);
    decl.vertexPositionData = expandedPos.data();
    decl.vertexPositionStride = sizeof(float) * 3;
    decl.vertexNormalData = expandedNorm.data();
    decl.vertexNormalStride = sizeof(float) * 3;
    decl.indexCount = uint32_t(expandedIdx.size());
    decl.indexData = expandedIdx.data();
    decl.indexFormat = xatlas::IndexFormat::UInt32;
    decl.faceMaterialData = faceMatIds.data();
    decl.faceCount = uint32_t(numFaces);

    auto err = xatlas::AddMesh(atlas.get(), decl, 1);
    if (err != xatlas::AddMeshError::Success) {
        throw std::runtime_error("xatlas AddMesh failed");
    }

    xatlas::ChartOptions chartOpts;
    chartOpts.fixWinding = true;
    chartOpts.normalSeamWeight = 8.0f;
    chartOpts.straightnessWeight = 6.0f;

    xatlas::PackOptions packOpts;
    packOpts.resolution = resolution;
    packOpts.padding = paddingPixels;
    packOpts.bilinear = true;
    packOpts.blockAlign = true;
    packOpts.rotateChartsToAxis = true;
    packOpts.rotateCharts = false;
    packOpts.createImage = true;

    xatlas::Generate(atlas.get(), chartOpts, packOpts);
    if (atlas->meshCount == 0) {
        throw std::runtime_error("xatlas Generate produced no output mesh");
    }

    const xatlas::Mesh& outM = atlas->meshes[0];
    uint32_t atlasW = std::max<uint32_t>(1, atlas->width);
    uint32_t atlasH = std::max<uint32_t>(1, atlas->height);

    UnwrappedMesh result;
    result.positions.resize(outM.vertexCount);
    result.normals.resize(outM.vertexCount);
    result.uvs.resize(outM.vertexCount);
    result.tangents.resize(outM.vertexCount, {1.0f, 0.0f, 0.0f, 1.0f});
    result.triangles.assign(outM.indexArray, outM.indexArray + outM.indexCount);

    for (uint32_t v = 0; v < outM.vertexCount; v++) {
        const auto& xv = outM.vertexArray[v];
        uint32_t src = xv.xref;
        result.positions[v] = {expandedPos[src * 3], expandedPos[src * 3 + 1],
                               expandedPos[src * 3 + 2]};
        result.normals[v] = {expandedNorm[src * 3], expandedNorm[src * 3 + 1],
                             expandedNorm[src * 3 + 2]};
        float u = std::clamp(xv.uv[0] / float(atlasW), 0.0f, 1.0f);
        float vt = std::clamp(xv.uv[1] / float(atlasH), 0.0f, 1.0f);
        result.uvs[v] = {u, vt};
    }

    size_t outFaces = result.triangles.size() / 3;
    result.faceMaterials.resize(outFaces);
    for (size_t f = 0; f < outFaces; f++) {
        result.faceMaterials[f] =
            f < input.faceMaterials.size() ? input.faceMaterials[f] : "unassigned";
    }

    // Lengyel / MikkTSpace-compatible orthogonal tangent + bitangent handedness computation
    std::vector<Vec3> tan1(outM.vertexCount, {0, 0, 0});
    std::vector<Vec3> tan2(outM.vertexCount, {0, 0, 0});
    double totalUvArea = 0.0;
    double maxStretch = 1.0;

    for (size_t f = 0; f < outFaces; f++) {
        uint32_t i0 = result.triangles[f * 3];
        uint32_t i1 = result.triangles[f * 3 + 1];
        uint32_t i2 = result.triangles[f * 3 + 2];
        Vec3 p0 = result.positions[i0], p1 = result.positions[i1], p2 = result.positions[i2];
        auto uv0 = result.uvs[i0], uv1 = result.uvs[i1], uv2 = result.uvs[i2];

        double dx1 = p1.x - p0.x, dy1 = p1.y - p0.y, dz1 = p1.z - p0.z;
        double dx2 = p2.x - p0.x, dy2 = p2.y - p0.y, dz2 = p2.z - p0.z;
        double du1 = double(uv1[0] - uv0[0]), dv1 = double(uv1[1] - uv0[1]);
        double du2 = double(uv2[0] - uv0[0]), dv2 = double(uv2[1] - uv0[1]);

        double det = du1 * dv2 - du2 * dv1;
        double uvTriArea = 0.5 * std::abs(det);
        totalUvArea += uvTriArea;

        Vec3 cr = cross3(sub3(p1, p0), sub3(p2, p0));
        double area3D = 0.5 * std::sqrt(dot3(cr, cr));
        if (uvTriArea > 1e-10 && area3D > 1e-10 && surfaceAreaM2 > 1e-10) {
            double norm3D = area3D / surfaceAreaM2;
            double ratio =
                std::max(norm3D / std::max(1e-8, uvTriArea), uvTriArea / std::max(1e-8, norm3D));
            maxStretch = std::max(maxStretch, std::sqrt(ratio));
        }

        if (std::abs(det) > 1e-12) {
            double r = 1.0 / det;
            Vec3 sdir{(dv2 * dx1 - dv1 * dx2) * r, (dv2 * dy1 - dv1 * dy2) * r,
                      (dv2 * dz1 - dv1 * dz2) * r};
            Vec3 tdir{(du1 * dx2 - du2 * dx1) * r, (du1 * dy2 - du2 * dy1) * r,
                      (du1 * dz2 - du2 * dz1) * r};
            for (uint32_t idx : {i0, i1, i2}) {
                tan1[idx] = {tan1[idx].x + sdir.x, tan1[idx].y + sdir.y, tan1[idx].z + sdir.z};
                tan2[idx] = {tan2[idx].x + tdir.x, tan2[idx].y + tdir.y, tan2[idx].z + tdir.z};
            }
        }
    }

    size_t nanTangents = 0;
    for (uint32_t v = 0; v < outM.vertexCount; v++) {
        Vec3 n = normalizeSafe(result.normals[v], {0, 1, 0});
        Vec3 t = tan1[v];
        // Gram-Schmidt orthogonalize T against N
        double ndott = dot3(n, t);
        Vec3 ortho{t.x - n.x * ndott, t.y - n.y * ndott, t.z - n.z * ndott};
        double olen = std::sqrt(dot3(ortho, ortho));
        Vec3 fallback = std::abs(n.x) > 0.9 ? Vec3{0, 0, 1} : Vec3{1, 0, 0};
        if (!std::isfinite(olen) || olen < 1e-9) {
            double nf = dot3(n, fallback);
            ortho = normalizeSafe(
                {fallback.x - n.x * nf, fallback.y - n.y * nf, fallback.z - n.z * nf});
        } else {
            ortho = {ortho.x / olen, ortho.y / olen, ortho.z / olen};
        }
        float w = dot3(cross3(n, ortho), tan2[v]) < 0.0 ? -1.0f : 1.0f;
        if (!std::isfinite(ortho.x + ortho.y + ortho.z + w)) {
            nanTangents++;
            result.tangents[v] = {1.0f, 0.0f, 0.0f, 1.0f};
        } else {
            result.tangents[v] = {float(ortho.x), float(ortho.y), float(ortho.z), w};
        }
    }

    // Measure chart overlap on a 256x256 verification grid using centroid rasterization
    const int gridRes = 256;
    std::vector<int32_t> ownerGrid(size_t(gridRes * gridRes), -1);
    size_t occupiedCells = 0, overlapCells = 0;
    for (uint32_t cIdx = 0; cIdx < outM.chartCount; cIdx++) {
        const auto& chart = outM.chartArray[cIdx];
        for (uint32_t fi = 0; fi < chart.faceCount; fi++) {
            uint32_t f = chart.faceArray[fi];
            auto a = result.uvs[result.triangles[f * 3]];
            auto b = result.uvs[result.triangles[f * 3 + 1]];
            auto c = result.uvs[result.triangles[f * 3 + 2]];
            int minX =
                std::clamp(int(std::floor(std::min({a[0], b[0], c[0]}) * gridRes)), 0, gridRes - 1);
            int maxX =
                std::clamp(int(std::ceil(std::max({a[0], b[0], c[0]}) * gridRes)), 0, gridRes - 1);
            int minY =
                std::clamp(int(std::floor(std::min({a[1], b[1], c[1]}) * gridRes)), 0, gridRes - 1);
            int maxY =
                std::clamp(int(std::ceil(std::max({a[1], b[1], c[1]}) * gridRes)), 0, gridRes - 1);
            double denom = double((b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1]));
            if (std::abs(denom) < 1e-12) {
                continue;
            }
            for (int py = minY; py <= maxY; py++) {
                for (int px = minX; px <= maxX; px++) {
                    double u = (double(px) + 0.5) / double(gridRes);
                    double v = (double(py) + 0.5) / double(gridRes);
                    double w0 = ((b[1] - c[1]) * (u - c[0]) + (c[0] - b[0]) * (v - c[1])) / denom;
                    double w1 = ((c[1] - a[1]) * (u - c[0]) + (a[0] - c[0]) * (v - c[1])) / denom;
                    double w2 = 1.0 - w0 - w1;
                    if (w0 >= 1e-4 && w1 >= 1e-4 && w2 >= 1e-4) {
                        size_t cell = size_t(py * gridRes + px);
                        if (ownerGrid[cell] == -1) {
                            ownerGrid[cell] = int32_t(cIdx);
                            occupiedCells++;
                        } else if (ownerGrid[cell] != int32_t(cIdx)) {
                            overlapCells++;
                        }
                    }
                }
            }
        }
    }

    UVMetrics m;
    m.atlasWidth = atlasW;
    m.atlasHeight = atlasH;
    m.chartCount = outM.chartCount;
    m.paddingPixels = paddingPixels;
    m.uvCoverageRatio = std::clamp(totalUvArea, 0.0, 1.0);
    m.overlapRatio = occupiedCells > 0 ? double(overlapCells) / double(occupiedCells) : 0.0;
    m.maxStretch = maxStretch;
    m.achievedTexelDensityPxPerM =
        surfaceAreaM2 > 1e-9
            ? std::sqrt((totalUvArea * double(atlasW) * double(atlasH)) / surfaceAreaM2)
            : 0.0;
    m.nanTangents = nanTangents;
    m.valid = (m.overlapRatio <= 1e-4 && m.nanTangents == 0 && m.uvCoverageRatio > 1e-5);
    result.metrics = m;
    return result;
}
} // namespace forge
