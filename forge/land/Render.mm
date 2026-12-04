#include "LandMesh.hpp"
#include "LandShader.hpp"
#include "Swatches.hpp"
#include "forge/Video.hpp"
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <Metal/Metal.h>
#import <MetalKit/MetalKit.h>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <numbers>
#import <simd/simd.h>
#include <stdexcept>

namespace forge::land {
namespace {
using F3 = simd_float3;
using F4 = simd_float4;
using M4 = simd_float4x4;
struct Uniforms {
    M4 viewProj, lightProj;
    F4 eye, right, up, forward, sun, gains;
    std::array<M4, 3> skyProj;
    F4 wind;
};
static_assert(sizeof(Vertex) == 40);

F3 vector(Vec3 v) { return F3{float(v.x), float(v.y), float(v.z)}; }
F4 withW(F3 v, float w) { return F4{v.x, v.y, v.z, w}; }

// Rows are camera right, up and forward. Metal depth grows from 0 to 1.
M4 fromRows(F4 a, F4 b, F4 c, F4 d) { return simd_transpose(M4{{a, b, c, d}}); }

M4 lightCamera(const Scene& scene, F3 sun) {
    const F3 forward = -sun;
    const F3 right =
        simd_normalize(simd_cross(std::abs(forward.y) > .99f ? F3{0, 0, 1} : F3{0, 1, 0}, forward));
    const F3 up = simd_cross(forward, right);
    F3 lo{INFINITY, INFINITY, INFINITY}, hi{-INFINITY, -INFINITY, -INFINITY};
    for (const auto& vertex : scene.vertices) {
        F3 v{vertex.x, vertex.y, vertex.z};
        F3 p{simd_dot(v, right), simd_dot(v, up), simd_dot(v, forward)};
        lo = simd_min(lo, p);
        hi = simd_max(hi, p);
    }
    const F3 span = hi - lo + F3{2, 2, 12};
    const F3 mid = (hi + lo) * .5f;
    return fromRows(withW(right * 2 / span.x, -2 * mid.x / span.x),
                    withW(up * 2 / span.y, -2 * mid.y / span.y),
                    withW(forward / span.z, .5f - mid.z / span.z), F4{0, 0, 0, 1});
}

Uniforms cameraUniforms(const Camera& camera, int width, int height, M4 light, F3 sun, float far) {
    const F3 eye = vector(camera.eye), direction = vector(camera.target) - eye;
    if (simd_length(direction) < 1e-5f)
        throw std::runtime_error("Eye and target coincide");
    const F3 forward = simd_normalize(direction), side = simd_cross(F3{0, 1, 0}, forward);
    if (simd_length(side) < 1e-5f)
        throw std::runtime_error("Camera is parallel to world up");
    const F3 right = simd_normalize(side), up = simd_cross(forward, right);
    const float ty = std::tan(float(camera.fov * std::numbers::pi / 360.0));
    const float tx = ty * static_cast<float>(width) / height, near = .035f, zs = far / (far - near);
    auto row = [&](F3 axis) { return withW(axis, -simd_dot(axis, eye)); };
    const F4 depth = row(forward) * zs - F4{0, 0, 0, near * zs};
    return {fromRows(row(right) / tx, row(up) / ty, depth, row(forward)),
            light,
            withW(eye, 1),
            withW(right, tx),
            withW(up, ty),
            withW(forward, 0),
            withW(sun, 0)};
}

std::string message(NSError* error) {
    return error ? std::string(error.localizedDescription.UTF8String) : "unknown Apple API error";
}
void finish(id<MTLCommandBuffer> cmd) {
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status != MTLCommandBufferStatusCompleted)
        throw std::runtime_error("Metal landscape render failed: " + message(cmd.error));
}
id<MTLRenderPipelineState> pipeline(id<MTLDevice> dev, id<MTLLibrary> lib, NSString* vs,
                                    NSString* fs, NSUInteger samples) {
    MTLRenderPipelineDescriptor* p = [MTLRenderPipelineDescriptor new];
    p.vertexFunction = [lib newFunctionWithName:vs];
    p.rasterSampleCount = samples;
    p.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    if (fs) {
        p.fragmentFunction = [lib newFunctionWithName:fs];
        p.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    }
    NSError* error = nil;
    auto state = [dev newRenderPipelineStateWithDescriptor:p error:&error];
    if (!state)
        throw std::runtime_error("Metal pipeline failed: " + message(error));
    return state;
}
id<MTLTexture> texture(id<MTLDevice> dev, MTLPixelFormat format, int width, int height,
                       NSUInteger samples, MTLTextureUsage usage, MTLStorageMode storage) {
    auto d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                width:width
                                                               height:height
                                                            mipmapped:NO];
    if (samples > 1) {
        d.textureType = MTLTextureType2DMultisample;
        d.sampleCount = samples;
    }
    d.storageMode = storage;
    d.usage = usage;
    id<MTLTexture> ret = [dev newTextureWithDescriptor:d];
    if (!ret)
        throw std::runtime_error("Unable to allocate Metal landscape frame");
    return ret;
}
struct LandscapeRenderer {
    int w, h;
    float far;
    F3 sun;
    F4 gains;
    M4 light;
    std::array<M4, 3> skyLight;
    id<MTLDevice> device;
    id<MTLCommandQueue> queue;
    id<MTLBuffer> vertexBuffer, indexBuffer;
    NSUInteger indices, samples;
    id<MTLTexture> shadow, shadowWithOverlay, skyVisibility, color, antialias, depth, swatchMap, albedo;
    id<MTLBuffer> overlayVertices, overlayIndices, overlayUVs;
    NSUInteger overlayCount{};
    F4 wind{};
    id<MTLBuffer> grassHeights;
    id<MTLRenderPipelineState> windSolids, windShadow;
    std::array<F4, 16> swatchInfo{};
    id<MTLRenderPipelineState> solids, overlays, sky, shadowPipeline;
    id<MTLDepthStencilState> depthWrite, depthOff;
    std::vector<std::uint8_t> pixels;

    LandscapeRenderer(const Recipe& recipe, const Scene& scene, int width, int height,
                      const std::filesystem::path& albedoPath = {})
        : w(width), h(height),
          far(float(256 + 4 * std::hypot(recipe.terrain.width, recipe.terrain.depth))),
          indices(scene.indices.size()) {
        if (w < 2 || h < 2 || w > 8192 || h > 8192 || scene.vertices.empty() || indices == 0 ||
            indices % 3)
            throw std::runtime_error("Invalid landscape frame dimensions or empty scene");
        pixels.resize(size_t(w) * size_t(h) * 4);
        device = MTLCreateSystemDefaultDevice();
        if (!device)
            throw std::runtime_error("Landscape rendering requires Metal");
        queue = [device newCommandQueue];
        if (!queue)
            throw std::runtime_error("Unable to create Metal command queue");
        NSError* error = nil;
        auto lib = [device newLibraryWithSource:[NSString stringWithUTF8String:landShader]
                                        options:nil
                                          error:&error];
        if (!lib)
            throw std::runtime_error("Metal landscape shader failed: " + message(error));
        vertexBuffer = [device newBufferWithBytes:scene.vertices.data()
                                           length:scene.vertices.size() * sizeof(Vertex)
                                          options:MTLResourceStorageModeShared];
        indexBuffer = [device newBufferWithBytes:scene.indices.data()
                                          length:indices * sizeof(uint32_t)
                                         options:MTLResourceStorageModeShared];
        if (!vertexBuffer || !indexBuffer)
            throw std::runtime_error("Landscape exceeds device buffer capacity");

        if (!std::isfinite(recipe.wind.strength) || recipe.wind.strength < 0 ||
            recipe.wind.strength > 1)
            throw std::invalid_argument("wind strength must be between zero and one");
        if (recipe.wind.strength > 0 && !scene.grassRoots.empty()) {
            const auto length = std::hypot(recipe.wind.direction.x, recipe.wind.direction.z);
            if (!(length > 0) || !std::isfinite(length))
                throw std::invalid_argument("invalid horizontal wind direction");
            wind = {float(recipe.wind.direction.x / length), float(recipe.wind.direction.z / length),
                    float(recipe.wind.strength), 0};
            grassHeights = [device newBufferWithLength:scene.vertices.size() * sizeof(float)
                                               options:MTLResourceStorageModeShared];
            if (!grassHeights)
                throw std::runtime_error("Unable to allocate grass wind heights");
            auto* heights = static_cast<float*>(grassHeights.contents);
            std::fill_n(heights, scene.vertices.size(), 0.f);
            for (const auto& root : scene.grassRoots) {
                if (root.end > scene.vertices.size() || root.first > root.end)
                    throw std::invalid_argument("grass root range outside landscape mesh");
                for (size_t i = root.first; i < root.end; ++i) {
                    const auto& vertex = scene.vertices[i];
                    if (vertex.material == Grass)
                        heights[i] = std::max(0.f, vertex.y - root.y);
                }
            }
        }

        sun = simd_normalize(vector(recipe.daylight.direction));
        gains = F4{float(recipe.daylight.sunlight), float(recipe.daylight.skyFill),
                   float(recipe.daylight.bounce), 0};
        light = lightCamera(scene, sun);
        // Three widely separated sky directions distinguish exposed ridges from
        // canopy shade and deep recesses. The atlas stays fixed during a walk.
        const F3 skyDirections[] = {{-.64f, .72f, -.27f}, {.67f, .71f, -.23f}, {.02f, .82f, .57f}};
        for (size_t i = 0; i < skyLight.size(); ++i)
            skyLight[i] = lightCamera(scene, simd_normalize(skyDirections[i]));
        samples = [device supportsTextureSampleCount:4] ? 4 : 1;
        auto state = [MTLDepthStencilDescriptor new];
        state.depthCompareFunction = MTLCompareFunctionLess;
        state.depthWriteEnabled = YES;
        depthWrite = [device newDepthStencilStateWithDescriptor:state];
        state.depthCompareFunction = MTLCompareFunctionAlways;
        state.depthWriteEnabled = NO;
        depthOff = [device newDepthStencilStateWithDescriptor:state];
        shadowPipeline = pipeline(device, lib, @"shadowVertex", nil, 1);
        solids = pipeline(device, lib, @"surfaceVertex", @"surfaceFragment", samples);
        if (grassHeights) {
            windShadow = pipeline(device, lib, @"windShadowVertex", nil, 1);
            windSolids = pipeline(device, lib, @"windSurfaceVertex", @"surfaceFragment", samples);
        }
        overlays = pipeline(device, lib, @"overlayVertex", @"surfaceFragment", samples);
        sky = pipeline(device, lib, @"skyVertex", @"skyFragment", samples);
        shadow = texture(device, MTLPixelFormatDepth32Float, 4096, 4096, 1,
                         MTLTextureUsage(MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead),
                         MTLStorageModePrivate);
        auto skyMap =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatDepth32Float
                                                               width:1536
                                                              height:1536
                                                           mipmapped:NO];
        skyMap.textureType = MTLTextureType2DArray;
        skyMap.arrayLength = skyLight.size();
        skyMap.storageMode = MTLStorageModePrivate;
        skyMap.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
        skyVisibility = [device newTextureWithDescriptor:skyMap];
        if (!skyVisibility)
            throw std::runtime_error("Unable to allocate sky visibility atlas");
        color = texture(device, MTLPixelFormatBGRA8Unorm, w, h, 1, MTLTextureUsageRenderTarget,
                        MTLStorageModeShared);
        if (samples > 1)
            antialias = texture(device, MTLPixelFormatBGRA8Unorm, w, h, samples,
                                MTLTextureUsageRenderTarget, MTLStorageModePrivate);
        depth = texture(device, MTLPixelFormatDepth32Float, w, h, samples,
                        MTLTextureUsageRenderTarget, MTLStorageModePrivate);
        initMaterials(recipe);
        if (!albedoPath.empty()) {
            MTKTextureLoader* loader = [[MTKTextureLoader alloc] initWithDevice:device];
            auto url = [NSURL fileURLWithFileSystemRepresentation:albedoPath.c_str()
                                                     isDirectory:NO relativeToURL:nil];
            albedo = [loader newTextureWithContentsOfURL:url options:@{
                MTKTextureLoaderOptionOrigin: MTKTextureLoaderOriginTopLeft,
                MTKTextureLoaderOptionSRGB: @YES,
                MTKTextureLoaderOptionGenerateMipmaps: @YES
            } error:&error];
            if (!albedo)
                throw std::runtime_error("Cannot load landscape overlay texture: " + message(error));
        } else {
            albedo = texture(device, MTLPixelFormatRGBA8Unorm, 1, 1, 1, MTLTextureUsageShaderRead,
                             MTLStorageModeShared);
            uint32_t white = 0xffffffff;
            [albedo replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0
                        withBytes:&white bytesPerRow:4];
        }
        drawShadow();
    }
    void initMaterials(const Recipe& recipe) {
        auto tiles = loadSwatches(recipe);
        const int side = tiles.empty() ? 1 : tilePixels;
        auto desc =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                               width:side
                                                              height:side
                                                           mipmapped:side > 1];
        desc.textureType = MTLTextureType2DArray;
        desc.arrayLength = swatchInfo.size();
        desc.storageMode = MTLStorageModeShared;
        desc.usage = MTLTextureUsageShaderRead;
        swatchMap = [device newTextureWithDescriptor:desc];
        if (!swatchMap)
            throw std::runtime_error("Could not allocate reference materials");
        for (const auto& tile : tiles) {
            if (tile.material >= swatchInfo.size())
                throw std::runtime_error("Unrecognized swatch material");
            float avg = .2126f * tile.mean[0] + .7152f * tile.mean[1] + .0722f * tile.mean[2];
            swatchInfo[tile.material] = {float(1. / tile.scale), float(tile.aspect / tile.scale),
                                         std::max(.04f, avg), 1};
            [swatchMap replaceRegion:MTLRegionMake2D(0, 0, side, side)
                         mipmapLevel:0
                               slice:tile.material
                           withBytes:tile.rgba.data()
                         bytesPerRow:side * 4
                       bytesPerImage:side * side * 4];
        }
        if (!tiles.empty()) {
            auto cmd = [queue commandBuffer];
            auto blit = [cmd blitCommandEncoder];
            [blit generateMipmapsForTexture:swatchMap];
            [blit endEncoding];
            finish(cmd);
        }
    }

    void upload(const Scene& mesh, std::span<const std::array<float, 2>> uvs) {
        overlayCount = mesh.indices.size();
        if (!overlayCount) return;
        if (overlayCount % 3 || mesh.vertices.empty() || uvs.size() > mesh.vertices.size() ||
            *std::max_element(mesh.indices.begin(), mesh.indices.end()) >= mesh.vertices.size())
            throw std::invalid_argument("Invalid landscape overlay geometry");
        for (size_t i = uvs.size(); i < mesh.vertices.size(); ++i)
            if (mesh.vertices[i].material == ActorAlbedo)
                throw std::invalid_argument("Landscape overlay texture is missing vertex UVs");
        auto buffer = [&](id<MTLBuffer> current, size_t bytes) {
            if (!current || current.length < bytes)
                current = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
            if (!current) throw std::runtime_error("Cannot allocate landscape overlay buffers");
            return current;
        };
        overlayVertices = buffer(overlayVertices, mesh.vertices.size() * sizeof(Vertex));
        overlayIndices = buffer(overlayIndices, mesh.indices.size() * sizeof(uint32_t));
        overlayUVs = buffer(overlayUVs, mesh.vertices.size() * sizeof(std::array<float, 2>));
        std::memcpy(overlayVertices.contents, mesh.vertices.data(), mesh.vertices.size() * sizeof(Vertex));
        std::memcpy(overlayIndices.contents, mesh.indices.data(), mesh.indices.size() * sizeof(uint32_t));
        if (!uvs.empty())
            std::memcpy(overlayUVs.contents, uvs.data(), uvs.size_bytes());
        std::memset(static_cast<uint8_t*>(overlayUVs.contents) + uvs.size_bytes(), 0,
                    (mesh.vertices.size() - uvs.size()) * sizeof(std::array<float, 2>));
        if (!shadowWithOverlay)
            shadowWithOverlay = texture(device, MTLPixelFormatDepth32Float, int(shadow.width),
                int(shadow.height), 1, MTLTextureUsage(MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead),
                MTLStorageModePrivate);
    }
    void triangles(id<MTLRenderCommandEncoder> enc, const Uniforms& u, bool overlay = false) {
        [enc setDepthStencilState:depthWrite];
        [enc setVertexBytes:&u length:sizeof(u) atIndex:1];
        [enc setVertexBuffer:overlay ? overlayVertices : vertexBuffer offset:0 atIndex:0];
        [enc drawIndexedPrimitives:MTLPrimitiveTypeTriangle
                        indexCount:overlay ? overlayCount : indices
                         indexType:MTLIndexTypeUInt32
                       indexBuffer:overlay ? overlayIndices : indexBuffer
                 indexBufferOffset:0];
    }
    void shadowPass(id<MTLCommandBuffer> cmd, id<MTLTexture> target, NSUInteger slice,
                    M4 projection, bool overlay = false, F4 frameWind = {}) {
        auto pass = [MTLRenderPassDescriptor renderPassDescriptor];
        pass.depthAttachment.texture = target;
        pass.depthAttachment.slice = slice;
        pass.depthAttachment.clearDepth = 1;
        pass.depthAttachment.loadAction = overlay ? MTLLoadActionLoad : MTLLoadActionClear;
        pass.depthAttachment.storeAction = MTLStoreActionStore;
        auto enc = [cmd renderCommandEncoderWithDescriptor:pass];
        if (frameWind.z > 0 && frameWind.w > 0) {
            [enc setRenderPipelineState:windShadow];
            [enc setVertexBuffer:grassHeights offset:0 atIndex:2];
        } else {
            [enc setRenderPipelineState:shadowPipeline];
        }
        [enc setDepthBias:.00010 slopeScale:.85 clamp:.0006];
        Uniforms u{};
        u.lightProj = projection;
        u.wind = frameWind;
        triangles(enc, u, overlay);
        [enc endEncoding];
    }
    void drawShadow() {
        auto cmd = [queue commandBuffer];
        shadowPass(cmd, shadow, 0, light);
        for (size_t i = 0; i < skyLight.size(); ++i)
            shadowPass(cmd, skyVisibility, i, skyLight[i]);
        finish(cmd);
    }
    void draw(const Camera& camera, double seconds = 0) {
        if (!std::isfinite(seconds) || !std::isfinite(float(seconds) * 8.f))
            throw std::invalid_argument("landscape time must be finite");
        auto u = cameraUniforms(camera, w, h, light, sun, far);
        u.gains = gains;
        u.skyProj = skyLight;
        u.wind = wind;
        u.wind.w = float(seconds);
        auto cmd = [queue commandBuffer];
        if (wind.z > 0)
            shadowPass(cmd, shadow, 0, light, false, u.wind);
        if (overlayCount) {
            auto copy = [cmd blitCommandEncoder];
            [copy copyFromTexture:shadow toTexture:shadowWithOverlay];
            [copy endEncoding];
            shadowPass(cmd, shadowWithOverlay, 0, light, true);
        }
        auto pass = [MTLRenderPassDescriptor renderPassDescriptor];
        auto c = pass.colorAttachments[0];
        c.texture = samples > 1 ? antialias : color;
        c.loadAction = MTLLoadActionDontCare;
        if (samples > 1) {
            c.resolveTexture = color;
            c.storeAction = MTLStoreActionMultisampleResolve;
        } else
            c.storeAction = MTLStoreActionStore;
        pass.depthAttachment.texture = depth;
        pass.depthAttachment.clearDepth = 1;
        pass.depthAttachment.loadAction = MTLLoadActionClear;
        pass.depthAttachment.storeAction = MTLStoreActionDontCare;
        auto enc = [cmd renderCommandEncoderWithDescriptor:pass];
        [enc setFragmentBytes:&u length:sizeof(u) atIndex:1];
        [enc setRenderPipelineState:sky];
        [enc setDepthStencilState:depthOff];
        [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        if (wind.z > 0 && seconds > 0) {
            [enc setRenderPipelineState:windSolids];
            [enc setVertexBuffer:grassHeights offset:0 atIndex:2];
        } else {
            [enc setRenderPipelineState:solids];
        }
        [enc setFragmentTexture:overlayCount ? shadowWithOverlay : shadow atIndex:0];
        [enc setFragmentTexture:swatchMap atIndex:1];
        [enc setFragmentTexture:skyVisibility atIndex:2];
        [enc setFragmentTexture:albedo atIndex:3];
        [enc setFragmentBytes:swatchInfo.data() length:sizeof(swatchInfo) atIndex:2];
        triangles(enc, u);
        if (overlayCount) {
            [enc setRenderPipelineState:overlays];
            [enc setVertexBuffer:overlayUVs offset:0 atIndex:2];
            triangles(enc, u, true);
        }
        [enc endEncoding];
        finish(cmd);
        [color getBytes:pixels.data()
            bytesPerRow:w * 4
             fromRegion:MTLRegionMake2D(0, 0, w, h)
            mipmapLevel:0];
    }
};

struct TemporaryOutput {
    std::filesystem::path path;
    explicit TemporaryOutput(const std::filesystem::path& destination) {
        if (!destination.parent_path().empty())
            std::filesystem::create_directories(destination.parent_path());
        path = destination.parent_path() /
               (destination.stem().string() + "." + NSUUID.UUID.UUIDString.UTF8String +
                destination.extension().string());
    }
    ~TemporaryOutput() {
        std::error_code ignored;
        std::filesystem::remove(path, ignored);
    }
    void publish(const std::filesystem::path& destination) {
        std::filesystem::rename(path, destination);
    }
};

void savePNG(const LandscapeRenderer& renderer, const std::filesystem::path& destination) {
    TemporaryOutput staged(destination);
    auto space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    auto ctx = CGBitmapContextCreate(const_cast<uint8_t*>(renderer.pixels.data()), renderer.w,
                                     renderer.h, 8, renderer.w * 4, space,
                                     CGBitmapInfo(kCGBitmapByteOrder32Little) |
                                         CGBitmapInfo(kCGImageAlphaPremultipliedFirst));
    CGColorSpaceRelease(space);
    if (!ctx)
        throw std::runtime_error("Cannot create landscape PNG context");
    auto image = CGBitmapContextCreateImage(ctx);
    CGContextRelease(ctx);
    NSURL* url = [NSURL fileURLWithFileSystemRepresentation:staged.path.c_str()
                                                isDirectory:NO
                                              relativeToURL:nil];
    auto out =
        CGImageDestinationCreateWithURL((__bridge CFURLRef)url, CFSTR("public.png"), 1, nullptr);
    if (!out || !image) {
        if (out)
            CFRelease(out);
        if (image)
            CGImageRelease(image);
        throw std::runtime_error("Cannot open landscape PNG destination");
    }
    CGImageDestinationAddImage(out, image, nullptr);
    const bool ok = CGImageDestinationFinalize(out);
    CFRelease(out);
    CGImageRelease(image);
    if (!ok)
        throw std::runtime_error("Cannot write landscape PNG");
    staged.publish(destination);
}
} // namespace

struct FrameRenderer::Impl : LandscapeRenderer {
    using LandscapeRenderer::LandscapeRenderer;
};

FrameRenderer::FrameRenderer(const Recipe& recipe, const Scene& scene, int width, int height,
                             const std::filesystem::path& albedo) {
    @autoreleasepool {
        impl = std::make_unique<Impl>(recipe, scene, width, height, albedo);
    }
}
FrameRenderer::~FrameRenderer() = default;
const std::vector<uint8_t>& FrameRenderer::draw(const Camera& camera, const Scene& overlay,
                                                std::span<const std::array<float, 2>> uvs) {
    return draw(camera, overlay, uvs, 0);
}
const std::vector<uint8_t>& FrameRenderer::draw(const Camera& camera, const Scene& overlay,
                                                std::span<const std::array<float, 2>> uvs,
                                                double seconds) {
    @autoreleasepool {
        impl->upload(overlay, uvs);
        impl->draw(camera, seconds);
        return impl->pixels;
    }
}

void renderStill(const Recipe& recipe, const Scene& scene, const Camera& camera,
                 const RenderOptions& options, const std::filesystem::path& destination) {
    @autoreleasepool {
        LandscapeRenderer renderer(recipe, scene, options.width, options.height);
        renderer.draw(camera, options.startSeconds);
        savePNG(renderer, destination);
    }
}

int RenderOptions::movieFrames(bool walk) const {
    if (!std::isfinite(seconds) || seconds <= 0 || fps < 1 || fps > 240 ||
        seconds * fps > std::numeric_limits<int>::max())
        throw std::invalid_argument("Invalid landscape movie duration or frame rate");
    return std::max(walk ? 2 : 1, int(std::llround(seconds * fps)));
}
static void renderMovie(const Recipe& recipe, const Scene& scene, const RenderOptions& options, int frames,
                        const std::filesystem::path& destination,
                        const std::filesystem::path& firstFramePNG, const auto& cameraAt) {
    @autoreleasepool {
        LandscapeRenderer renderer(recipe, scene, options.width, options.height);
        TemporaryOutput staged(destination);
        forge::VideoRecorder writer(
            {staged.path.string(), options.width, options.height, options.fps, false});
        if (!writer.error().empty())
            throw std::runtime_error(writer.error());
        for (int frame = 0; frame < frames; ++frame) {
            @autoreleasepool {
                renderer.draw(cameraAt(double(frame) / std::max(1, frames - 1)),
                              options.startSeconds + double(frame) / options.fps);
                if (frame == 0 && !firstFramePNG.empty())
                    savePNG(renderer, firstFramePNG);
                if (!writer.pushBGRA(renderer.pixels.data(), size_t(options.width) * 4))
                    throw std::runtime_error("Landscape movie encoding failed: " + writer.error());
            }
        }
        if (!writer.finish())
            throw std::runtime_error("Cannot finish landscape movie: " + writer.error());
        staged.publish(destination);
    }
}
void renderWalk(const Recipe& recipe, const Scene& scene, const Route& route, const Camera& start,
                const RenderOptions& options, const std::filesystem::path& destination,
                const std::filesystem::path& firstFramePNG) {
    const auto path = detail::routeNodes(route);
    const double distance = path.back().s;
    if (!std::isfinite(distance) || distance <= .01)
        throw std::invalid_argument("Invalid walk route");
    const detail::Surface terrain(recipe);
    const Point beginning = route.points.front();
    const double startGround = terrain.height(beginning);
    F3 initial = simd_normalize(vector(start.target) - vector(start.eye));
    auto cameraAt = [&](double progress) {
        if (progress == 0)
            return start;
        const double along = progress * distance;
        Point feet = detail::sample(path, along);
        double ahead = std::min(distance, along + 4.);
        Point a = detail::sample(path, std::min(along, distance - .6));
        Point b = detail::sample(path, std::max(ahead, .6));
        F3 tangent = simd_normalize(F3{float(b.x - a.x), 0, float(b.z - a.z)});
        const double ground = terrain.height(feet);
        const double rise = (terrain.height(b) - terrain.height(a)) /
                            std::max(.01, std::hypot(b.x - a.x, b.z - a.z));
        const double lead = std::clamp(along / 4., 0., 1.);
        const float blend = float(lead * lead * (3. - 2. * lead));
        const F3 dir = simd_normalize(
            initial * (1 - blend) +
            simd_normalize(F3{tangent.x, float(rise * .60 + .015), tangent.z}) * blend);
        Camera c = start;
        c.eye = {feet.x, ground + options.eyeHeight, feet.z};
        // Respect the authored optical center and lens on the first frame.
        c.eye.x += (start.eye.x - beginning.x) * (1 - blend);
        c.eye.z += (start.eye.z - beginning.z) * (1 - blend);
        c.eye.y += (start.eye.y - startGround - options.eyeHeight) * (1 - blend);
        c.target = {c.eye.x + dir.x, c.eye.y + dir.y, c.eye.z + dir.z};
        return c;
    };
    renderMovie(recipe, scene, options, options.movieFrames(true), destination, firstFramePNG, cameraAt);
}
void renderStationary(const Recipe& recipe, const Scene& scene, const Camera& camera,
                      const RenderOptions& options, const std::filesystem::path& destination,
                      const std::filesystem::path& firstFramePNG) {
    renderMovie(recipe, scene, options, options.movieFrames(false), destination, firstFramePNG, [&](double) { return camera; });
}
} // namespace forge::land
