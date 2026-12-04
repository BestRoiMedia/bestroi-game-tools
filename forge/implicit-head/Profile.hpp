#pragma once
#include "FieldAnalysis.hpp"
inline void readHeadProfile(const std::string& path,Params& p){
 std::ifstream in(path);std::string header;std::getline(in,header);if(header!="forge_head_profile 1")throw std::runtime_error("invalid head profile header");
 int n;float low,high,eyeZ;if(!(in>>n>>low>>high>>eyeZ)||n!=128||!std::isfinite(low+high+eyeZ)||high<=low)throw std::runtime_error("invalid profile dimensions");
 p.profileMeta={float(n),low,high,eyeZ};for(int i=0;i<4;i++){float value;if(!(in>>value)||!std::isfinite(value))throw std::runtime_error("invalid profile landmark");p.features[i]=value;}
 for(int i=0;i<n;i++){float x,f,b,relief;if(!(in>>x>>f>>b>>relief)||!std::isfinite(x+f+b+relief)||x<=0||b<=f||relief<0)throw std::runtime_error("invalid profile row");p.headRows[i]={x,f,b,relief};}
 std::string extra;if(in>>extra)throw std::runtime_error("extra profile data");
 auto original=p;
 for(int i=0;i<n;i++){
  simd_float4 total={0,0,0,0};float weight=0;
  for(int j=-3;j<=3;j++){float w=std::exp(-float(j*j)/3.f);total+=original.headRows[std::clamp(i+j,0,n-1)]*w;weight+=w;}
  p.headRows[i]=total/weight;
 }
}
