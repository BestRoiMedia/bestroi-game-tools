#pragma once
// Native numerical guide only. No reference colors are used by the renderer.
static J guideFrontalDepth(ReferenceVolume& volume,const std::array<double,4>& map,const std::string& path){
 std::ifstream in(path,std::ios::binary);char magic[8];uint32_t w,h;in.read(magic,8);in.read((char*)&w,4);in.read((char*)&h,4);if(!in||std::string(magic,8)!="FDEPTH01"||w<2||h<2||w>4096||h>4096)throw std::runtime_error("invalid native depth guide");std::vector<float> depth(size_t(w)*h);in.read((char*)depth.data(),depth.size()*4);if(!in)throw std::runtime_error("truncated depth guide");for(float d:depth)if(!std::isfinite(d))throw std::runtime_error("nonfinite depth guide");
 auto sample=[&](double u,double v){double x=std::clamp(u,0.,1.)*(w-1),y=std::clamp(v,0.,1.)*(h-1);int ix=std::min(int(x),int(w)-2),iy=std::min(int(y),int(h)-2);double fx=x-ix,fy=y-iy;return (depth[iy*w+ix]*(1-fx)+depth[iy*w+ix+1]*fx)*(1-fy)+(depth[(iy+1)*w+ix]*(1-fx)+depth[(iy+1)*w+ix+1]*fx)*fy;};
 auto smooth=[](double a,double b,double x){x=std::clamp((x-a)/(b-a),0.,1.);return x*x*(3-2*x);};
 std::vector<std::pair<double,double>> pairs;double H=.32;
 for(int yi=0;yi<12;yi++)for(int xi=-5;xi<=5;xi++){
  double x=xi*.011,y=H*(.27+yi*.045);double prevZ=volume.lo.z,prev=volume.sample({x,y,prevZ}).value;
  for(double z=volume.lo.z+.001;z<volume.hi.z;z+=.001){double d=volume.sample({x,y,z}).value;if(d<=0&&prev>0){double root=prevZ+(z-prevZ)*prev/(prev-d);pairs.emplace_back(sample(map[0]*x+map[2],map[1]*y+map[3]),-root);break;}prevZ=z;prev=d;}
 }
 if(pairs.size()<30)throw std::runtime_error("depth guide lacks sufficient surface calibration");
 double a=0,b=0;std::vector<double> weights(pairs.size(),1);
 for(int it=0;it<5;it++){
  double sw=0,sx=0,sy=0,sxx=0,sxy=0;for(size_t i=0;i<pairs.size();i++){auto [x,y]=pairs[i];double w=weights[i];sw+=w;sx+=w*x;sy+=w*y;sxx+=w*x*x;sxy+=w*x*y;}
  a=(sxy-sx*sy/sw)/std::max(1e-9,sxx-sx*sx/sw);b=(sy-a*sx)/sw;
  for(size_t i=0;i<pairs.size();i++)weights[i]=std::min(1.,.008/std::max(1e-8,std::abs(a*pairs[i].first+b-pairs[i].second)));
 }
 double error=0;for(auto [x,y]:pairs)error+=std::pow(a*x+b-y,2);error=std::sqrt(error/pairs.size());if(a<=0||a>2||error>.035)throw std::runtime_error("relative depth calibration rejected");
 std::vector<double> baseline(size_t(volume.nx)*volume.ny,0);std::vector<bool> valid(baseline.size(),false);
 for(int y=0;y<volume.ny;y++)for(int x=0;x<volume.nx;x++)for(int z=1;z<volume.nz;z++){
  size_t i=(size_t(y)*volume.nz+z)*volume.nx+x,j=i-volume.nx;float a=volume.values[j],b=volume.values[i];if(a>0&&b<=0){double t=a/(a-b);baseline[size_t(y)*volume.nx+x]=-(volume.lo.z+(volume.hi.z-volume.lo.z)*(z-1+t)/(volume.nz-1));valid[size_t(y)*volume.nx+x]=true;break;}
 }
 for(int y=0;y<volume.ny;y++)for(int z=0;z<volume.nz;z++)for(int x=0;x<volume.nx;x++){

  Vec3d p={volume.lo.x+(volume.hi.x-volume.lo.x)*x/(volume.nx-1),volume.lo.y+(volume.hi.y-volume.lo.y)*y/(volume.ny-1),volume.lo.z+(volume.hi.z-volume.lo.z)*z/(volume.nz-1)};
  size_t index=size_t(y)*volume.nx+x;if(!valid[index])continue;double near=std::clamp(a*sample(map[0]*p.x+map[2],map[1]*p.y+map[3])+b,baseline[index]-.006,baseline[index]+.006);
  double mask=(1-smooth(.052,.081,std::abs(p.x)))*smooth(.22*H,.31*H,p.y)*(1-smooth(.73*H,.89*H,p.y))*(1-smooth(-.035,.005,p.z));
  size_t i=(size_t(y)*volume.nz+z)*volume.nx+x;double field=(-p.z-near)*.65;
  volume.values[i]=float(volume.values[i]*(1-mask)+field*mask);
 }
 volume.sources.push_back(path);return {{"method","robust affine relative-depth calibration to the current geometric surface"},{"samples",pairs.size()},{"slope",a},{"offset",b},{"rms_m",error},{"note","inferred depth estimate, not measured facial geometry"}};
}
