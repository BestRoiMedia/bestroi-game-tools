#pragma once
#include "FieldAnalysis.hpp"
inline void readSculpt(const std::string& path,Params& p){
 std::ifstream in(path);std::string line;std::getline(in,line);bool affine=line=="forge_implicit_sculpt 2";if(!affine&&line!="forge_implicit_sculpt 1")throw std::runtime_error("invalid sculpt header");
 int n;float strength,scale;if(!(in>>n>>strength>>scale)||!std::isfinite(strength+scale)||n<1||n>64||strength<0||strength>1||scale<.02||scale>1)throw std::runtime_error("invalid sculpt bounds");p.sculptMeta={float(n),strength,scale,0};
 for(int i=0;i<3;i++){p.sculptAffine[i]={0,0,0,0};p.sculptAffine[i][i]=1;if(affine)for(int j=0;j<4;j++){float v;if(!(in>>v)||!std::isfinite(v))throw std::runtime_error("invalid affine sculpt");p.sculptAffine[i][j]=v;}}
 for(int i=0;i<n;i++){std::string name;float x,y,z,r,wx,wy,wz;if(!(in>>name>>x>>y>>z>>r>>wx>>wy>>wz)||!std::isfinite(x+y+z+r+wx+wy+wz)||r<.05||r>2)throw std::runtime_error("invalid sculpt control");p.sculptCenters[i]={x,y,z,r};p.sculptWeights[i]={wx,wy,wz,0};}
 if(in>>line)throw std::runtime_error("extra sculpt tokens");
}
inline void readView(const std::string& path,Params& p){
 std::ifstream in(path);std::string line;std::getline(in,line);float yaw,pitch,x,y,z,span;if(line!="forge_orthographic_view 1"||!(in>>yaw>>pitch>>x>>y>>z>>span)||!std::isfinite(yaw+pitch+x+y+z+span)||span<.1||span>8)throw std::runtime_error("invalid orthographic view");p.camera.x=yaw;p.camera.y=pitch;p.view={x,y,z,span};
}
