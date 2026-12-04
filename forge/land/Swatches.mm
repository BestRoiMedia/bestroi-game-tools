#include "Swatches.hpp"
#include "LandMesh.hpp"
#include "Review.hpp"
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <memory>
#include <stdexcept>

namespace forge::land {
namespace {
using Image = std::unique_ptr<std::remove_pointer_t<CGImageRef>, decltype(&CGImageRelease)>;

Image openImage(const std::filesystem::path& path) {
    NSURL* url = [NSURL fileURLWithFileSystemRepresentation:path.c_str()
                                                isDirectory:NO
                                              relativeToURL:nil];
    auto src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, nullptr);
    auto img = src ? CGImageSourceCreateImageAtIndex(src, 0, nullptr) : nullptr;
    if (src)
        CFRelease(src);
    if (!img)
        throw std::runtime_error("Cannot read reference material swatch: " + path.string());
    return {img, CGImageRelease};
}

// Remove broad shading from the source crop without flattening bark fissures,
// grit, mineral speckle or the hue of the reference material.
void normalizeIllumination(SwatchImage& result) {
    constexpr int n = tilePixels, radius = n / 8;
    std::vector<float> prefix((n + 1) * (n + 1));
    for (int y = 0; y < n; ++y) {
        float row = 0;
        for (int x = 0; x < n; ++x) {
            auto p = result.rgba.data() + 4 * (y * n + x);
            const float lum = (p[0] * .2126f + p[1] * .7152f + p[2] * .0722f) / 255.f;
            row += lum;
            prefix[(y + 1) * (n + 1) + x + 1] = prefix[y * (n + 1) + x + 1] + row;
        }
    }
    const float average = prefix.back() / (n * n);
    for (int y = 0; y < n; ++y)
        for (int x = 0; x < n; ++x) {
            const int x0 = std::max(0, x - radius), x1 = std::min(n, x + radius + 1);
            const int y0 = std::max(0, y - radius), y1 = std::min(n, y + radius + 1);
            auto at = [&](int i, int j) { return prefix[j * (n + 1) + i]; };
            const float neighborhood =
                (at(x1, y1) - at(x0, y1) - at(x1, y0) + at(x0, y0)) / ((x1 - x0) * (y1 - y0));
            const float gain = std::clamp(
                average / std::max(.04f, std::lerp(average, neighborhood, .79f)), .42f, 2.1f);
            auto p = result.rgba.data() + 4 * (y * n + x);
            for (size_t c = 0; c < 3; ++c) {
                p[c] = uint8_t(std::clamp(std::lround(p[c] * gain), 0L, 255L));
                result.mean[c] += p[c] * (1.f / (n * n * 255.f));
            }
            p[3] = 255;
        }
}

SwatchImage cropImage(CGImageRef reference, const Swatch& declaration) {
    const auto w = CGImageGetWidth(reference), h = CGImageGetHeight(reference);
    const auto x = std::floor(w * declaration.u0), y = std::floor(h * declaration.v0);
    const auto width = std::ceil(w * declaration.u1) - x,
               height = std::ceil(h * declaration.v1) - y;
    // CGImage cropping coordinates run from the top-left of the raster.
    Image cropped(CGImageCreateWithImageInRect(reference, CGRectMake(x, y, width, height)),
                  CGImageRelease);
    if (!cropped)
        throw std::runtime_error("Cannot crop swatch " + declaration.id);
    SwatchImage result{
        declaration.material, declaration.id, declaration.scale, width / height, {}, {}};
    result.rgba.resize(tilePixels * tilePixels * 4);
    auto cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    auto ctx = CGBitmapContextCreate(
        result.rgba.data(), tilePixels, tilePixels, 8, tilePixels * 4, cs,
        CGBitmapInfo(kCGBitmapByteOrder32Big) | CGBitmapInfo(kCGImageAlphaPremultipliedLast));
    CGColorSpaceRelease(cs);
    if (!ctx)
        throw std::runtime_error("Cannot allocate swatch crop");
    CGContextSetInterpolationQuality(ctx, kCGInterpolationHigh);
    CGContextDrawImage(ctx, CGRectMake(0, 0, tilePixels, tilePixels), cropped.get());
    CGContextRelease(ctx);
    normalizeIllumination(result);
    return result;
}

// A height field is planar between its X, Z and diagonal grid lines. At the
// first sign change, linear interpolation yields the exact intersected triangle.
std::optional<Vec3> terrainHit(const detail::Surface& land, Vec3 eye, Vec3 ray) {
    double first = 0., last = std::numeric_limits<double>::infinity();
    const auto& ground = land.recipe.terrain;
    auto clip = [&](double origin, double direction, double extent) {
        if (std::abs(direction) < 1.e-12)
            return std::abs(origin) <= extent;
        const double a = (-extent - origin) / direction, b = (extent - origin) / direction;
        first = std::max(first, std::min(a, b));
        last = std::min(last, std::max(a, b));
        return first <= last;
    };
    if (!clip(eye.x, ray.x, ground.width * .5) || !clip(eye.z, ray.z, ground.depth * .5))
        return {};
    if (!std::isfinite(last)) {
        const double y = land.height({eye.x, eye.z});
        if (ray.y < 0 && eye.y > y)
            return Vec3{eye.x, y, eye.z};
        return {};
    }
    std::vector<double> stops{first, last};
    const double gx = (eye.x + ground.width * .5) / land.dx,
                 gz = (eye.z + ground.depth * .5) / land.dz;
    const double vx = ray.x / land.dx, vz = ray.z / land.dz;
    auto gridLines = [&](double origin, double velocity) {
        if (std::abs(velocity) < 1.e-12)
            return;
        double a = origin + first * velocity, b = origin + last * velocity;
        for (int k = int(std::ceil(std::min(a, b))); k <= int(std::floor(std::max(a, b))); ++k) {
            const double at = (k - origin) / velocity;
            if (at > first && at < last)
                stops.push_back(at);
        }
    };
    gridLines(gx, vx);
    gridLines(gz, vz);
    gridLines(gx + gz, vx + vz);
    std::sort(stops.begin(), stops.end());
    auto at = [&](double t) { return detail::plus(eye, detail::times(ray, t)); };
    auto gap = [&](Vec3 p) { return p.y - land.height({p.x, p.z}); };
    double previous = first, above = gap(at(first));
    for (double t : stops) {
        const double below = gap(at(t));
        if (above > 0 && below <= 0)
            return at(std::lerp(previous, t, above / (above - below)));
        previous = t;
        above = below;
    }
    return {};
}

SwatchImage groundTile(CGImageRef reference, const Swatch& declaration, const Camera& camera,
                       const detail::Surface& land) {
    const double width = CGImageGetWidth(reference), height = CGImageGetHeight(reference);
    const double aspect = width / height;
    const auto fail = [&](const char* reason) {
        return std::runtime_error("Cannot rectify " + declaration.id + ": " + reason);
    };
    const double u = (declaration.u0 + declaration.u1) * .5,
                 v = (declaration.v0 + declaration.v1) * .5;
    const auto center = terrainHit(land, camera.eye, cameraRay(camera, aspect, u, v));
    if (!center)
        throw fail("crop center does not see terrain");
    const Vec3 normal = land.normal({center->x, center->z});
    const auto dot = [](Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; };
    const Vec3 towards = detail::minus(*center, camera.eye);
    auto planeAt = [&](double x, double y) {
        const Vec3 ray = cameraRay(camera, aspect, x, y);
        const double denominator = dot(ray, normal);
        if (denominator >= -.02)
            throw fail("crop crosses the terrain horizon");
        return detail::plus(camera.eye, detail::times(ray, dot(towards, normal) / denominator));
    };
    const double u0 = declaration.u0 + .5 / width, u1 = declaration.u1 - .5 / width;
    const double v0 = declaration.v0 + .5 / height, v1 = declaration.v1 - .5 / height;
    if (u0 >= u1 || v0 >= v1)
        throw fail("select a crop at least two pixels across");
    const Vec3 right = detail::normalized(detail::minus(planeAt(u1, v), planeAt(u0, v)));
    const Vec3 down = detail::normalized(detail::cross(normal, right));
    // Inscribe the largest square metric tile in the four-sided back-projection.
    // Distances to all four edge lines bound the half-width of an axis-aligned square.
    const std::array<Vec3, 4> corners{planeAt(u0, v0), planeAt(u1, v0), planeAt(u1, v1),
                                      planeAt(u0, v1)};
    double radius = std::numeric_limits<double>::infinity();
    for (size_t i = 0; i < 4; i++) {
        const Vec3 a = detail::minus(corners[i], *center),
                   b = detail::minus(corners[(i + 1) % 4], corners[i]);
        const double nx = dot(b, down), ny = -dot(b, right);
        radius = std::min(radius, std::abs(nx * dot(a, right) + ny * dot(a, down)) /
                                      (std::abs(nx) + std::abs(ny)));
    }
    if (!std::isfinite(radius) || radius <= 1.e-6)
        throw fail("degenerate terrain footprint");
    // Read the selected source window once; bilinear pixel fetches below use
    // its native resolution and preserve the top-left image origin.
    const size_t x0 = size_t(std::floor(declaration.u0 * width)),
                 y0 = size_t(std::floor(declaration.v0 * height));
    const size_t w = size_t(std::ceil(declaration.u1 * width)) - x0,
                 h = size_t(std::ceil(declaration.v1 * height)) - y0;
    Image crop(CGImageCreateWithImageInRect(reference, CGRectMake(x0, y0, w, h)), CGImageRelease);
    if (!crop)
        throw fail("cannot decode source crop");
    std::vector<uint8_t> pixels(w * h * 4);
    auto space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    auto ctx = CGBitmapContextCreate(pixels.data(), w, h, 8, w * 4, space,
                                     CGBitmapInfo(kCGBitmapByteOrder32Big) |
                                         kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(space);
    if (!ctx)
        throw fail("cannot read source pixels");
    CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), crop.get());
    CGContextRelease(ctx);
    SwatchImage result{declaration.material, declaration.id, declaration.scale, 1., {}, {}};
    result.rgba.resize(tilePixels * tilePixels * 4);
    for (int y = 0; y < tilePixels; ++y)
        for (int x = 0; x < tilePixels; ++x) {
            const double dx = radius * (2. * (x + .5) / tilePixels - 1.);
            const double dy = radius * (2. * (y + .5) / tilePixels - 1.);
            const Vec3 p = detail::plus(
                *center, detail::plus(detail::times(right, dx), detail::times(down, dy)));
            const auto uv = project(camera, p, aspect);
            if (!uv || uv->u < u0 || uv->u > u1 || uv->v < v0 || uv->v > v1)
                throw fail("tile extends beyond the selected crop");
            const double sx = std::clamp(uv->u * width - x0 - .5, 0., double(w - 1));
            const double sy = std::clamp(uv->v * height - y0 - .5, 0., double(h - 1));
            auto sample = [&](size_t ix, size_t iy, size_t c) {
                return double(pixels[4 * (iy * w + ix) + c]);
            };
            const size_t ix = size_t(sx), iy = size_t(sy), jx = std::min(w - 1, ix + 1),
                         jy = std::min(h - 1, iy + 1);
            for (size_t c = 0; c < 3; c++) {
                const double a = std::lerp(sample(ix, iy, c), sample(jx, iy, c), sx - ix);
                const double b = std::lerp(sample(ix, jy, c), sample(jx, jy, c), sx - ix);
                result.rgba[4 * (y * tilePixels + x) + c] =
                    uint8_t(std::lround(std::lerp(a, b, sy - iy)));
            }
        }
    normalizeIllumination(result);
    return result;
}
} // namespace

std::vector<SwatchImage> loadSwatches(const Recipe& recipe) {
    std::vector<SwatchImage> result;
    std::map<std::string, Image> references;
    std::optional<detail::Surface> surface;
    for (const auto& source : recipe.swatches) {
        auto ref = std::find_if(recipe.references.begin(), recipe.references.end(),
                                [&](const auto& r) { return r.id == source.reference; });
        if (ref == recipe.references.end())
            throw std::runtime_error("Missing swatch reference: " + source.reference);
        if (!references.contains(source.reference)) {
            references.emplace(source.reference, openImage(ref->image));
        }
        auto img = references.at(source.reference).get();
        if (source.rectifyGround) {
            const auto camera = std::find_if(recipe.cameras.begin(), recipe.cameras.end(),
                                             [&](const Camera& c) { return c.id == ref->camera; });
            if (camera == recipe.cameras.end())
                throw std::runtime_error("Missing camera for swatch " + source.id);
            if (!surface)
                surface.emplace(recipe);
            result.push_back(groundTile(img, source, *camera, *surface));
        } else {
            result.push_back(cropImage(img, source));
        }
    }
    return result;
}

std::vector<uint8_t> swatchPng(const SwatchImage& tile) {
    auto provider =
        CGDataProviderCreateWithData(nullptr, tile.rgba.data(), tile.rgba.size(), nullptr);
    auto cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    auto img =
        CGImageCreate(tilePixels, tilePixels, 8, 32, tilePixels * 4, cs,
                      CGBitmapInfo(kCGBitmapByteOrder32Big) | CGBitmapInfo(kCGImageAlphaLast),
                      provider, nullptr, false, kCGRenderingIntentDefault);
    CGColorSpaceRelease(cs);
    CGDataProviderRelease(provider);
    if (!img)
        throw std::runtime_error("Cannot create swatch for PNG");
    NSMutableData* data = [NSMutableData data];
    auto dest = CGImageDestinationCreateWithData((__bridge CFMutableDataRef)data,
                                                 CFSTR("public.png"), 1, nullptr);
    if (!dest) {
        CGImageRelease(img);
        throw std::runtime_error("Cannot create swatch PNG");
    }
    CGImageDestinationAddImage(dest, img, nullptr);
    const bool ok = CGImageDestinationFinalize(dest);
    CFRelease(dest);
    CGImageRelease(img);
    if (!ok)
        throw std::runtime_error("Cannot encode swatch PNG");
    const auto* begin = static_cast<const uint8_t*>(data.bytes);
    return {begin, begin + data.length};
}

void exportSwatches(const Recipe& recipe, const std::filesystem::path& directory) {
    auto swatches = loadSwatches(recipe);
    if (swatches.empty())
        return;
    std::filesystem::create_directories(directory);
    for (const auto& tile : swatches) {
        auto bytes = swatchPng(tile);
        NSData* png = [NSData dataWithBytes:bytes.data() length:bytes.size()];
        const auto path = directory / (tile.id + ".png");
        if (![png writeToFile:[NSString stringWithUTF8String:path.c_str()] atomically:YES])
            throw std::runtime_error("Cannot write swatch " + path.string());
    }
}
} // namespace forge::land
