# Optional native adapter to the already-built Forge 0.7 reference-analysis library.
set(FORGE07_BUILD "${CMAKE_CURRENT_SOURCE_DIR}/../build" CACHE PATH "Existing Forge 0.7 build")
if(EXISTS "${FORGE07_BUILD}/libforge_recipe.a")
 add_executable(forge_reference_audit ReferenceAudit.mm)
 target_include_directories(forge_reference_audit PRIVATE ../include "${FORGE07_BUILD}/_deps/json-src/include")
 target_compile_options(forge_reference_audit PRIVATE -fobjc-arc)
 target_link_libraries(forge_reference_audit PRIVATE "${FORGE07_BUILD}/libforge_recipe.a" "${FORGE07_BUILD}/libforge_physics.a" "${FORGE07_BUILD}/libforge_core.a" "${FORGE07_BUILD}/_deps/manifold-build/src/libmanifold.a" "${FORGE07_BUILD}/_deps/clipper2-build/libClipper2.a" "${FORGE07_BUILD}/_deps/jolt-build/libJolt.a" "${FORGE07_BUILD}/_deps/meshoptimizer-build/libmeshoptimizer.a" "${FORGE07_BUILD}/libxatlas_lib.a" "-framework CoreFoundation" "-framework CoreGraphics" "-framework ImageIO")
endif()
