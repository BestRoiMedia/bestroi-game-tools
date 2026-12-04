#pragma once
#include <simd/simd.h>
#include <array>
#include <cmath>
#include <fstream>
#include <map>
#include <string>
#include <sstream>

#include <stdexcept>
#include <vector>
struct Params {
 uint32_t width,height,samples,frame;
 simd_float4 shape,skinAge,hair,background,camera,animation;
 simd_float4 anatomy,sculpt,referenceCamera,referenceMeta;
 simd_float4 warpPoints[24],warpWeights[24],warpAffine[3];
 simd_float4 profileMeta,features;
 simd_float4 headRows[128];
 simd_float4 view,sculptMeta,sculptAffine[3],sculptCenters[64],sculptWeights[64];
};
static_assert(sizeof(Params)==5200,"CPU/Metal uniform layout mismatch");
struct Landmark {std::string name;simd_float3 point;simd_float2 target;};
inline simd_float2 projectLandmark(simd_float3 point,const Params& p){
 float yaw=p.camera.x,pitch=p.camera.y;simd_float3 target={0,p.sculpt.w,0};
 simd_float3 eye=target+simd_float3{std::sin(yaw)*std::cos(pitch),std::sin(pitch),-std::cos(yaw)*std::cos(pitch)}*p.camera.z;
 auto forward=simd_normalize(target-eye),right=simd_normalize(simd_cross(forward,simd_float3{0,1,0})),up=simd_cross(right,forward),delta=point-eye;
 float z=simd_dot(delta,forward),f=std::tan(p.camera.w*.5f),aspect=float(p.width)/p.height;
 return {.5f+.5f*simd_dot(delta,right)/(z*f*aspect),.5f-.5f*simd_dot(delta,up)/(z*f)};
}
inline std::map<std::string,simd_float3> anatomyLandmarks(const Params& p){
 float e=p.anatomy.y*p.shape.x;
 return {{"eye_left",simd_float3{e,.17f,p.anatomy.x-.125f}},{"eye_right",simd_float3{-e,.17f,p.anatomy.x-.125f}},
 {"nose_tip",simd_float3{0,-.115f,-.688f-(p.shape.z-1)*.1f}},
 {"mouth_left",simd_float3{.19f*p.shape.x,-.369f,p.anatomy.z-.03f}},{"mouth_right",simd_float3{-.19f*p.shape.x,-.369f,p.anatomy.z-.03f}},
 {"mouth_center",simd_float3{0,-.369f,p.anatomy.z-.03f}},{"chin",simd_float3{0,-.825f,-.20f}},
 {"brow_left",simd_float3{e,p.sculpt.z,-.46f}},{"brow_right",simd_float3{-e,p.sculpt.z,-.46f}},
 {"temple_left",simd_float3{.58f*p.shape.x,.15f,-.15f}},{"temple_right",simd_float3{-.58f*p.shape.x,.15f,-.15f}},
 {"scalp_top",simd_float3{0,.96f*p.sculpt.x,-.1f}},{"forehead",simd_float3{0,.60f,-.40f}},
 {"jaw_left",simd_float3{.40f*p.shape.x,-.58f,.0f}},{"jaw_right",simd_float3{-.40f*p.shape.x,-.58f,.0f}},{"neck_center",simd_float3{0,-1.06f,-.03f}},
 {"cheek_left",simd_float3{.45f*p.shape.x,-.10f,-.35f}},{"cheek_right",simd_float3{-.45f*p.shape.x,-.10f,-.35f}}};
}
inline double tps(double r2){return r2<1e-12?0:r2*std::log(r2);}
inline std::vector<Landmark> fitReference(const std::string& path,Params& p,bool fitCamera=false){
 std::ifstream in(path);std::string line;if(!std::getline(in,line)||line!="forge_face_landmarks 1")throw std::runtime_error("invalid landmark target header");
 auto points=anatomyLandmarks(p);std::vector<Landmark> marks;std::map<std::string,bool> used;
 while(std::getline(in,line)){line=line.substr(0,line.find('#'));std::istringstream row(line);std::string name;if(!(row>>name))continue;float x,y;if(!(row>>x>>y)||!std::isfinite(x+y)||x<0||x>1||y<0||y>1||!points.contains(name)||used[name])throw std::runtime_error("invalid/duplicate landmark "+name);used[name]=true;std::string extra;if(row>>extra)throw std::runtime_error("extra landmark token");marks.push_back({name,points.at(name),{x,y}});}
 if(fitCamera){
  auto loss=[&](){auto geometry=anatomyLandmarks(p);double sum=0;for(auto& m:marks){auto uv=projectLandmark(geometry.at(m.name),p);auto delta=uv-m.target;double weight=(m.name.starts_with("temple")||m.name.starts_with("jaw")||m.name.starts_with("neck"))?.35:1;sum+=weight*simd_dot(delta,delta);}return sum;};
  p.referenceMeta.z=float(std::sqrt(loss()/marks.size()));
  std::array<float,5> step={.12f,.06f,.45f,.12f,.08f};
  for(int round=0;round<11;round++)for(int axis=0;axis<5;axis++){
   auto get=[&](){return axis<3?p.camera[axis]:axis==3?p.sculpt.w:p.shape.x;};
   auto set=[&](float v){if(axis<3)p.camera[axis]=std::clamp(v,axis==0?-.55f:axis==1?-.15f:3.f,axis==0?.55f:axis==1?.15f:8.f);else if(axis==3)p.sculpt.w=std::clamp(v,-.5f,.5f);else p.shape.x=std::clamp(v,.8f,1.2f);};
   float original=get(),best=original;double bestLoss=loss();for(float sign:{-1.f,1.f}){set(original+step[axis]*sign);double candidate=loss();if(candidate<bestLoss){bestLoss=candidate;best=get();}}set(best);step[axis]*=.77f;
  }
  p.referenceMeta.w=float(std::sqrt(loss()/marks.size()));
  auto geometry=anatomyLandmarks(p);for(auto& m:marks)m.point=geometry.at(m.name);
 }
 int n=int(marks.size()),dim=n+3;if(n<4||n>24)throw std::runtime_error("reference needs 4–24 landmarks");
 std::vector<std::vector<double>> a(dim,std::vector<double>(dim+2,0));
 for(int i=0;i<n;i++){
  auto uv=projectLandmark(marks[i].point,p);p.warpPoints[i]={uv.x,uv.y,0,0};
  for(int j=0;j<n;j++){auto q=projectLandmark(marks[j].point,p);auto d=uv-q;a[i][j]=tps(simd_dot(d,d));}
  a[i][n]=a[n][i]=1;a[i][n+1]=a[n+1][i]=uv.x;a[i][n+2]=a[n+2][i]=uv.y;
  a[i][dim]=marks[i].target.x;a[i][dim+1]=marks[i].target.y;
 }
 for(int c=0;c<dim;c++){int pivot=c;for(int r=c+1;r<dim;r++)if(std::abs(a[r][c])>std::abs(a[pivot][c]))pivot=r;
  if(std::abs(a[pivot][c])<1e-12)throw std::runtime_error("degenerate landmark configuration");std::swap(a[c],a[pivot]);double d=a[c][c];for(int j=c;j<dim+2;j++)a[c][j]/=d;
  for(int r=0;r<dim;r++)if(r!=c){double factor=a[r][c];for(int j=c;j<dim+2;j++)a[r][j]-=factor*a[c][j];}}
 for(int i=0;i<n;i++)p.warpWeights[i]={float(a[i][dim]),float(a[i][dim+1]),0,0};
 for(int i=0;i<3;i++)p.warpAffine[i]={float(a[n+i][dim]),float(a[n+i][dim+1]),0,0};
 p.referenceMeta.y=float(n);return marks;
}

inline simd_float2 evaluateCorrespondence(simd_float2 uv,const Params& p){
 auto value=p.warpAffine[0].xy+p.warpAffine[1].xy*uv.x+p.warpAffine[2].xy*uv.y;
 for(int i=0;i<int(p.referenceMeta.y);i++){auto d=uv-p.warpPoints[i].xy;value+=p.warpWeights[i].xy*float(tps(simd_dot(d,d)));}return value;
}
