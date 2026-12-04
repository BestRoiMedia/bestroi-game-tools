#pragma once

#include <vector>

struct cgltf_data;
struct cgltf_node;
struct cgltf_skin;

namespace forge::detail {
using SceneNodes = std::vector<const cgltf_node*>;
SceneNodes activeSceneNodes(const cgltf_data& data);
const cgltf_skin& primarySceneSkin(const SceneNodes& nodes);
} // namespace forge::detail
