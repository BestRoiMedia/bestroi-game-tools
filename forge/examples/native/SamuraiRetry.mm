// Direct native C++ scene construction for the reference samurai; no authoring language required.
#include "forge/SheetReconstruct.hpp"
#include "forge/anatomy/AnatomyGPU.hpp"
#include "forge/Video.hpp"
#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#include <filesystem>
#include <fstream>
#include <iostream>
using namespace forge::anatomy;namespace fs=std::filesystem;using J=nlohmann::json;
#include "FrontalDepthGuide.hpp"
static void png(const fs::path& file,const GPURenderResult& r){
 auto cs=CGColorSpaceCreateDeviceRGB();auto ctx=CGBitmapContextCreate((void*)r.bgraPixels.data(),r.width,r.height,8,r.width*4,cs,CGBitmapInfo(kCGBitmapByteOrder32Little)|CGBitmapInfo(kCGImageAlphaPremultipliedFirst));auto im=CGBitmapContextCreateImage(ctx);auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)file.c_str(),file.string().size(),false);auto dest=CGImageDestinationCreateWithURL(url,CFSTR("public.png"),1,nullptr);CGImageDestinationAddImage(dest,im,nullptr);if(!CGImageDestinationFinalize(dest))throw std::runtime_error("PNG save failed");CFRelease(dest);CFRelease(url);CGImageRelease(im);CGContextRelease(ctx);CGColorSpaceRelease(cs);
}
static void attach(EvaluatedAnatomyScene& sc,std::shared_ptr<ReferenceVolume> volume,double eyeHeight){
 auto skull=sc.worldFrames.at("frame.skull");auto v=std::make_shared<ReferenceVolume>(*volume);
 v->worldFromGrid=skull.compose({{0,.072*sc.head.skullHeightM-eyeHeight,0},Quatd::identity()});
 sc.referenceHead=v;
 std::erase_if(sc.tissueSegments,[](auto& s){return s.regionCode<30;});
 sc.cavitySegments.clear();sc.eyes.clear();sc.ears.clear();
 if(!sc.body.includeFullBody)sc.worldBounds=AABB3d{};
 for(int x=0;x<2;x++)for(int y=0;y<2;y++)for(int z=0;z<2;z++)sc.worldBounds.expand(v->worldFromGrid.transformPoint({x?v->hi.x:v->lo.x,y?v->hi.y:v->lo.y,z?v->hi.z:v->lo.z}));
 // Original analytic-head contact/identity metrics do not apply to this static sampled head.
 sc.fitSummary={};
}
int main(int argc,char** argv){@autoreleasepool{try{
 if(argc<2)throw std::runtime_error("forge_samurai_retry OUT_DIR [--reuse] [--resolution N]");fs::path out=fs::absolute(argv[1]);fs::create_directories(out);bool reuse=false,smooth=false,useDepth=false;int resolution=240;for(int i=2;i<argc;i++){std::string arg=argv[i];if(arg=="--reuse")reuse=true;else if(arg=="--depth")useDepth=true;else if(arg=="--smooth")smooth=true;else if(arg=="--resolution"&&i+1<argc)resolution=std::stoi(argv[++i]);else throw std::runtime_error("unknown argument");}
 const char* env_ev=std::getenv("FORGE_EVIDENCE_DIR");
 const fs::path evidence=env_ev?fs::path(env_ev):fs::path("../../Dojo/review/implicit-head");
 forge::SheetReconstructOptions options;options.turnaroundSheetPath=(evidence/"forge07/clay-views.png").string();options.detailSheetPath=(evidence/"forge07/clay-details.png").string();options.rearReferencePath=(evidence/"rear-coverage/back-reference.png").string();options.landmarkAtlasPath=(evidence/"rear-coverage/fit/atlas-report.json").string();options.targetHeightM=.32;options.keepPedestal=false;options.gridResolution=resolution;options.reliefStrength=1.;
 auto refs=fs::path(FORGE_SOURCE_DIR)/"specs/anatomy-v1/assets/reference";
 for(auto [role,name]:std::vector<std::pair<std::string,std::string>>{{"front","front"},{"side_left","side"},{"three_quarter","three-quarter"},{"low_angle","under-chin"},{"macro_eyes","eyes"},{"macro_profile","nose-lips"},{"macro_jaw","mouth-jaw"},{"macro_ear","ear"}})options.referenceImages[role]=(refs/(name+".png")).string();
 options.rearReferencePath=(refs/"back.png").string();
 std::shared_ptr<ReferenceVolume> v;
double eyeHeight=0;auto cache=out/"head.frefvol";
 if(reuse&&fs::exists(cache)){v=ReferenceVolume::load(cache.string());J m;std::ifstream(out/"volume.json")>>m;eyeHeight=m.at("eye_height_m");v->sources=m.at("sources").get<std::vector<std::string>>();}
 else{auto raw=forge::reconstructImplicitFromReferenceSheets(options);v=std::make_shared<ReferenceVolume>();v->nx=raw.nx;v->ny=raw.ny;v->nz=raw.nz;v->lo={raw.lo.x,raw.lo.y,raw.lo.z};v->hi={raw.hi.x,raw.hi.y,raw.hi.z};v->values=std::move(raw.values);v->sources=raw.usedSources;eyeHeight=raw.eyeHeightM;v->validateAndBound();if(useDepth){auto fit=guideFrontalDepth(*v,raw.frontUV,(evidence/"rear-coverage/depth/front.fdepth").string());std::ofstream(out/"depth-fit.json")<<fit.dump(2); }v->recondition();v->detailW=raw.detailWidth;v->detailH=raw.detailHeight;v->detail=std::move(raw.frontReliefM);v->detailMap=raw.frontUV;v->validateAndBound();v->save(cache.string());std::ofstream(out/"volume.json")<<J{{"dimensions",{v->nx,v->ny,v->nz}},{"eye_height_m",eyeHeight},{"sources",v->sources},{"lipschitz_bound",v->lipschitz},{"triangles",0},{"vertices",0},{"is_exact_sdf",false},{"detail_chart_dimensions",{v->detailW,v->detailH}},{"detail_is_geometry",true},{"expressions_supported",false}}.dump(2);}
 if(smooth){v->recondition();v->save(cache.string());}
 CompiledFanaRecipe rec;rec.subjectId="reference_samurai_cpp";rec.body.includeFullBody=false;rec.pose=makeCanonicalPosePreset("a_pose");rec.referencesTsvPath=(fs::path(FORGE_SOURCE_DIR)/"specs/anatomy-v1/references.tsv").string();auto head=instantiateAnatomyScene(rec);auto baselineRecipe=rec;baselineRecipe.runReferenceSolve=true;auto baseline=instantiateAnatomyScene(baselineRecipe);fs::create_directories(out/"baseline");for(auto [name,dir]:std::vector<std::pair<std::string,Vec3d>>{{"front",{0,0,-1}},{"profile",{1,0,0}},{"portrait",{.52,.05,-.85}},{"rear",{0,0,1}}}){GPURenderViewSpec view;view.width=800;view.height=1000;view.cameraDir=dir;view.diagnosticMode=1;view.samplesPerPixel=4;png(out/"baseline"/(name+".png"),renderAnatomyViewGPU(baseline,view));}attach(head,v,eyeHeight);
 FanaInspectCmd ic;ic.outDir=(out/"head").string();ic.views={"front","left_profile","three_quarter","back","top","under_jaw"};ic.modes={"clay","normal"};ic.crops={"eyes","nose_lips","mouth_jaw","ear_L"};inspectAnatomySceneGPU(head,ic);
 J probes=J::array();std::vector<Vec3d> pts;auto bounds=head.worldBounds;for(int y=0;y<9;y++)for(int z=0;z<7;z++)for(int x=0;x<9;x++)pts.push_back(bounds.lo+Vec3d{(bounds.hi.x-bounds.lo.x)*x/8,(bounds.hi.y-bounds.lo.y)*y/8,(bounds.hi.z-bounds.lo.z)*z/6});auto parity=verifyCPUGPUFieldParity(head,pts,false);
 for(auto [name,dir]:std::vector<std::pair<std::string,Vec3d>>{{"front",{0,0,-1}},{"profile",{1,0,0}},{"portrait",{.52,.05,-.85}},{"rear",{0,0,1}}}){GPURenderViewSpec view;view.width=800;view.height=1000;view.cameraDir=dir;view.diagnosticMode=1;view.samplesPerPixel=4;png(out/(name+".png"),renderAnatomyViewGPU(head,view));}
 rec.body.includeFullBody=true;rec.pose=makeCanonicalPosePreset("chudan_guard");rec.garments={{"gi","kimono_gi",.010,.0022,.003},{"hakama","hakama",.012,.0024,.003},{"obi","obi",.006,.0032,.0035}};auto body=instantiateAnatomyScene(rec);for(auto& segment:body.garmentSegments){auto dir=normalize3(segment.b-segment.a);segment.flatEnds=std::abs(dir.y)>.86; if(segment.regionCode==70&&std::abs(dir.y)<.86){segment.rA*=.72;segment.rB*=.72;}if(segment.regionCode==71){segment.rA*=.85;segment.rB*=.85;}}attach(body,v,eyeHeight);ic.outDir=(out/"body").string();ic.views={"front","left_profile","three_quarter","back"};ic.modes={"beauty","clay"};ic.crops={"hand_L","foot_L"};inspectAnatomySceneGPU(body,ic);
 GPURenderViewSpec bv;bv.width=800;bv.height=1200;bv.cameraDir={.40,.05,-.916};bv.diagnosticMode=0;png(out/"samurai.png",renderAnatomyViewGPU(body,bv));
 auto moviePath=out/"head_orbit.mp4";int movieVersion=1;while(fs::exists(moviePath))moviePath=out/("head_orbit_v"+std::to_string(++movieVersion)+".mp4");forge::VideoRecorder video({moviePath.string(),640,800,24,false});for(int i=0;i<72;i++){GPURenderViewSpec vs;vs.width=640;vs.height=800;vs.samplesPerPixel=2;double yaw=2*3.141592653589793*i/72;vs.cameraDir={sin(yaw),.05,-cos(yaw)};vs.diagnosticMode=1;auto r=renderAnatomyViewGPU(head,vs);if(!video.pushBGRA(r.bgraPixels.data(),640*4))throw std::runtime_error(video.error());}if(!video.finish())throw std::runtime_error(video.error());
 J report={{"source","direct native C++ construction and Metal field rendering"},{"head_representation","trilinear scalar field before any mesh extraction"},{"triangles",0},{"vertices",0},{"cpu_gpu",parity.toJSON()},{"head_is_static",true},{"orbit",moviePath.string()},{"all_nine_reference_landmark_report",options.landmarkAtlasPath},{"visual_approval",false},{"body_proportions","design priors"},{"clothing","analytic approximation; not a sewn cloth simulation"},{"paid_calls",0}};std::ofstream(out/"retry-report.json")<<report.dump(2);std::cout<<report.dump(2)<<'\n';return parity.parityPass?0:2;
 }catch(std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}}
