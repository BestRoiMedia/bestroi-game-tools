#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#include <simd/simd.h>
#include <nlohmann/json.hpp>
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
using J=nlohmann::json;using V=simd_double3;namespace fs=std::filesystem;
static CGImageRef load(const std::string& path){auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)path.data(),path.size(),false);auto src=CGImageSourceCreateWithURL(url,nullptr);CFRelease(url);if(!src)throw std::runtime_error("cannot load "+path);auto img=CGImageSourceCreateImageAtIndex(src,0,nullptr);CFRelease(src);if(!img)throw std::runtime_error("cannot decode "+path);return img;}
static void save(CGImageRef img,const std::string& path){auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)path.data(),path.size(),false);auto dst=CGImageDestinationCreateWithURL(url,CFSTR("public.png"),1,nullptr);CFRelease(url);CGImageDestinationAddImage(dst,img,nullptr);if(!CGImageDestinationFinalize(dst))throw std::runtime_error("image write failed");CFRelease(dst);}
#include "AtlasReview.hpp"
struct View{std::string id,path;double yaw,pitch,s,ox,oy;bool fixed;int w,h;V right,up;void axes(){right={-cos(yaw),0,-sin(yaw)};up={-sin(yaw)*sin(pitch),cos(pitch),cos(yaw)*sin(pitch)};}};
struct Observation{int view;std::string name;double u,v,weight;};
struct Source{V p,n;bool found;};
static std::vector<double> solve(std::vector<std::vector<double>> a,std::vector<double> b){int n=int(b.size());for(int c=0;c<n;c++){int pivot=c;for(int r=c+1;r<n;r++)if(std::abs(a[r][c])>std::abs(a[pivot][c]))pivot=r;if(std::abs(a[pivot][c])<1e-12)throw std::runtime_error("singular anatomy constraints");std::swap(a[c],a[pivot]);std::swap(b[c],b[pivot]);double d=a[c][c];for(int j=c;j<n;j++)a[c][j]/=d;b[c]/=d;for(int r=0;r<n;r++)if(r!=c){double f=a[r][c];for(int j=c;j<n;j++)a[r][j]-=f*a[c][j];b[r]-=f*b[c];}}return b;}
static double fitView(View& v,const std::vector<Observation>& obs,const std::map<std::string,V>& points){double ma=0,mb=0,mu=0,mv=0,w=0;for(auto& o:obs){auto p=points.at(o.name);ma+=simd_dot(p,v.right)*o.weight;mb-=simd_dot(p,v.up)*o.weight;mu+=o.u*o.weight;mv+=o.v*o.weight;w+=o.weight;}if(w<2)throw std::runtime_error("view lacks calibration landmarks: "+v.id);ma/=w;mb/=w;mu/=w;mv/=w;double num=0,den=0;for(auto& o:obs){auto p=points.at(o.name);double a=simd_dot(p,v.right)-ma,b=-simd_dot(p,v.up)-mb;num+=o.weight*(a*(o.u-mu)+b*(o.v-mv));den+=o.weight*(a*a+b*b);}v.s=num/std::max(1e-9,den);v.ox=mu-v.s*ma;v.oy=mv-v.s*mb;double error=0;for(auto& o:obs){auto p=points.at(o.name);double du=v.s*simd_dot(p,v.right)+v.ox-o.u,dv=-v.s*simd_dot(p,v.up)+v.oy-o.v;error+=o.weight*(du*du+dv*dv);}return error/w;}
int main(int argc,char** argv){try{
 if((argc==6||argc==8)&&std::string(argv[1])=="review")return atlasReview(argv[2],argv[3],argv[4],argv[5],argc==8?argv[6]:"8-VIEW LANDMARK FIT",argc==8?argv[7]:"DEPTH CANDIDATE");
 if(argc>=4&&std::string(argv[1])=="crop"){auto img=load(argv[2]);int w=int(CGImageGetWidth(img)),h=int(CGImageGetHeight(img));fs::create_directories(argv[3]);const char* names[]={"eyes","nose-lips","mouth-jaw","ear"};std::vector<double> cuts={0,.25,.5,.75,1};if(argc==5){std::string spec=argv[4];std::replace(spec.begin(),spec.end(),':',' ');std::istringstream values(spec);for(double& value:cuts)if(!(values>>value))throw std::runtime_error("invalid panel boundaries");}for(int i=0;i<4;i++){auto part=CGImageCreateWithImageInRect(img,CGRectMake(int(cuts[i]*w)+4,4,int((cuts[i+1]-cuts[i])*w)-8,h-8));save(part,(fs::path(argv[3])/(std::string(names[i])+".png")).string());CGImageRelease(part);}CGImageRelease(img);return 0;}
 if(argc!=4)throw std::runtime_error("forge_atlas_fit OBSERVATIONS SOURCE.fpoints OUT_DIRECTORY (or crop SHEET DIR)");
 fs::path out=argv[3];fs::create_directories(out);std::map<std::string,Source> sources;std::ifstream source(argv[2]);std::string line;std::getline(source,line);if(line!="forge_field_points 1")throw std::runtime_error("invalid source probes");std::string name;double x,y,z,nx,ny,nz,found;while(source>>name>>x>>y>>z>>nx>>ny>>nz>>found)sources[name]={{x,y,z},{nx,ny,nz},found>.5};
 std::ifstream in(argv[1]);std::getline(in,line);if(line!="forge_anatomy_observations 1")throw std::runtime_error("invalid observation file");std::vector<View> views;std::map<std::string,int> ids;std::vector<Observation> obs;J provenance=J::array();
 while(std::getline(in,line)){line=line.substr(0,line.find('#'));std::istringstream row(line);std::string kind;if(!(row>>kind))continue;
  if(kind=="view"){View v;std::string mode;double a,b,c;row>>v.id>>v.path>>v.yaw>>v.pitch>>mode>>a>>b>>c;if(!row||ids.contains(v.id))throw std::runtime_error("invalid view declaration");auto img=load(v.path);v.w=int(CGImageGetWidth(img));v.h=int(CGImageGetHeight(img));CGImageRelease(img);v.yaw*=M_PI/180;v.pitch*=M_PI/180;v.fixed=mode=="fixed";v.axes();if(v.fixed){v.s=v.h*(b-a)/1.78;v.oy=v.h*a+v.s*.96;v.ox=v.w*c-(v.id=="side"?v.s*.08:0);}else{v.s=1;v.ox=v.oy=0;}ids[v.id]=int(views.size());views.push_back(v);provenance.push_back({{"id",v.id},{"path",v.path},{"width",v.w},{"height",v.h}});
  }else if(kind=="pin"){std::string id;double u,v,w;row>>id>>name>>u>>v>>w;if(!row||!ids.contains(id)||!sources.contains(name)||u<0||u>1||v<0||v>1||w<=0)throw std::runtime_error("invalid observation: "+name);int i=ids.at(id);obs.push_back({i,name,u*views[i].w,v*views[i].h,w});}else throw std::runtime_error("unknown observation directive");
 }
 if(views.size()<8||views.size()>32)throw std::runtime_error("eight to 32 reference panels required");for(auto required:{"front","side","three-quarter","under-chin","eyes","nose-lips","mouth-jaw","ear"})if(!ids.contains(required))throw std::runtime_error(std::string("missing required reference: ")+required);for(int i=0;i<int(views.size());i++){int count=0;for(auto& o:obs)count+=o.view==i;if(count<3)throw std::runtime_error("reference not constrained: "+views[i].id);}
 std::map<std::string,V> points;for(auto& [key,s]:sources)points[key]=s.p;
 auto triangulate=[&](bool fixedOnly){for(auto& [key,p]:points){std::vector<std::vector<double>> A(3,std::vector<double>(3));std::vector<double> b(3);double prior=.008;for(int i=0;i<3;i++){A[i][i]=prior;b[i]=prior*sources.at(key).p[i];}for(auto& o:obs)if(o.name==key&&(!fixedOnly||views[o.view].fixed)){auto& v=views[o.view];if(v.s<1)continue;V axes[2]={v.right,v.up};double rhs[2]={(o.u-v.ox)/v.s,(v.oy-o.v)/v.s};double weight=o.weight*(fixedOnly?1:std::clamp(v.s/280.,.5,3.));for(int r=0;r<2;r++)for(int i=0;i<3;i++){b[i]+=weight*axes[r][i]*rhs[r];for(int j=0;j<3;j++)A[i][j]+=weight*axes[r][i]*axes[r][j];}}auto q=solve(A,b);p={q[0],q[1],q[2]};}};
 triangulate(true);
 // Unseen bilateral depth begins as an explicit symmetry prior, then other views constrain it.
 for(auto pair:{std::pair{"eye_left","eye_right"},std::pair{"brow_left","brow_right"},std::pair{"cheek_left","cheek_right"},std::pair{"jaw_left","jaw_right"}})if(points.contains(pair.first)&&points.contains(pair.second))points[pair.first].z=points[pair.second].z;
 for(int round=0;round<4;round++){
  for(int i=0;i<int(views.size());i++)if(!views[i].fixed){std::vector<Observation> pins;for(auto& o:obs)if(o.view==i)pins.push_back(o);View best=views[i];double bestError=1e30;double yaw=views[i].yaw,pitch=views[i].pitch;for(int a=-2;a<=2;a++)for(int b=-2;b<=2;b++){View candidate=views[i];candidate.yaw=yaw+a*.025;candidate.pitch=pitch+b*.025;candidate.axes();double e=fitView(candidate,pins,points);if(e<bestError&&candidate.s>20){bestError=e;best=candidate;}}views[i]=best;}
  triangulate(false);
 }
 bool rearPresent=ids.contains("back")&&cos(views[ids.at("back")].yaw)<-.866&&std::abs(views[ids.at("back")].pitch)<M_PI/4;J coverage={{"rear_reference_present",rearPresent},{"reference_count",views.size()},{"status",rearPresent?"front_side_rear_references_present":"rear_missing"},{"note","Coverage does not prove likeness or consistency. Additional angles may still be needed."}};J report={{"coverage",coverage},{"schema","forge.anatomy-atlas/1"},{"annotation_source","AI annotated measurements; no automatic feature detector"},{"mesh_generation",false},{"references",provenance},{"views",J::array()},{"points",J::array()}};
 std::vector<std::string> keys;for(auto& [key,s]:sources){int seen=0;for(auto& o:obs)if(o.name==key)seen++;if(seen&&s.found)keys.push_back(key);}if(keys.size()>64)throw std::runtime_error("too many sculpt controls");
 std::ofstream controls(out/"controls.tsv");for(auto& key:keys){auto p=points.at(key),s=sources.at(key).p;std::set<int> seen;for(auto& o:obs)if(o.name==key)seen.insert(o.view);report["points"].push_back({{"name",key},{"source",{double(s.x),double(s.y),double(s.z)}},{"target",{double(p.x),double(p.y),double(p.z)}},{"view_count",seen.size()},{"depth_uncertain",seen.size()<2}});controls<<key<<" "<<p.x<<" "<<p.y<<" "<<p.z<<"\n";}
 // Gaussian RBF inverse deformation: each target surface sample maps back to its probed source.
 // Fit overall proportions first; local fields only explain the remaining residual.
 int n=int(keys.size());std::vector<double> radii(n);
 std::vector<std::vector<double>> affineA(4,std::vector<double>(4));std::vector<double> affineB[3];for(auto& b:affineB)b.assign(4,0);
 for(auto& key:keys){auto t=points.at(key),s=sources.at(key).p;double v[4]={t.x,t.y,t.z,1};for(int i=0;i<4;i++){for(int j=0;j<4;j++)affineA[i][j]+=v[i]*v[j];for(int axis=0;axis<3;axis++)affineB[axis][i]+=v[i]*s[axis];}}
 for(int i=0;i<4;i++){affineA[i][i]+=.015;for(int axis=0;axis<3;axis++)if(i==axis)affineB[axis][i]+=.015;}
 std::vector<double> affine[3];for(int axis=0;axis<3;axis++)affine[axis]=solve(affineA,affineB[axis]);
 auto affinePoint=[&](V t){return V{affine[0][0]*t.x+affine[0][1]*t.y+affine[0][2]*t.z+affine[0][3],affine[1][0]*t.x+affine[1][1]*t.y+affine[1][2]*t.z+affine[1][3],affine[2][0]*t.x+affine[2][1]*t.y+affine[2][2]*t.z+affine[2][3]};};
 std::vector<std::vector<double>> A(n,std::vector<double>(n));for(int i=0;i<n;i++){auto& key=keys[i];radii[i]=key.starts_with("ear")?.32:key.starts_with("eye")||key.starts_with("lid")||key.starts_with("canthus")?.32:key.starts_with("jaw")||key=="chin"||key=="under_chin"?.55:key=="scalp_top"||key=="forehead"||key=="occiput"?.75:.45;}
 for(int i=0;i<n;i++)for(int j=0;j<n;j++){V d=points.at(keys[i])-points.at(keys[j]);A[i][j]=exp(-simd_dot(d,d)/(radii[j]*radii[j]));if(i==j)A[i][j]+=.12;}
 std::vector<double> weights[3];for(int axis=0;axis<3;axis++){std::vector<double>b(n);for(int i=0;i<n;i++)b[i]=sources.at(keys[i]).p[axis]-affinePoint(points.at(keys[i]))[axis];weights[axis]=solve(A,b);}
 // Sample the inverse deformation Jacobian and back off local corrections if they fold.
 double strength=1,minDet=0;
 for(int attempt=0;attempt<12;attempt++){
  minDet=1e30;for(int xi=0;xi<11;xi++)for(int yi=0;yi<15;yi++)for(int zi=0;zi<12;zi++){
   V q={-.85+xi*.17,-1.2+yi*.16,-1.4+zi*.20};simd_double3x3 J;
   for(int c=0;c<3;c++)J.columns[c]={affine[0][c],affine[1][c],affine[2][c]};
   for(int i=0;i<n;i++){auto d=q-points.at(keys[i]);double rr=radii[i]*radii[i],g=exp(-simd_dot(d,d)/rr);V w={weights[0][i],weights[1][i],weights[2][i]};for(int c=0;c<3;c++)J.columns[c]+=w*(-2*d[c]*g/rr*strength);}
   minDet=std::min(minDet,simd_determinant(J));
  }
  if(minDet>.18)break;strength*=.7;
 }
 report["deformation"]={{"local_strength",strength},{"minimum_sampled_jacobian_determinant",minDet},{"note","sampled validity test, not a global mathematical guarantee"}};
 std::ofstream sculpt(out/"head.fsculpt");sculpt<<std::setprecision(10)<<"forge_implicit_sculpt 2\n"<<n<<" "<<strength<<" .20\n";for(int axis=0;axis<3;axis++){for(double value:affine[axis])sculpt<<value<<" ";sculpt<<"\n";}for(int i=0;i<n;i++){auto p=points.at(keys[i]);sculpt<<keys[i]<<" "<<p.x<<" "<<p.y<<" "<<p.z<<" "<<radii[i]<<" "<<weights[0][i]<<" "<<weights[1][i]<<" "<<weights[2][i]<<"\n";}
 for(int i=0;i<int(views.size());i++){auto& v=views[i];double sum=0;int count=0;J residuals=J::array();for(auto& o:obs)if(o.view==i){auto p=points.at(o.name);double u=v.s*simd_dot(p,v.right)+v.ox,y=-v.s*simd_dot(p,v.up)+v.oy;double e=hypot(u-o.u,y-o.v);sum+=e*e;count++;residuals.push_back({{"name",o.name},{"observed_px",{o.u,o.v}},{"projected_px",{u,y}},{"error_px",e}});}double rms=sqrt(sum/std::max(1,count));report["views"].push_back({{"id",v.id},{"pin_count",count},{"rms_pixels",rms},{"residuals",residuals}});double cu=(v.w*.5-v.ox)/v.s,cv=(v.oy-v.h*.5)/v.s;V center=v.right*cu+v.up*cv;std::ofstream view(out/(v.id+".fview"));view<<std::setprecision(10)<<"forge_orthographic_view 1\n"<<v.yaw<<" "<<v.pitch<<" "<<center.x<<" "<<center.y<<" "<<center.z<<" "<<v.h/v.s<<"\n";}
 std::ofstream(out/"atlas-report.json")<<report.dump(2)<<"\n";std::cout<<"used "<<views.size()<<" views, "<<obs.size()<<" observations, "<<keys.size()<<" surface controls\n";return 0;
 }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}}
