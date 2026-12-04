#include "forge/DojoAdapter.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
using namespace forge;
namespace fs = std::filesystem;
static void check(bool ok, const char* message) {
    if (!ok)
        throw std::runtime_error(message);
}
int main() {
    auto dir = fs::temp_directory_path() /
               ("forge-dojo-codec-" +
                std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    fs::create_directories(dir);
    auto mesh = box({.2, 2, .2});
    writeDojoScene(mesh, (dir / "old.scene").string());
    {
        std::ifstream f(dir / "old.scene", std::ios::binary);
        char m[8];
        f.read(m, 8);
        check(std::memcmp(m, "DOJOSC02", 8) == 0, "default legacy scene format changed");
    }
    ScenePart stem{mesh, {2, 0, 3}, 6, true, {}};
    stem.color = {.1, .2, .04};
    stem.strength = 18;
    ScenePart leaves{box({1, .2, 1}), {2, 2, 3}, 7, false, {}};
    leaves.flags = 1;
    leaves.parent = 0;
    writeDojoAssembly({stem, leaves}, (dir / "new.scene").string());
    std::ifstream f(dir / "new.scene", std::ios::binary);
    auto read = [&](auto& v) { f.read(reinterpret_cast<char*>(&v), sizeof(v)); };
    char magic[8];
    f.read(magic, 8);
    check(!std::memcmp(magic, "DOJOSC03", 8), "extended scene marker missing");
    uint32_t count;
    read(count);
    check(count == 2, "part count incorrect");
    for (int i = 0; i < 2; i++) {
        float data[19];
        f.read(reinterpret_cast<char*>(data), sizeof(data));
        check(std::abs(data[6] - (i == 0 ? .1f : .22f)) < 1e-6, "per-part color lost");
        check(data[9] == (i == 0 ? 18.f : 80.f), "damage strength lost");
        uint32_t material, root, supports, flags, vertices;
        int32_t parent;
        read(material);
        read(root);
        read(supports);
        for (uint32_t n = 0; n < supports; n++) {
            int id;
            read(id);
        }
        read(flags);
        read(parent);
        read(vertices);
        check(flags == (i == 0 ? 0u : 1u) && parent == (i == 0 ? -1 : 0),
              "attachment metadata lost");
        check(material == uint32_t(i == 0 ? 6 : 7), "new material ID lost");
        for (uint32_t n = 0; n < vertices; n++) {
            float v[12];
            f.read(reinterpret_cast<char*>(v), sizeof(v));
            for (float x : v)
                check(std::isfinite(x), "invalid vertex or smooth normal");
        }
        check(bool(f), "scene record truncated");
    }
    bool rejected = false;
    leaves.parent = 2;
    try {
        writeDojoAssembly({stem, leaves}, (dir / "bad.scene").string());
    } catch (...) {
        rejected = true;
    }
    check(rejected && !fs::exists(dir / "bad.scene"), "invalid parent was serialized");
    leaves.parent = 0;
    stem.parent = 1;
    rejected = false;
    try {
        writeDojoAssembly({stem, leaves}, (dir / "cycle.scene").string());
    } catch (...) {
        rejected = true;
    }
    check(rejected, "attachment cycle accepted");
    ScenePart cloth{mesh, {}, 11, true, {}};
    writeDojoAssembly({cloth}, (dir / "cloth.scene").string());
    std::ifstream clothFile(dir / "cloth.scene", std::ios::binary);
    char clothMagic[8];
    clothFile.read(clothMagic, 8);
    check(!std::memcmp(clothMagic, "DOJOSC03", 8),
          "cloth material did not select extended scene format");
    cloth.material = 12;
    rejected = false;
    try {
        writeDojoAssembly({cloth}, (dir / "invalid-material.scene").string());
    } catch (...) {
        rejected = true;
    }
    check(rejected, "unsupported material accepted");
    for (const auto& region : {std::string("weathered_edge"), std::string("crevice_dirt")}) {
        writeDojoScene(painted(mesh, region), (dir / (region + ".scene")).string());
        std::ifstream wear(dir / (region + ".scene"), std::ios::binary);
        wear.seekg(116);
        float red = 0;
        wear.read(reinterpret_cast<char*>(&red), sizeof(red));
        check(bool(wear) && (region == "weathered_edge" ? red > .22f : red < .22f),
              "weathering material region lost during export");
    }
    ScenePart footing{box({1, 1, 1}), {}, 5, true, {}};
    writeDojoAssembly({footing}, (dir / "footing.scene").string());
    std::ifstream footingFile(dir / "footing.scene", std::ios::binary);
    footingFile.seekg(104);
    float vv[12];
    footingFile.read(reinterpret_cast<char*>(vv), sizeof(vv));
    check(bool(footingFile) &&
              std::max({std::abs(vv[6]), std::abs(vv[7]), std::abs(vv[8])}) > .999f,
          "stone crease normals rounded a square footing");
    fs::remove_all(dir);
    std::cout << "PASS: legacy compatibility, extended colors/strength/materials/attachments, "
                 "finite normals, invalid graph rejection\n";
}
