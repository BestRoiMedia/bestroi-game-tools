#pragma once
#include "Land.hpp"
#include <array>

namespace forge::land {
inline constexpr int tilePixels = 256;
struct SwatchImage {
    uint32_t material{};
    std::string id;
    double scale{}, aspect{};
    std::array<float, 3> mean{}; // sRGB channel average of the processed texture, [0,1]
    std::vector<uint8_t> rgba;
};
std::vector<SwatchImage> loadSwatches(const Recipe&);
std::vector<uint8_t> swatchPng(const SwatchImage&);
void exportSwatches(const Recipe&, const std::filesystem::path&);
} // namespace forge::land
