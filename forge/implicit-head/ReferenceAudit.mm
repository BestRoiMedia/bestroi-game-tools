#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#include "forge/CharacterVision.hpp"
#include <filesystem>
#include <fstream>
#include <iostream>
#include <algorithm>
using J=nlohmann::json;
static void save(CGImageRef image,const std::string& path){auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)path.data(),path.size(),false);auto dst=CGImageDestinationCreateWithURL(url,CFSTR("public.png"),1,nullptr);CFRelease(url);CGImageDestinationAddImage(dst,image,nullptr);if(!CGImageDestinationFinalize(dst))throw std::runtime_error("PNG write failed");CFRelease(dst);}
static void opaquePadding(forge::ReferenceImage& image){
 std::array<uint8_t,3> bg{180,180,180};for(int i=0;i<image.width*image.height;i++)if(image.rgba[i*4+3]>245){for(int c=0;c<3;c++)bg[c]=image.rgba[i*4+c];break;}
 for(int i=0;i<image.width*image.height;i++){if(image.rgba[i*4+3]<245)for(int c=0;c<3;c++)image.rgba[i*4+c]=bg[c];image.rgba[i*4+3]=255;}
}
static double edgeAt(const forge::ReferenceImage& image,double row,bool right){
 int y=std::clamp(int(row*image.height),0,image.height-1);std::vector<int> pixels;
 for(int x=0;x<image.width;x++)if(image.fgMask[y*image.width+x])pixels.push_back(x);
 if(pixels.empty())return -1;return double(right?pixels.back():pixels.front())/image.width;
}
int main(int argc,char** argv){try{
 if(argc!=4)throw std::runtime_error("reference_audit SHEET OUT_DIRECTORY CALIBRATION");
 std::filesystem::path out=argv[2];std::filesystem::create_directories(out);auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)argv[1],strlen(argv[1]),false);auto src=CGImageSourceCreateWithURL(url,nullptr);CFRelease(url);if(!src)throw std::runtime_error("cannot read sheet");auto sheet=CGImageSourceCreateImageAtIndex(src,0,nullptr);CFRelease(src);if(!sheet)throw std::runtime_error("cannot decode sheet");
 int W=int(CGImageGetWidth(sheet)),H=int(CGImageGetHeight(sheet));std::vector<forge::ReferenceImage> images;std::vector<forge::ReferenceAnalysis> analyses;J report;
 const char* names[]={"front","side","three-quarter","under-chin"};
 for(int i=0;i<4;i++){
  int x0=i*W/4+5,x1=(i+1)*W/4-5;auto crop=CGImageCreateWithImageInRect(sheet,CGRectMake(x0,5,x1-x0,H-10));auto path=(out/(std::string(names[i])+".png")).string();save(crop,path);CGImageRelease(crop);
  auto img=forge::loadReferenceImage(path,names[i],i==0?"front":i==1?"side":"closeup",1024);opaquePadding(img);auto analysis=forge::analyzeReference(img);report["views"].push_back(forge::referenceAnalysisToJSON(analysis));images.push_back(std::move(img));analyses.push_back(analysis);
  // Save the actual analysis mask with native CoreGraphics for inspection.
  std::vector<uint8_t> mask(size_t(1024*1024*4));for(int j=0;j<1024*1024;j++){for(int c=0;c<3;c++)mask[j*4+c]=images.back().fgMask[j]?255:0;mask[j*4+3]=255;}auto space=CGColorSpaceCreateDeviceRGB();auto provider=CGDataProviderCreateWithData(nullptr,mask.data(),mask.size(),nullptr);auto cg=CGImageCreate(1024,1024,8,32,4096,space,kCGImageAlphaLast,provider,nullptr,false,kCGRenderingIntentDefault);save(cg,(out/(std::string(names[i])+"-mask.png")).string());CGImageRelease(cg);CGDataProviderRelease(provider);CGColorSpaceRelease(space);
 }
 CGImageRelease(sheet);report["forge07_multiview"]=forge::multiViewConsistencyToJSON(forge::reconstructConsistentViews(images,analyses));report["scope"]="Head-only reference audit; whole-body landmark labels are not used to fit this head.";report["mesh_generation"]=false;
 // Calibration coordinates refer to the square 1024x1024 analysis images.
 struct Cal{double crown,chin,center,eye,nose,mouth;};Cal f{},s{};std::ifstream cal(argv[3]);std::string header;std::getline(cal,header);if(header!="forge_head_calibration 1")throw std::runtime_error("invalid calibration");std::string name;while(cal>>name){Cal* c=name=="front"?&f:&s;if(!(cal>>c->crown>>c->chin>>c->center>>c->eye>>c->nose>>c->mouth))throw std::runtime_error("invalid calibration row");if(c->chin-c->crown<.2)throw std::runtime_error("invalid crown/chin calibration");}
 std::ofstream profile(out/"head.fprofile");constexpr int N=128;constexpr double low=-1.25,high=.96;auto toY=[](double v,const Cal& c){return .96-(v-c.crown)/(c.chin-c.crown)*1.78;};
 auto frontRow=[&](double y){return f.crown+(.96-y)/1.78*(f.chin-f.crown);};auto sideRow=[&](double y){return s.crown+(.96-y)/1.78*(s.chin-s.crown);};
 auto sideZ=[&](double y,bool right){double x=edgeAt(images[1],sideRow(y),right);return x<0?0.0:(x-s.center)/(s.chin-s.crown)*1.78+.08;};
 double eyeY=toY(f.eye,f),noseY=toY(f.nose,f),mouthY=toY(f.mouth,f);profile<<"forge_head_profile 1\n"<<N<<" "<<low<<" "<<high<<" "<<sideZ(eyeY,false)+.105<<"\n"<<eyeY<<" "<<noseY<<" "<<mouthY<<" -.82\n";
 for(int i=0;i<N;i++){
  double y=low+(high-low)*i/(N-1);double l=edgeAt(images[0],frontRow(y),false),r=edgeAt(images[0],frontRow(y),true);double width=l<0?.02:std::max(f.center-l,r-f.center)/(f.chin-f.crown)*1.78;
  double zf=sideZ(y,false),zb=sideZ(y,true);double baseline=zf;
  // Nasal/labial sagittal projection is localized in X rather than widening the whole face.
  if(y<eyeY+.12&&y>mouthY-.10){double t=(y-(mouthY-.10))/(eyeY+.12-(mouthY-.10));baseline=sideZ(mouthY-.10,false)*(1-t)+sideZ(eyeY+.12,false)*t;baseline=std::max(baseline,zf);}
  profile<<std::max(.012,width)<<" "<<zf<<" "<<std::max(zf+.04,zb)<<" "<<baseline-zf<<"\n";
 }
 report["calibration"]={{"eye_y",eyeY},{"nose_y",noseY},{"mouth_y",mouthY},{"eye_center_z",sideZ(eyeY,false)+.105}};report["profile"]=(out/"head.fprofile").string();std::ofstream(out/"forge07-reference-audit.json")<<report.dump(2)<<"\n";std::cout<<report.dump(2)<<"\n";return 0;
 }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}}
