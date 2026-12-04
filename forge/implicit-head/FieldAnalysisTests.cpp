#include <algorithm>
#include "FieldAnalysis.hpp"
#include <filesystem>
#include <iostream>
#include <iomanip>
static void require(bool value,const char* message){if(!value)throw std::runtime_error(message);}
int main(int argc,char** argv){try{
 std::filesystem::path dir=argc>1?argv[1]:"field-analysis-test";std::filesystem::create_directories(dir);
 Params original{};original.width=800;original.height=1000;original.shape={1,1,1,1};original.camera={0,0,5.6f,.61086524f};original.anatomy={-.325f,.275f,-.5f,1.12f};original.sculpt={1,1,.296f,-.25f};
 const std::vector<std::string> names={"eye_left","eye_right","nose_tip","mouth_center","chin","forehead","temple_left","temple_right"};
 auto write=[&](const std::filesystem::path& file,const Params& target){std::ofstream out(file);out<<std::setprecision(9)<<"forge_face_landmarks 1\n";auto marks=anatomyLandmarks(target);for(auto& name:names){auto uv=projectLandmark(marks.at(name),target);out<<name<<" "<<uv.x<<" "<<uv.y<<"\n";}};
 auto identity=dir/"identity.ftarget";write(identity,original);Params p=original;fitReference(identity.string(),p);
 for(float x:{.25f,.5f,.75f})for(float y:{.25f,.5f,.75f}){auto q=evaluateCorrespondence(simd_float2{x,y},p);require(simd_length(q-simd_float2{x,y})<2e-5,"identity correspondence distorted the image");}
 Params known=original;known.camera={.22f,.035f,5.15f,.61086524f};known.sculpt.w=-.12;known.shape.x=.94;auto shifted=dir/"shifted.ftarget";write(shifted,known);p=original;auto marks=fitReference(shifted.string(),p,true);
 require(p.referenceMeta.w<p.referenceMeta.z*.65f,"camera fit did not reduce independently generated landmark error");
 for(auto& m:marks)require(simd_length(evaluateCorrespondence(projectLandmark(m.point,p),p)-m.target)<1e-4,"appearance correspondence misses a landmark");
 auto invalid=dir/"duplicate.ftarget";write(invalid,original);std::ofstream(invalid,std::ios::app)<<"eye_left .5 .5\n";bool rejected=false;try{fitReference(invalid.string(),p);}catch(const std::exception&){rejected=true;}require(rejected,"duplicate target silently accepted");
 std::cout<<"PASS: identity warp, independent camera recovery, landmark residuals and duplicate rejection\n";return 0;
 }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}}
