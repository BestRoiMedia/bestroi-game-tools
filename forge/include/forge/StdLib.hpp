#pragma once
#include "Core.hpp"
#include <array>
#include <map>
#include <set>
#include <string>
#include <vector>
namespace forge {
struct MaterialSpec {
    std::string name;
    double densityKgM3{600.0};
    double friction{0.55};
    double restitution{0.20};
    float roughness{0.70f};
    float metallic{0.0f};
    std::array<float, 3> albedo{0.47f, 0.49f, 0.52f};
    double acousticAbsorption{0.15};
    std::string surfaceCategory{"generic"};
    std::string solidFoley{"impact_generic_solid"};
    std::string hollowFoley{"impact_generic_hollow"};
    std::string footstepTag{"footstep_generic"};
};

struct StyleSpec {
    std::string name;
    std::set<std::string> palette;
    double bevelMinM{0.0005};
    double bevelMaxM{0.025};
    double texelDensityPxPerM{512.0};
    std::map<std::string, size_t> roleTriangleBudgets;
};

bool lookupStdConstant(const std::string& qualified, double& outValue, std::string& outDimension);
bool lookupStdProfile(const std::string& qualified, std::vector<std::vector<double>>& outProfile);
MaterialSpec lookupMaterial(const std::string& materialName);
StyleSpec loadStyleSpec(const std::string& nameOrPath, const std::string& baseDir = "");
bool isDerivedWeatheringMaterial(const std::string& materialName);
} // namespace forge
