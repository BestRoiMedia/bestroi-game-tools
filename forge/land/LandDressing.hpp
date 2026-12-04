#pragma once
#include "LandMesh.hpp"

namespace forge::land::detail {
void roadDeposits(Scene&, const Surface&, const Route&, const std::vector<PathNode>& path,
                  uint32_t seed);
void rockFoot(Scene&, const Surface&, Point, double height, uint32_t seed);
} // namespace forge::land::detail
