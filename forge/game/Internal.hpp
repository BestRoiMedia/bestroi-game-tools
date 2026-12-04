#pragma once

#include "forge/game/Game.hpp"

namespace forge::game::detail {
bool isName(const std::string& text);
bool isKey(const std::string& text);
bool isFinger(const std::string& text);
bool isAssetPath(const std::string& text);
std::string readFile(const std::filesystem::path& path);
void validate(const Program& program);
}
