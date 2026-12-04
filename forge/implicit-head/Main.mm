#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#import <simd/simd.h>
#include "forge/Video.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <vector>
#include "FieldAnalysis.hpp"
#include "Profile.hpp"
#include "Sculpt.hpp"
#include "Probe.hpp"
#include "DepthAtlas.hpp"
#import <MetalKit/MetalKit.h>
#include <set>
static std::map<std::string,std::vector<float>> readDefinition(const std::string& path){
 std::ifstream in(path);if(!in)throw std::runtime_error("cannot read head definition");
 std::string line;std::map<std::string,std::vector<float>> fields;
 const std::map<std::string,size_t> arity={{"head_width",1},{"jaw_width",1},{"nose_projection",1},{"eye_opening",1},{"age",1},{"skin",3},{"hair",3},{"background",3},{"camera_yaw",1},{"camera_pitch",1},{"camera_distance",1},{"fov_degrees",1},{"eye_depth",1},{"eye_spacing",1},{"lip_projection",1},{"nose_width",1},{"cranium_height",1},{"neck_width",1},{"brow_height",1},{"camera_target_y",1},{"hair_visibility",1}};
 if(!std::getline(in,line)||line!="forge_implicit_head 1")throw std::runtime_error("expected forge_implicit_head 1 header");
 std::set<std::string> optional={"eye_depth","eye_spacing","lip_projection","nose_width","cranium_height","neck_width","brow_height","camera_target_y","hair_visibility"};
 size_t number=1;while(std::getline(in,line)){++number;line=line.substr(0,line.find('#'));std::istringstream row(line);std::string key;if(!(row>>key))continue;
  auto it=arity.find(key);if(it==arity.end()||fields.contains(key))throw std::runtime_error("unknown/duplicate field at line "+std::to_string(number));
  std::vector<float> v(it->second);for(auto& x:v)if(!(row>>x)||!std::isfinite(x))throw std::runtime_error("invalid number at line "+std::to_string(number));
  std::string extra;if(row>>extra)throw std::runtime_error("extra token at line "+std::to_string(number));fields[key]=v;
 }
 for(auto& [k,n]:arity)if(!fields.contains(k)&&!optional.contains(k))throw std::runtime_error("missing field "+k);
 for(auto [k,v]:std::map<std::string,float>{{"eye_depth",-.325f},{"eye_spacing",.275f},{"lip_projection",-.50f},{"nose_width",1.12f},{"cranium_height",1.f},{"neck_width",1.05f},{"brow_height",.296f},{"camera_target_y",-.25f},{"hair_visibility",1.f}})if(!fields.contains(k))fields[k]={v};
 for(auto key:{"head_width","jaw_width","nose_projection","eye_opening"})if(fields[key][0]<.6||fields[key][0]>1.4)throw std::runtime_error("shape parameter outside [0.6,1.4]");
 for(auto key:{"skin","hair","background"})for(float x:fields[key])if(x<0||x>1)throw std::runtime_error("linear colour outside [0,1]");
 for(auto [key,range]:std::map<std::string,std::pair<float,float>>{{"eye_depth",{-.45f,-.20f}},{"eye_spacing",{.20f,.35f}},{"lip_projection",{-.58f,-.44f}},{"nose_width",{.7f,1.5f}},{"cranium_height",{.8f,1.2f}},{"neck_width",{.8f,1.3f}},{"brow_height",{.25f,.38f}},{"camera_target_y",{-.5f,.5f}}})if(fields[key][0]<range.first||fields[key][0]>range.second)throw std::runtime_error("anatomy field out of range: "+key);
 if(fields["age"][0]<0||fields["age"][0]>1||fields["camera_distance"][0]<3||fields["camera_distance"][0]>10||fields["fov_degrees"][0]<20||fields["fov_degrees"][0]>70)throw std::runtime_error("invalid age/camera range");return fields;
}
static void savePNG(const std::string& path,const std::vector<uint8_t>& rgba,int width,int height){
 auto space=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);auto provider=CGDataProviderCreateWithData(nullptr,rgba.data(),rgba.size(),nullptr);
 auto img=CGImageCreate(width,height,8,32,width*4,space,CGBitmapInfo(kCGBitmapByteOrderDefault)|CGBitmapInfo(kCGImageAlphaLast),provider,nullptr,false,kCGRenderingIntentDefault);
 NSURL* url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:path.c_str()]];auto dest=CGImageDestinationCreateWithURL((__bridge CFURLRef)url,CFSTR("public.png"),1,nullptr);if(!dest)throw std::runtime_error("cannot create PNG output");CGImageDestinationAddImage(dest,img,nullptr);bool ok=CGImageDestinationFinalize(dest);CFRelease(dest);CGImageRelease(img);CGDataProviderRelease(provider);CGColorSpaceRelease(space);if(!ok)throw std::runtime_error("PNG write failed");
}
int main(int argc,char** argv){@autoreleasepool{try{
 if(argc<2){std::cout<<"forge_implicit_head FILE.fhead --out image.png [--width 1000 --height 1200 --samples 8 --yaw radians --movie clip.mp4 --frames 48 --fps 24]\n";return 0;}
 std::string definition=argv[1],output,moviePath,referencePath,targetPath,sweepSpec,profilePath,profileMode="cage",sculptPath,viewPath,probePath,depthDirectory,atlasPath;int diagnostic=0;bool fitCamera=false;int width=1000,height=1200,samples=8,frames=48,fps=24;float yawOverride=1000;
 for(int i=2;i<argc;i++){std::string a=argv[i];if(i+1>=argc)throw std::runtime_error("missing argument");std::string value=argv[++i];if(a=="--depth-atlas")depthDirectory=value;else if(a=="--atlas")atlasPath=value;else if(a=="--sculpt")sculptPath=value;else if(a=="--view")viewPath=value;else if(a=="--probes")probePath=value;else if(a=="--profile-mode")profileMode=value;else if(a=="--profile")profilePath=value;else if(a=="--sweep")sweepSpec=value;else if(a=="--fit-camera")fitCamera=std::stoi(value)!=0;else if(a=="--reference")referencePath=value;else if(a=="--landmarks")targetPath=value;else if(a=="--diagnostic")diagnostic=std::stoi(value);else if(a=="--out")output=value;else if(a=="--movie")moviePath=value;else if(a=="--width")width=std::stoi(value);else if(a=="--height")height=std::stoi(value);else if(a=="--samples")samples=std::stoi(value);else if(a=="--frames")frames=std::stoi(value);else if(a=="--fps")fps=std::stoi(value);else if(a=="--yaw")yawOverride=std::stof(value);else throw std::runtime_error("unknown option "+a);}
 if(output.empty()||width<64||height<64||width>4096||height>4096||samples<1||samples>64||frames<1||frames>600||fps<1||fps>60||!std::isfinite(yawOverride)||diagnostic<0||diagnostic>4)throw std::runtime_error("invalid output/render bounds");
 if(!depthDirectory.empty()&&(diagnostic!=1||!probePath.empty()||!sweepSpec.empty()||!referencePath.empty()||!targetPath.empty()))throw std::runtime_error("experimental depth mode requires clay diagnostic 1; probes, parameter sweeps and appearance projection are not supported");
 auto fields=readDefinition(definition);Params p{};p.width=width;p.height=height;p.samples=depthDirectory.empty()?samples:1;
 p.shape={fields["head_width"][0],fields["jaw_width"][0],fields["nose_projection"][0],fields["eye_opening"][0]};
 p.skinAge={fields["skin"][0],fields["skin"][1],fields["skin"][2],fields["age"][0]};
 p.hair={fields["hair"][0],fields["hair"][1],fields["hair"][2],fields["hair_visibility"][0]};p.background={fields["background"][0],fields["background"][1],fields["background"][2],0};
 p.camera={fields["camera_yaw"][0],fields["camera_pitch"][0],fields["camera_distance"][0],fields["fov_degrees"][0]*float(M_PI)/180};p.animation={1,float(diagnostic),0,profileMode=="raw"?1.f:0.f};
 p.features={.17f,-.115f,-.369f,-.825f};if(!profilePath.empty())readHeadProfile(profilePath,p);
 p.anatomy={fields["eye_depth"][0],fields["eye_spacing"][0],fields["lip_projection"][0],fields["nose_width"][0]};
 p.sculpt={fields["cranium_height"][0],fields["neck_width"][0],fields["brow_height"][0],fields["camera_target_y"][0]};p.referenceCamera=p.camera;
 if(!sculptPath.empty())readSculpt(sculptPath,p);if(!viewPath.empty())readView(viewPath,p);
 std::vector<Landmark> landmarks;if(!targetPath.empty())landmarks=fitReference(targetPath,p,fitCamera);p.referenceCamera=p.camera;if(yawOverride!=1000)p.camera.x=yawOverride;
 id<MTLDevice> device=MTLCreateSystemDefaultDevice();if(!device)throw std::runtime_error("no Metal GPU");NSError* error=nil;
 NSString* source=[NSString stringWithContentsOfFile:@HEAD_SHADER_PATH encoding:NSUTF8StringEncoding error:&error];if(!source)throw std::runtime_error("cannot read field shader");
 id<MTLLibrary> lib=[device newLibraryWithSource:source options:nil error:&error];if(!lib)throw std::runtime_error(error.localizedDescription.UTF8String);
 id<MTLComputePipelineState> pipeline=[device newComputePipelineStateWithFunction:[lib newFunctionWithName:(depthDirectory.empty()?@"renderHead":@"renderAtlas")] error:&error];if(!pipeline)throw std::runtime_error(error.localizedDescription.UTF8String);
 MTKTextureLoader* loader=[[MTKTextureLoader alloc]initWithDevice:device];id<MTLTexture> reference=nil;
 if(!referencePath.empty()){reference=[loader newTextureWithContentsOfURL:[NSURL fileURLWithPath:[NSString stringWithUTF8String:referencePath.c_str()]] options:@{MTKTextureLoaderOptionSRGB:@YES,MTKTextureLoaderOptionGenerateMipmaps:@YES,MTKTextureLoaderOptionOrigin:MTKTextureLoaderOriginTopLeft} error:&error];if(!reference)throw std::runtime_error(error.localizedDescription.UTF8String);if(landmarks.empty())throw std::runtime_error("reference projection requires landmark targets");p.referenceMeta.x=1;}
 if(!reference){auto rd=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO];reference=[device newTextureWithDescriptor:rd];uint32_t white=0xffffffff;[reference replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:&white bytesPerRow:4];}
 id<MTLCommandQueue> queue=[device newCommandQueue];id<MTLBuffer> paramBuffer=[device newBufferWithLength:sizeof(p) options:MTLResourceStorageModeShared];auto desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:width height:height mipmapped:NO];desc.usage=MTLTextureUsageShaderWrite;desc.storageMode=MTLStorageModeShared;id<MTLTexture> texture=[device newTextureWithDescriptor:desc];if(!texture)throw std::runtime_error("GPU texture allocation failed");
 std::filesystem::create_directories(std::filesystem::absolute(output).parent_path());std::vector<simd_float4> pixels(size_t(width)*height);std::vector<uint8_t> rgba(pixels.size()*4),bgra(rgba.size());double gpuMS=0;auto begin=std::chrono::steady_clock::now();
 id<MTLTexture> depthVolume=nil;if(!depthDirectory.empty()){if(atlasPath.empty())throw std::runtime_error("--depth-atlas requires --atlas report");depthVolume=buildDepthAtlas(depthDirectory,atlasPath,p,device,lib,queue,output);}
 auto render=[&](){memcpy(paramBuffer.contents,&p,sizeof(p));auto cmd=[queue commandBuffer];auto enc=[cmd computeCommandEncoder];[enc setComputePipelineState:pipeline];[enc setTexture:texture atIndex:0];[enc setTexture:reference atIndex:1];if(depthVolume)[enc setTexture:depthVolume atIndex:2];[enc setBuffer:paramBuffer offset:0 atIndex:0];[enc dispatchThreads:MTLSizeMake(width,height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];[enc endEncoding];[cmd commit];[cmd waitUntilCompleted];if(cmd.status==MTLCommandBufferStatusError)throw std::runtime_error(cmd.error.localizedDescription.UTF8String);gpuMS+=(cmd.GPUEndTime-cmd.GPUStartTime)*1000;[texture getBytes:pixels.data() bytesPerRow:size_t(width)*sizeof(simd_float4) fromRegion:MTLRegionMake2D(0,0,width,height) mipmapLevel:0];for(size_t i=0;i<pixels.size();i++){for(int c=0;c<3;c++){float x=pixels[i][c];if(!std::isfinite(x))throw std::runtime_error("non-finite GPU pixel");rgba[4*i+c]=uint8_t(std::clamp(x,0.f,1.f)*255+.5f);}rgba[4*i+3]=255;}};
 render();savePNG(output,rgba,width,height);if(!probePath.empty())runFieldProbes(probePath,output,p,lib,device,queue);
 fields["head_width"]={float(p.shape.x)};fields["camera_yaw"]={float(p.camera.x)};fields["camera_pitch"]={float(p.camera.y)};fields["camera_distance"]={float(p.camera.z)};fields["camera_target_y"]={float(p.sculpt.w)};
 {std::ofstream resolved(output+".resolved.fhead");resolved<<"forge_implicit_head 1\n";for(auto& [key,values]:fields){resolved<<key;for(float v:values)resolved<<" "<<v;resolved<<"\n";}}

 if(!landmarks.empty()){NSMutableArray* rows=[NSMutableArray array];for(auto& l:landmarks){auto uv=projectLandmark(l.point,p);[rows addObject:@{@"name":[NSString stringWithUTF8String:l.name.c_str()],@"native_uv":@[@(uv.x),@(uv.y)],@"reference_uv":@[@(l.target.x),@(l.target.y)]}];}double correspondenceError=0;for(auto& l:landmarks){auto delta=evaluateCorrespondence(projectLandmark(l.point,p),p)-l.target;correspondenceError+=simd_dot(delta,delta);}correspondenceError=std::sqrt(correspondenceError/landmarks.size());NSDictionary* analysis=@{@"appearance_correspondence_rms_uv":@(correspondenceError),@"schema":@"forge.field-correspondence/1",@"method":@"semantic 3D landmarks and native thin-plate spline appearance correspondence",@"annotation_source":@"AI visual annotation of generated reference; not automatic landmark detection",@"before_camera_fit_rms_uv":@(float(p.referenceMeta.z)),@"after_camera_fit_rms_uv":@(float(p.referenceMeta.w)),@"landmarks":rows};NSData* ld=[NSJSONSerialization dataWithJSONObject:analysis options:NSJSONWritingPrettyPrinted error:nil];[ld writeToFile:[NSString stringWithUTF8String:(output+".landmarks.json").c_str()] atomically:YES];}
 if(!sweepSpec.empty()){
  std::replace(sweepSpec.begin(),sweepSpec.end(),':',' ');std::istringstream spec(sweepSpec);std::string field;float low,high;int count;
  if(!(spec>>field>>low>>high>>count)||!std::isfinite(low+high)||count<2||count>12||low>=high)throw std::runtime_error("invalid sweep field:low:high:count");
  std::map<std::string,std::pair<float,float>> ranges={{"eye_depth",{-.45f,-.2f}},{"eye_spacing",{.2f,.35f}},{"lip_projection",{-.58f,-.44f}},{"nose_width",{.7f,1.5f}},{"head_width",{.6f,1.4f}},{"jaw_width",{.6f,1.4f}}};
  if(!ranges.contains(field)||low<ranges.at(field).first||high>ranges.at(field).second)throw std::runtime_error("sweep outside anatomy bounds");
  Params original=p;NSMutableArray* variants=[NSMutableArray array];
  for(int i=0;i<count;i++){
   float value=low+(high-low)*float(i)/(count-1);p=original;
   if(field=="eye_depth")p.anatomy.x=value;else if(field=="eye_spacing")p.anatomy.y=value;else if(field=="lip_projection")p.anatomy.z=value;else if(field=="nose_width")p.anatomy.w=value;else if(field=="head_width")p.shape.x=value;else if(field=="jaw_width")p.shape.y=value;
   if(!targetPath.empty())fitReference(targetPath,p);
   render();std::string file=output+".sweep-"+std::to_string(i)+".png";savePNG(file,rgba,width,height);
   [variants addObject:@{@"index":@(i),@"value":@(value),@"image":[NSString stringWithUTF8String:file.c_str()]}];
  }
  p=original;NSDictionary* sweep=@{@"schema":@"forge.field-sweep/1",@"parameter":[NSString stringWithUTF8String:field.c_str()],@"variants":variants,@"mesh_conversion":@NO};NSData* sd=[NSJSONSerialization dataWithJSONObject:sweep options:NSJSONWritingPrettyPrinted error:nil];[sd writeToFile:[NSString stringWithUTF8String:(output+".sweep.json").c_str()] atomically:YES];
 }
 if(!moviePath.empty()){std::filesystem::create_directories(std::filesystem::absolute(moviePath).parent_path());forge::VideoRecorder movie({moviePath,width,height,fps,false});if(!movie.error().empty())throw std::runtime_error(movie.error());float initialYaw=p.camera.x;for(int f=0;f<frames;f++){@autoreleasepool{p.frame=f;float t=float(f)/fps;p.camera.x=initialYaw+.38*sin(t*2*M_PI/(float(frames)/fps));float blink=exp(-pow((t-1.05f)/.075f,2));p.animation.x=1-.97f*blink;render();for(size_t i=0;i<pixels.size();i++){bgra[i*4]=rgba[i*4+2];bgra[i*4+1]=rgba[i*4+1];bgra[i*4+2]=rgba[i*4];bgra[i*4+3]=255;}if(!movie.pushBGRA(bgra.data(),width*4))throw std::runtime_error(movie.error());}}if(!movie.finish())throw std::runtime_error(movie.error());}
 NSDictionary* report=@{@"schema":@"forge.implicit-head/1",@"gpu":device.name,@"source":(depthDirectory.empty()?@"analytic implicit fields evaluated directly in a Metal compute kernel":@"experimental frontal learned-depth field over an all-view fitted implicit prior"),@"front_depth_candidate":@(!depthDirectory.empty()),@"sculpt_source":[NSString stringWithUTF8String:sculptPath.c_str()],@"sculpt_controls":@(int(p.sculptMeta.x)),@"view_source":[NSString stringWithUTF8String:viewPath.c_str()],@"profile_prior_used":@(!profilePath.empty()),@"profile_mode":[NSString stringWithUTF8String:profileMode.c_str()],@"profile_cage_weight":@0.12,@"reference_projection":@(!referencePath.empty()),@"diagnostic_mode":@(diagnostic),@"triangles":@0,@"vertices":@0,@"mesh_conversion":@NO,@"raster_draw_calls":@0,@"width":@(width),@"height":@(height),@"samples_per_pixel":@(p.samples),@"frames":@(moviePath.empty()?1:frames),@"gpu_ms_total":@(gpuMS),@"elapsed_seconds":@(std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()),@"visual_approval":@NO};NSData* data=[NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted error:nil];[data writeToFile:[NSString stringWithUTF8String:(output+".json").c_str()] atomically:YES];
 if(!moviePath.empty()){NSDictionary* videoReport=@{@"schema":@"forge.implicit-head-video/1",@"source":@"native Metal compute field renderer",@"definition":[NSString stringWithUTF8String:std::filesystem::absolute(definition).string().c_str()],@"frames":@(frames),@"fps":@(fps),@"duration_seconds":@(double(frames)/fps),@"camera_orbit_amplitude_radians":@0.38,@"blink_animated":@(depthDirectory.empty()),@"blink_center_seconds":@1.05,@"blink_width_seconds":@0.075,@"mesh_conversion":@NO,@"triangles":@0,@"visual_approval":@NO};NSData* vd=[NSJSONSerialization dataWithJSONObject:videoReport options:NSJSONWritingPrettyPrinted error:nil];[vd writeToFile:[NSString stringWithUTF8String:(moviePath+".json").c_str()] atomically:YES];}
 std::cout<<std::string((const char*)data.bytes,data.length)<<"\n";return 0;
 }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}}}
