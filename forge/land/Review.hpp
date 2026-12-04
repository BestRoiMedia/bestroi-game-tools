#pragma once
#include "Land.hpp"
#include <array>
#include <optional>
#include <string_view>
namespace forge::land {
namespace detail {
class Surface;
}
struct Projection {
    double u{}, v{}, depth{};
};
struct SurfaceHit {
    std::string feature;
    Vec3 world;
    uint32_t material;
};
struct Mark {
    std::string label;
    double u{}, v{};
    std::optional<Projection> projected;
};
Vec3 anchorWorld(const detail::Surface&, const std::string& feature, const std::string& anchor);
Vec3 anchorWorld(const Recipe&, const std::string& feature, const std::string& anchor);
std::optional<Projection> project(const Camera&, Vec3, double aspect);
Vec3 cameraRay(const Camera&, double aspect, double u, double v);
std::optional<SurfaceHit> pickSurface(const Scene&, const Camera&, double aspect, double u,
                                      double v, std::string_view onlyFeature = {});
std::array<int, 2> imageSize(const std::filesystem::path&);
void reviewImages(const std::filesystem::path& reference, const std::filesystem::path& matched,
                  const std::vector<Mark>& marks, const std::filesystem::path& directory);
} // namespace forge::land
