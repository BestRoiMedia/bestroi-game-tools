#include <metal_stdlib>
using namespace metal;
struct Params {uint width,height,samples,frame;float4 shape;float4 skinAge;float4 hair;float4 background;float4 camera;float4 animation;float4 anatomy;float4 sculpt;float4 referenceCamera;float4 referenceMeta;float4 warpPoints[24];float4 warpWeights[24];float4 warpAffine[3];float4 profileMeta;float4 features;float4 headRows[128];float4 view;float4 sculptMeta;float4 sculptAffine[3];float4 sculptCenters[64];float4 sculptWeights[64];};
struct Hit {float d;int m;};
float ell(float3 p,float3 r){float k0=length(p/r),k1=length(p/(r*r));return k0*(k0-1)/max(k1,1e-5f);}
float capsule(float3 p,float3 a,float3 b,float r){float3 d=b-a;return length(p-a-d*clamp(dot(p-a,d)/dot(d,d),0.f,1.f))-r;}
float smin(float a,float b,float k){float h=max(k-abs(a-b),0.f)/k;return min(a,b)-h*h*k*.25;}
float hash(float3 p){p=fract(p*.1031);p+=dot(p,p.yzx+33.33);return fract((p.x+p.y)*p.z);}
float noise(float3 p){float3 i=floor(p),f=fract(p);f=f*f*(3-2*f);return mix(mix(mix(hash(i),hash(i+float3(1,0,0)),f.x),mix(hash(i+float3(0,1,0)),hash(i+float3(1,1,0)),f.x),f.y),mix(mix(hash(i+float3(0,0,1)),hash(i+float3(1,0,1)),f.x),mix(hash(i+float3(0,1,1)),hash(i+1),f.x),f.y),f.z);}
float4 headRow(float y,constant Params& u){
 float index=clamp((y-u.profileMeta.y)/(u.profileMeta.z-u.profileMeta.y)*127.f,0.f,127.f);
 int i=min(126,int(index));float t=index-i;
 float4 a=u.headRows[max(0,i-1)],b=u.headRows[i],c=u.headRows[i+1],d=u.headRows[min(127,i+2)];
 return .5*((2*b)+(-a+c)*t+(2*a-5*b+4*c-d)*t*t+(-a+3*b-3*c+d)*t*t*t);
}
float profileField(float3 p,constant Params& u){
 float4 row=headRow(p.y,u);float width=row.x;
 // The frontal silhouette includes pinnae; isolate the cranium before adding ears.
 if(p.y<u.features.x+.13&&p.y>u.features.y-.15){
  float t=clamp((p.y+.55)/.90,0.f,1.f);float cranial=mix(headRow(-.55,u).x,headRow(.35,u).x,t)+.025;width=min(width,cranial);
 }
 float front=row.y+row.w,back=row.z,center=(front+back)*.5,depth=max(.03f,(back-front)*.5);
 float radius=p.y>u.features.z+.10?.14:.235;
 float relief=-row.w*exp(-pow(p.x/radius,2))*smoothstep(center+.1,center-.1,p.z);
 float2 q=float2(p.x/max(.012f,width),(p.z-relief-center)/depth);
 float exponent=2.f+.55*smoothstep(-.65f,-.30f,p.y)*(1-smoothstep(.30f,.65f,p.y));
 float d=(pow(pow(abs(q.x),exponent)+pow(abs(q.y),exponent),1/exponent)-1)*min(width,depth);
 return max(d,max(p.y-u.profileMeta.z,u.profileMeta.y-p.y));
}
float eyeAperture(float3 p,float opening,float spacing){
 float x=(abs(p.x)-spacing)/.142;float tilt=(abs(p.x)-spacing)*.055;
 float y=p.y-.17-tilt;float curve=max(0.f,1-x*x);
 return max((abs(x)-1)*.142,max(y-.033*opening*curve,-.025*opening*curve-y));
}
float skinField(float3 q,constant Params& u){
 float3 p=q;p.x/=u.shape.x;
 if(u.profileMeta.x>0&&u.animation.w>.5){
  float d=profileField(p,u);float3 ep=p;ep.y-=u.features.x-.17;
  float noseZ=headRow(u.features.y,u).y,lipZ=headRow(u.features.z,u).y;
  d=smin(d,ell(p-float3(0,u.features.y+.12,noseZ+.18),float3(.088,.18,.14)),.055);
  d=smin(d,ell(p-float3(0,u.features.y,noseZ+.078),float3(.118,.085,.10)),.045);
  for(int side=-1;side<=1;side+=2){
   d=smin(d,ell(p-float3(side*.105,u.features.y-.024,noseZ+.115),float3(.073,.055,.075)),.035);
   float cheekZ=headRow(u.features.x-.17,u).y;
   d=smin(d,ell(p-float3(side*.33,u.features.x-.17,cheekZ+.18),float3(.22,.21,.19)),.065);
  }
  d=smin(d,ell(p-float3(0,u.features.z+.020,lipZ+.023),float3(.205,.024,.034)),.020);
  d=smin(d,ell(p-float3(0,u.features.z-.020,lipZ+.022),float3(.196,.030,.034)),.020);
  float aperture=eyeAperture(ep,u.shape.w*u.animation.x,u.anatomy.y);
  d=max(d,-max(aperture,abs(p.z-(u.profileMeta.w-.13))-.18));
  d=max(d,-ell(p-float3(0,u.features.z,lipZ),float3(.20,.004,.022)));
  for(int side=-1;side<=1;side+=2){
   float noseZ=headRow(u.features.y,u).y;
   d=max(d,-ell(p-float3(side*.075,u.features.y-.045,noseZ+.026),float3(.028,.018,.037)));
   float earX=min(headRow(-.03,u).x,.69)+.038;float3 e=p-float3(side*earX,-.015,.08);
   float ear=ell(e,float3(.082,.185,.10));ear=max(ear,-ell(e-float3(side*.045,.015,-.035),float3(.055,.110,.062)));
   ear=smin(ear,capsule(e,float3(side*.04,-.06,-.05),float3(side*.05,.06,-.04),.017),.015);d=smin(d,ear,.035);
  }
  return d;
 }
 // A continuous cranial/facial mass rather than separate cartoon cheek bulbs.
 float d=ell(p-float3(0,.20,.10),float3(.65,.76*u.sculpt.x,.60));
 d=smin(d,ell(p-float3(0,-.32,-.01),float3(.52*u.shape.y,.47,.47)),.12);
 d=smin(d,ell(p-float3(0,-.07,-.16),float3(.51,.55,.32)),.10);
 d=smin(d,ell(p-float3(0,-.66,-.19),float3(.32,.17,.28)),.10);
 // Malar plane, shallow brow ridge, masseter and mandibular angle.
 for(int side=-1;side<=1;side+=2){
  d=smin(d,ell(p-float3(side*.36,-.08,-.20),float3(.20,.21,.24)),.12);
  d=smin(d,ell(p-float3(side*.22,u.sculpt.z,-.30),float3(.21,.030,.060)),.10);
  d=smin(d,ell(p-float3(side*.37,-.42,.025),float3(.16,.24,.27)),.14);
 }
 if(u.profileMeta.x>0)d=mix(d,profileField(p,u),.12);
 float nz=(u.shape.z-1)*.10;
 d=smin(d,ell(p-float3(0,.06,-.48-nz),float3(.085,.20,.105)),.085);
 d=smin(d,ell(p-float3(0,-.115,-.588-nz),float3(.105*u.anatomy.w,.085,.10)),.06);
 d=smin(d,ell(p-float3(0,-.18,-.545-nz),float3(.045,.06,.085)),.035);
 for(int side=-1;side<=1;side+=2){
  d=smin(d,ell(p-float3(side*.092*u.anatomy.w,-.15,-.53-nz),float3(.070,.057,.085)),.045);
  d=max(d,-ell(p-float3(side*.077,-.185,-.58-nz),float3(.029,.019,.039)));
 }
 // Thin lips, philtrum and mouth commissures, blended into the muzzle.
 d=smin(d,ell(p-float3(0,-.32,-.36),float3(.28,.17,.14)),.06);
 float bow=.008*cos(clamp(p.x/.20,-1.f,1.f)*M_PI_F*2);
 d=smin(d,ell(p-float3(0,-.349+bow,u.anatomy.z),float3(.206,.025,.028)),.028);
 d=smin(d,ell(p-float3(0,-.390,u.anatomy.z-.003),float3(.193,.031,.027)),.028);
 d=max(d,-ell(p-float3(0,-.369,u.anatomy.z-.026),float3(.199,.004,.018)));
 // Eyeballs are recessed behind almond apertures; lids belong to the face.
 float opening=u.shape.w*u.animation.x;
 float aperture=eyeAperture(p,opening,u.anatomy.y);
 float cut=max(aperture,abs(p.z+.48)-.16);
 d=max(d,-cut);
 // Upper and lower lid rolls are separate from the ocular aperture.
 for(int side=-1;side<=1;side+=2){
  float x=(p.x-side*u.anatomy.y)/.142;
  if(abs(x)<1){float curve=1-x*x;float tilt=(abs(p.x)-u.anatomy.y)*.055;
   float upper=.17+.033*opening*curve+tilt,lower=.17-.025*opening*curve+tilt;
   float zUpper=u.anatomy.x-.125*sqrt(max(.02f,1-pow(x*.142/.145,2)-pow((upper-.17)/.10,2)));
   float zLower=u.anatomy.x-.125*sqrt(max(.02f,1-pow(x*.142/.145,2)-pow((lower-.17)/.10,2)));
   float taper=sqrt(max(0.f,curve));
   d=smin(d,length(float2(p.y-upper,p.z-zUpper))-.006*taper,.009);
   d=smin(d,length(float2(p.y-lower,p.z-zLower))-.004*taper,.007);
  }
 }
 // Supra-tarsal crease is a shallow field incision, not a torus/goggle.
 float ex=(abs(p.x)-u.anatomy.y)/.15;
 if(abs(ex)<1&&p.z<-.40){
  float creaseY=.17+.054*max(0.f,1-ex*ex)*opening+(abs(p.x)-u.anatomy.y)*.055;
  float crease=length(float2(p.y-creaseY,p.z+.445))-.0018;
  d=max(d,-crease);
 }
 // Ears: attached pinna, shallow concha, antihelix and tragus.
 for(int side=-1;side<=1;side+=2){
  float3 e=p-float3(side*.625,-.015,.055);
  float ear=ell(e,float3(.082,.190,.115));
  ear=max(ear,-ell(e-float3(side*.060,.010,-.005),float3(.064,.125,.075)));
  // Forked antihelix and conchal floor, traced from the ear detail panel.
  ear=smin(ear,capsule(e,float3(side*.045,-.085,-.010),float3(side*.060,.020,.035),.018),.018);
  ear=smin(ear,capsule(e,float3(side*.060,.020,.035),float3(side*.055,.105,.055),.016),.016);
  ear=smin(ear,capsule(e,float3(side*.060,.020,.035),float3(side*.050,.110,-.020),.015),.015);
  ear=smin(ear,ell(e-float3(side*.025,-.155,-.012),float3(.052,.055,.047)),.022);
  ear=smin(ear,ell(e-float3(side*.045,-.030,-.080),float3(.029,.045,.026)),.015);
  ear=smin(ear,ell(e-float3(side*.040,-.100,-.025),float3(.032,.025,.028)),.012);
  ear=max(ear,-ell(e-float3(side*.040,-.025,-.040),float3(.030,.026,.027)));
  d=smin(d,ear,.05);
 }
 return d;
}
float neckField(float3 p,constant Params& u){
 p.x/=u.shape.x;
 if(u.profileMeta.x>0&&u.animation.w>.5)return ell(p-float3(0,-1.43,.14),float3(.95,.35,.44));
 // A tapered continuous neck enters the cranial base. The former isolated
 // ellipsoid left a pinched join and a separate posterior bulb.
 float t=clamp((-p.y-.38)/.99,0.f,1.f);
 float rx=mix(.30f,.39f,t)*u.sculpt.y,rz=mix(.23f,.33f,t),cz=mix(.25f,.16f,t);
 float radial=(length(float2(p.x/rx,(p.z-cz)/rz))-1)*min(rx,rz);
 float d=max(radial,max(p.y+.32f,-1.48f-p.y));
 for(int side=-1;side<=1;side+=2)d=smin(d,capsule(p,float3(side*.24,-.65,.17),float3(side*.11,-1.29,-.10),.045),.065);
 return smin(d,ell(p-float3(0,-1.43,.14),float3(.95,.35,.44)),.16);
}
Hit baseScene(float3 p,constant Params& u){
 float head=skinField(p,u),neck=neckField(p,u);float d=smin(head,neck,.15);int m=neck<head?5:0;
 if(u.profileMeta.x>0&&u.animation.w>.5&&p.y<-.82+.25*smoothstep(-.70f,.08f,p.z))m=5;
 for(int side=-1;side<=1;side+=2){
  bool raw=u.profileMeta.x>0&&u.animation.w>.5;
  float eyeY=raw?u.features.x:.17,eyeZ=raw?u.profileMeta.w+u.anatomy.x+.325:u.anatomy.x;
  float3 eq=p-float3(side*u.anatomy.y*u.shape.x,eyeY,eyeZ);
  float eye=ell(eq,float3(.145,.10,.125));
  float irisRing=length(float2(length(eq.xy)-.046,eq.z+.125))-.0013;
  eye=max(eye,-irisRing);
  eye=max(eye,-ell(eq-float3(0,0,-.126),float3(.016,.016,.006)));
  float3 ep=p;ep.x/=u.shape.x;ep.y-=eyeY-.17;
  eye=max(eye,eyeAperture(ep,u.shape.w*u.animation.x,u.anatomy.y));
  if(eye<d){d=eye;m=1;}
 }
 // Chonmage: shaved frontal scalp, close side/back hair and tied crown knot.
 float3 h=p;h.x/=u.shape.x;
 float cap=ell(h-float3(0,.215,.115),float3(.667,.777,.617));
 float shaved=smin(.435-abs(h.x),-.025-h.z,.075);
 cap=max(cap,shaved);cap=max(cap,-.25-h.y);
 float groom=sin(atan2(h.x,h.z-.11)*260+h.y*11+noise(h*22)*2);cap+=.00030*(groom+.35*noise(h*240));
 cap=max(cap,-ell(h-float3(0,.20,.10),float3(.643,.753*u.sculpt.x,.593)));
 float knot=10;
 for(int strand=0;strand<9;strand++){
  float angle=strand*2.399963;float3 root=float3(cos(angle)*.060,.94,.18+sin(angle)*.055);
  float3 tip=float3(cos(angle)*.075+ .025,1.285+.025*sin(strand*3.1),.22+sin(angle)*.065);
  knot=smin(knot,capsule(h,root,tip,.038),.024);
 }
 float hair=min(cap,knot);
 if(hair<d&&u.hair.w>.5){d=hair;m=2;}
 float band=length(float2(length(float2(h.x,h.z-.18))-.105,h.y-1.01))-.016;if(band<d&&u.hair.w>.5){d=band;m=4;}
 // Matte indigo garment around the base of the neck.
 float robe=ell(p-float3(0,-1.43,.13),float3(1.015,.43,.49));
 robe=max(robe,-ell(p-float3(0,-1.10,.13),float3(.31,.44,.33)));
 if(p.z<.04)robe=max(robe,p.y-(-1.42+1.35*abs(p.x)));
 if(robe<d){d=robe;m=3;}
 return {d,m};
}
float3 inverseSculpt(float3 p,constant Params& u){
 float3 delta=0;for(int i=0;i<int(u.sculptMeta.x);i++){float3 q=(p-u.sculptCenters[i].xyz)/u.sculptCenters[i].w;delta+=u.sculptWeights[i].xyz*exp(-dot(q,q));}if(u.sculptMeta.x<1)return p;float4 point=float4(p,1);return float3(dot(u.sculptAffine[0],point),dot(u.sculptAffine[1],point),dot(u.sculptAffine[2],point))+delta*u.sculptMeta.y;
}
Hit scene(float3 p,constant Params& u){Hit h=baseScene(inverseSculpt(p,u),u);if(u.sculptMeta.x>0)h.d*=u.sculptMeta.z;return h;}
float3 normalAt(float3 p,constant Params& u){float e=.0007;return normalize(float3(scene(p+float3(e,0,0),u).d-scene(p-float3(e,0,0),u).d,scene(p+float3(0,e,0),u).d-scene(p-float3(0,e,0),u).d,scene(p+float3(0,0,e),u).d-scene(p-float3(0,0,e),u).d));}
float shadow(float3 p,float3 l,constant Params& u){float t=.005,res=1;for(int i=0;i<52&&t<4;i++){float field=scene(p+l*t,u).d;float d=field/(u.sculptMeta.x>0?u.sculptMeta.z:1.f);if(d<.0006)return 0;res=min(res,9*d/t);t+=clamp(field*.75,.002f,.18f);}return clamp(res,0.f,1.f);}
float ao(float3 p,float3 n,constant Params& u){float a=0,w=1;for(int i=1;i<=4;i++){float t=.025*i;a+=(t-scene(p+n*t,u).d/(u.sculptMeta.x>0?u.sculptMeta.z:1.f))*w;w*=.6;}return clamp(1-a*3,0.f,1.f);}
float2 referenceUV(float3 point,constant Params& u){
 float4 c=u.referenceCamera;float3 target=float3(0,u.sculpt.w,0);
 float3 eye=target+float3(sin(c.x)*cos(c.y),sin(c.y),-cos(c.x)*cos(c.y))*c.z;
 float3 f=normalize(target-eye),r=normalize(cross(f,float3(0,1,0))),up=cross(r,f),d=point-eye;
 float z=dot(d,f),scale=tan(c.w*.5),aspect=float(u.width)/u.height;
 float2 uv=float2(.5+.5*dot(d,r)/(z*scale*aspect),.5-.5*dot(d,up)/(z*scale));
 float2 mapped=u.warpAffine[0].xy+u.warpAffine[1].xy*uv.x+u.warpAffine[2].xy*uv.y;
 for(int i=0;i<int(u.referenceMeta.y);i++){float2 q=uv-u.warpPoints[i].xy;float r2=dot(q,q);mapped+=u.warpWeights[i].xy*(r2<1e-12?0:r2*log(r2));}
 return mapped;
}
float3 shade(float3 p,float3 n,float3 v,int mat,constant Params& u,texture2d<float> reference){
 float3 base=u.skinAge.rgb;float rough=.63;
 if(mat==0||mat==5){
  float cheeks=exp(-pow((abs(p.x)-.34)/.20,2)-pow((p.y+.12)/.28,2));
  base*=mix(float3(1),float3(1.06,.88,.84),cheeks*.35);
  float lips=exp(-pow(p.x/.22,6)-pow((p.y+.369)/.040,4))*smoothstep(-.52f,-.57f,p.z);
  base=mix(base,float3(.24,.105,.085),lips*.70);
  float pore=noise(p*240);base*=.97+.06*pore;
  // Subtle age lines on brow, lower eyelids and nasolabial areas.
  float lines=0;for(int i=0;i<3;i++)lines+=exp(-pow((p.y-(.50+i*.085+.018*cos(p.x*5)))/.0038,2))*exp(-pow(p.x/.43,6))*smoothstep(-.40f,-.48f,p.z);
  base*=1-lines*u.skinAge.w*.18;
  float stubble=smoothstep(-.25f,-.65f,p.y)*smoothstep(-.25f,-.44f,p.z)*step(.77f,noise(p*340));base*=1-stubble*.23;
  float browY=u.sculpt.z+.018*(abs(p.x)-.24)/.16;float brow=exp(-pow((p.y-browY)/.016,4))*smoothstep(.105f,.15f,abs(p.x))*(1-smoothstep(.37f,.43f,abs(p.x)))*(1-smoothstep(-.34f,-.28f,p.z));base=mix(base,u.hair.rgb,brow*.9);
  float3 micro=float3(noise(p*210+3),noise(p*203+7),noise(p*197+11))-.5;n=normalize(n+micro*.075);
 }else if(mat==1){
  float eyeX=p.x>0?u.anatomy.y:-u.anatomy.y;float2 d=float2((p.x-eyeX*u.shape.x),p.y-.17);
  float iris=length(d);base=float3(.48,.465,.42);rough=.09;
  if(iris<.047){float a=atan2(d.y,d.x);float fibers=.5+.5*sin(a*67+noise(p*180)*3);base=mix(float3(.055,.027,.012),float3(.16,.09,.038),fibers);if(iris>.041)base*=.35;}
  if(iris<.018)base=float3(.003,.004,.005);
 }else if(mat==2){base=u.hair.rgb*(.8+.25*sin(atan2(p.x,p.z-.12)*170+p.y*14));rough=.48;}
 else if(mat==4){base=float3(.026,.027,.028);rough=.66;}
 else {base=float3(.018,.030,.045)*(.84+.16*sin(p.x*640)*sin(p.y*670));rough=.85;}
 if(u.referenceMeta.x>.5&&(mat==0||mat==1||mat==5)&&u.animation.y<.5){
  constexpr sampler rs(filter::linear,mip_filter::linear,address::clamp_to_edge);
  float2 uv=referenceUV(p,u);float3 ref=reference.sample(rs,uv,level(0)).rgb;
  float eyemask=exp(-pow((abs(p.x)/u.shape.x-u.anatomy.y)/.16,6)-pow((p.y-.17)/.055,4));
  if(mat==0&&u.animation.x<.85){float3 closedSkin=reference.sample(rs,uv-float2(0,.035),level(0)).rgb;ref=mix(ref,closedSkin,eyemask*(1-u.animation.x));}
  float3 low=reference.sample(rs,uv,level(5)).rgb;float lum=dot(low,float3(.2126,.7152,.0722));
  // Approximate removal of broad photographic illumination; retain fine albedo detail.
  float3 albedo=ref*mix(1.f,.235/max(.07f,lum),.85f);
  float membership=mat==1?1.f:smoothstep(-.09f,.09f,neckField(p,u)-skinField(p,u));
  float weight=membership*smoothstep(-1.05f,-.72f,p.y)*smoothstep(.05f,.40f,-n.z)*(1-smoothstep(.54f,.67f,abs(p.x)));
  base=mix(base,clamp(albedo,.006f,.65f),weight);
  float2 pixel=1.f/float2(reference.get_width(),reference.get_height());
  float hx=dot(reference.sample(rs,uv+float2(pixel.x,0),level(0)).rgb-reference.sample(rs,uv-float2(pixel.x,0),level(0)).rgb,float3(.3,.59,.11));
  float hy=dot(reference.sample(rs,uv+float2(0,pixel.y),level(0)).rgb-reference.sample(rs,uv-float2(0,pixel.y),level(0)).rgb,float3(.3,.59,.11));
  if(mat==0){n=normalize(n+float3(-hx,hy,0)*weight*1.1);rough=.59;}
 }
 if(u.animation.y>.5&&u.animation.y<1.5){base=float3(.25);rough=.72;}
 float3 color=base*float3(.13,.17,.23)*ao(p,n,u);
 float3 dirs[3]={normalize(float3(-2,3,-5)),normalize(float3(2,.7,-1)),normalize(float3(.7,1.5,2))};
 float3 energies[3]={float3(2.3,2.2,2.05),float3(.45,.55,.70),float3(1.5,1.6,1.7)};
 for(int i=0;i<3;i++){
  float3 l=dirs[i],h=normalize(l+v);float nl=max(0.f,dot(n,l)),nv=max(.01f,dot(n,v)),nh=max(0.f,dot(n,h)),vh=max(0.f,dot(v,h));
  float a=rough*rough,a2=a*a,D=a2/(M_PI_F*pow(nh*nh*(a2-1)+1,2));
  if(mat==2){float3 tangent=normalize(float3(0,1,0)-n*n.y+float3(.001,0,0)),bitangent=cross(n,tangent);float ht=dot(h,tangent),hb=dot(h,bitangent);D=1/(M_PI_F*.18*.55*pow(ht*ht/(.18*.18)+hb*hb/(.55*.55)+nh*nh,2));}
  float k=(rough+1)*(rough+1)/8;float G=nl/(nl*(1-k)+k)*nv/(nv*(1-k)+k);float F=.028+.972*pow(1-vh,5);
  float vis=shadow(p+n*.003,l,u);
  color+=(base/M_PI_F*nl+D*G*F/max(.01f,4*nv))*energies[i]*vis;
  if(mat==0||mat==5){float wrap=max(0.f,(dot(n,l)+.45f)/1.45f);color+=base*float3(.10,.045,.028)*wrap*energies[i]*vis;}
 }
 return color;
}
float3 tone(float3 c){c*=1.05;return pow(clamp((c*(2.51*c+.03))/(c*(2.43*c+.59)+.14),0.f,1.f),float3(1/2.2f));}
kernel void renderHead(texture2d<float,access::write> image [[texture(0)]],constant Params& u [[buffer(0)]],texture2d<float> reference [[texture(1)]],uint2 gid [[thread_position_in_grid]]){
 if(gid.x>=u.width||gid.y>=u.height)return;
 float yaw=u.camera.x,pitch=u.camera.y;float3 target=u.view.w>0?u.view.xyz:float3(0,u.sculpt.w,0);
 float3 eye=target+float3(sin(yaw)*cos(pitch),sin(pitch),-cos(yaw)*cos(pitch))*u.camera.z;
 float3 forward=normalize(target-eye),right=normalize(cross(forward,float3(0,1,0))),up=cross(right,forward);float3 total=0;
 for(uint s=0;s<u.samples;s++){
  float2 jitter=float2(hash(float3(float2(gid),float(s*17+3))),hash(float3(float2(gid),float(s*23+9))));
  float2 uv=(float2(gid)+jitter)/float2(u.width,u.height)*2-1;uv.y=-uv.y;uv.x*=float(u.width)/u.height;
  float3 origin=eye,rd=normalize(forward+(right*uv.x+up*uv.y)*tan(u.camera.w*.5));
  if(u.view.w>0){origin+= (right*uv.x+up*uv.y)*u.view.w*.5;rd=forward;}
  float3 sphere=origin-float3(0,-.3,0);float b=dot(sphere,rd),disc=b*b-dot(sphere,sphere)+4.84;
  float t=disc>0?max(0.f,-b-sqrt(disc)):9;Hit hit;bool found=false;
  for(int j=0;j<1024&&t<9;j++){hit=scene(origin+rd*t,u);if(hit.d<.00016){found=true;break;}t+=max(.00008f,hit.d*.60f);}
  float3 bg=u.background.rgb*(.7+.7*exp(-dot(uv,uv)*.7));
  if(found){float3 p=origin+rd*t,n=normalAt(p,u);if(u.animation.y>1.5&&u.animation.y<2.5)total+=n*.5+.5;else if(u.animation.y>2.5&&u.animation.y<3.5)total+=float3(clamp((8-t)/5,0.f,1.f));else if(u.animation.y>3.5){float3 palette[6]={float3(.75,.45,.30),float3(.4,.8,.9),float3(.12),float3(.2,.25,.5),float3(.3),float3(.15,.55,.9)};total+=palette[clamp(hit.m,0,5)];}else total+=shade(p,n,-rd,hit.m,u,reference);}else total+=bg;
 }
 float3 result=total/float(u.samples);image.write(float4(u.animation.y>1.5?result:tone(result),1),gid);
}
struct ProbeRay {float4 origin,direction;};
struct ProbeHit {float4 point,normal;};
kernel void probeField(const device ProbeRay* rays [[buffer(0)]],device ProbeHit* hits [[buffer(1)]],constant Params& u [[buffer(2)]],uint i [[thread_position_in_grid]]){
 float3 origin=rays[i].origin.xyz,dir=normalize(rays[i].direction.xyz);float t=0;bool found=false;
 for(int step=0;step<1024&&t<6;step++){Hit h=scene(origin+dir*t,u);if(h.d<.00012){found=true;break;}t+=max(.00006f,h.d*.55);}
 float3 point=origin+dir*t;hits[i].point=float4(point,found?1:0);hits[i].normal=float4(found?normalAt(point,u):float3(0),0);
}

// Experimental frontal depth surface over the all-view fitted prior. No color projection or triangulation.
struct DepthCamera {float4 right,up,forward,projection,depth;};
kernel void fuseAtlas(texture3d<float,access::write> volume [[texture(0)]],texture2d_array<float,access::sample> maps [[texture(1)]],constant Params& u [[buffer(0)]],constant DepthCamera* cameras [[buffer(1)]],uint3 gid [[thread_position_in_grid]]){
 if(any(gid>=uint3(volume.get_width(),volume.get_height(),volume.get_depth())))return;
 constexpr sampler smp(coord::normalized,address::clamp_to_edge,filter::linear);
 float3 p=float3(-1.1,-1.35,-1.5)+(float3(gid)+.5)/160.f*float3(2.2,2.7,2.7);
 float prior=scene(p,u).d/max(.02f,u.sculptMeta.x>0?u.sculptMeta.z:1.f);DepthCamera front=cameras[0];float2 fuv=float2(dot(p,front.right.xyz),-dot(p,front.up.xyz))*front.projection.xy+front.projection.zw;float fd=maps.sample(smp,fuv,0).r;float frontField=(-dot(p,front.forward.xyz)-(fd*front.depth.x+front.depth.y))*.55;float faceMask=(1-smoothstep(.40f,.60f,abs(p.x)))*smoothstep(-.90f,-.73f,p.y)*(1-smoothstep(.65f,.95f,p.y))*(1-smoothstep(-.35f,-.12f,p.z));float value=mix(prior,frontField,faceMask);volume.write(float4(value),gid);
}
float volumeField(float3 p,texture3d<float,access::sample> volume){constexpr sampler s(coord::normalized,address::clamp_to_edge,filter::linear);float3 uv=(p-float3(-1.1,-1.35,-1.5))/float3(2.2,2.7,2.7);float edge=max(max(max(-uv.x,uv.x-1),max(-uv.y,uv.y-1)),max(-uv.z,uv.z-1));return volume.sample(s,uv).r+max(0.f,edge)*2.2;}
kernel void renderAtlas(texture2d<float,access::write> image [[texture(0)]],texture3d<float,access::sample> volume [[texture(2)]],constant Params& u [[buffer(0)]],uint2 gid [[thread_position_in_grid]]){
 if(gid.x>=u.width||gid.y>=u.height)return;
 float yaw=u.camera.x,pitch=u.camera.y;float3 right=float3(-cos(yaw),0,-sin(yaw)),up=float3(-sin(yaw)*sin(pitch),cos(pitch),cos(yaw)*sin(pitch)),forward=cross(up,right);
 float2 xy=(float2(gid)+.5)/float2(u.width,u.height)-.5;xy.x*=float(u.width)/u.height;xy.y=-xy.y;float span=u.view.w>0?u.view.w:2.6;float3 target=u.view.w>0?u.view.xyz:float3(0,-.2,0);float3 ro=target-forward*4+right*xy.x*span+up*xy.y*span;
 float3 p;bool hit=false;float t=1.7;for(int k=0;k<1200&&t<6.5;k++){p=ro+forward*t;float d=volumeField(p,volume);if(d<.0012){hit=true;break;}t+=clamp(d*.55,.001f,.07f);}
 float3 color=float3(.065,.075,.09);if(hit){float e=.009;float3 n=normalize(float3(volumeField(p+float3(e,0,0),volume)-volumeField(p-float3(e,0,0),volume),volumeField(p+float3(0,e,0),volume)-volumeField(p-float3(0,e,0),volume),volumeField(p+float3(0,0,e),volume)-volumeField(p-float3(0,0,e),volume)));float3 light=normalize(float3(-.65,1,-1.2));float ao=1;for(int j=1;j<=5;j++){float h=j*.035;ao-=(h-volumeField(p+n*h,volume))*.65;}ao=clamp(ao,.30f,1.f);color=float3(.57,.59,.60)*(.22+.78*max(0.f,dot(n,light)))*ao;float spec=pow(max(0.f,dot(n,normalize(light-forward))),28.f)*.16;color+=spec;color=pow(color,float3(1/2.2f));}image.write(float4(color,1),gid);
}
