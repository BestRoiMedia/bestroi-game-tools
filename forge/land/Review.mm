#include "Review.hpp"
#import <AppKit/AppKit.h>
#import <ImageIO/ImageIO.h>
#include <algorithm>
#include <cmath>
#include <memory>
#include <stdexcept>

namespace forge::land {
namespace {
using Image = std::unique_ptr<std::remove_pointer_t<CGImageRef>, decltype(&CGImageRelease)>;
Image read(const std::filesystem::path& p) {
    NSURL* url = [NSURL fileURLWithFileSystemRepresentation:p.c_str()
                                                isDirectory:NO
                                              relativeToURL:nil];
    CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, nullptr);
    CGImageRef img = src ? CGImageSourceCreateImageAtIndex(src, 0, nullptr) : nullptr;
    if (src)
        CFRelease(src);
    if (!img)
        throw std::runtime_error("cannot decode image: " + p.string());
    return {img, CGImageRelease};
}
void writeImage(CGContextRef ctx, const std::filesystem::path& p) {
    auto image = Image(CGBitmapContextCreateImage(ctx), CGImageRelease);
    NSMutableData* data = [NSMutableData data];
    auto dest = CGImageDestinationCreateWithData((__bridge CFMutableDataRef)data,
                                                 CFSTR("public.png"), 1, nullptr);
    if (!dest || !image)
        throw std::runtime_error("failed to create review image");
    CGImageDestinationAddImage(dest, image.get(), nullptr);
    bool ok = CGImageDestinationFinalize(dest);
    CFRelease(dest);
    NSURL* url = [NSURL fileURLWithFileSystemRepresentation:p.c_str()
                                                isDirectory:NO
                                              relativeToURL:nil];
    if (!ok || ![data writeToURL:url options:NSDataWritingAtomic error:nil])
        throw std::runtime_error("failed to save " + p.string());
}
void label(NSString* title, CGFloat x, CGFloat y, CGFloat size, NSColor* color) {
    [title drawAtPoint:NSMakePoint(x, y)
        withAttributes:@{
            NSFontAttributeName : [NSFont systemFontOfSize:size weight:NSFontWeightSemibold],
            NSForegroundColorAttributeName : color
        }];
}
} // namespace
std::array<int, 2> imageSize(const std::filesystem::path& p) {
    auto img = read(p);
    return {int(CGImageGetWidth(img.get())), int(CGImageGetHeight(img.get()))};
}
void reviewImages(const std::filesystem::path& reference, const std::filesystem::path& matched,
                  const std::vector<Mark>& marks, const std::filesystem::path& dir) {
    @autoreleasepool {
        const auto ref = read(reference), render = read(matched);
        const int tileWidth = 800,
                  tileHeight = std::lround(double(tileWidth) * CGImageGetHeight(ref.get()) /
                                           CGImageGetWidth(ref.get()));
        const int w = tileWidth * 2 + 30;
        for (bool pinned : {false, true}) {
            const int footer = pinned ? 16 + int((marks.size() + 2) / 3) * 25 : 10;
            const int h = tileHeight + footer + 41;
            auto colorSpace = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
            auto ctx = CGBitmapContextCreate(nullptr, w, h, 8, 0, colorSpace,
                                             kCGImageAlphaPremultipliedLast);
            CGColorSpaceRelease(colorSpace);
            if (!ctx)
                throw std::runtime_error("cannot allocate comparison image");
            [NSGraphicsContext saveGraphicsState];
            NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithCGContext:ctx
                                                                                       flipped:NO];
            CGContextSetRGBFillColor(ctx, 0.09, 0.105, 0.10, 1);
            CGContextFillRect(ctx, CGRectMake(0, 0, w, h));
            for (int i = 0; i < 2; i++) {
                const int left = 10 + i * (tileWidth + 10);
                label(i ? @"Forge · saved camera" : @"Reference image", left, h - 32, 18,
                      NSColor.whiteColor);
                CGContextDrawImage(ctx, CGRectMake(left, footer, tileWidth, tileHeight),
                                   i ? render.get() : ref.get());
                if (!pinned)
                    continue;
                for (size_t j = 0; j < marks.size(); j++) {
                    const auto& m = marks[j];
                    if (i && !m.projected)
                        continue;
                    double u = i ? m.projected->u : m.u, v = i ? m.projected->v : m.v;
                    if (u < 0 || u > 1 || v < 0 || v > 1)
                        continue;
                    const double x = left + tileWidth * u, y = footer + tileHeight * (1 - v);
                    CGContextSetRGBStrokeColor(ctx, 0.98, 0.79, 0.38, 1);
                    CGContextSetLineWidth(ctx, 2);
                    CGContextStrokeEllipseInRect(ctx, CGRectMake(x - 5, y - 5, 10, 10));
                    const int bx = std::clamp(int(x) + 6, left, left + tileWidth - 26),
                              by = std::clamp(int(y) + 4, footer, footer + tileHeight - 18);
                    CGContextSetRGBFillColor(ctx, .075, .09, .08, .92);
                    CGContextFillRect(ctx, CGRectMake(bx, by, 25, 18));
                    label([NSString stringWithFormat:@"%zu", j + 1], bx + 4, by, 13,
                          NSColor.whiteColor);
                }
            }
            if (pinned) {
                for (size_t j = 0; j < marks.size(); j++) {
                    NSString* name = [NSString stringWithUTF8String:marks[j].label.c_str()];
                    label([NSString stringWithFormat:@"%zu   %@", j + 1, name],
                          12 + int(j % 3) * (w / 3), footer - 27 - int(j / 3) * 25, 14,
                          NSColor.whiteColor);
                }
            }
            [NSGraphicsContext restoreGraphicsState];
            writeImage(ctx, dir / (pinned ? "reference-pins.png" : "comparison.png"));
            CGContextRelease(ctx);
        }
    }
}
} // namespace forge::land
