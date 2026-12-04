#pragma once

// Embedded Metal source keeps the command-line renderer relocatable.
static constexpr const char* landShader = R"MSL(
#include <metal_stdlib>
using namespace metal;

struct Vertex { packed_float3 pos, normal, color; uint material; };
struct Uniforms {
    float4x4 viewProj, lightProj;
    float4 eye, right, up, forward, sun, gains;
    float4x4 skyProj[3];
    float4 wind; // horizontal unit vector, strength, elapsed seconds
};
struct Surface {
    float4 pos [[position]];
    float3 world, normal, color;
    uint mat [[flat]];
    float2 uv;
};
struct SkySample { float4 pos [[position]]; float2 screen; };

// The same deformation drives the visible blade and its directional shadow.
Vertex windPose(Vertex p, float height, float4 wind) {
    if (height > 0.f && wind.z > 0.f && wind.w > 0.f) {
        float2 xz = float3(p.pos).xz;
        float along = dot(xz, wind.xy);
        float across = dot(xz, float2(-wind.y, wind.x));
        float front = .9*along + .48*sin(.86*across) - wind.w*(1.5 + wind.z);
        float flexibility = height/(height+.04f);
        float angle = flexibility*wind.z*smoothstep(0.f,.65f,wind.w)*
                      (.48 + .40*sin(front) + .12*sin(2.1*along + across - 4.1*wind.w));
        float tilt = sin(angle), lift = cos(angle);
        p.pos = float3(p.pos) + height*float3(wind.x*tilt, lift-1.f, wind.y*tilt);
        float3 normal = p.normal;
        normal.y = (normal.y - tilt*dot(normal.xz,wind.xy))/lift;
        p.normal = normalize(normal);
    }
    return p;
}

vertex SkySample skyVertex(uint id [[vertex_id]]) {
    float2 p = float2(id == 1 ? 3.0 : -1.0, id == 2 ? 3.0 : -1.0);
    return {float4(p, 1, 1), p};
}
vertex Surface surfaceVertex(const device Vertex *v [[buffer(0)]], constant Uniforms& u [[buffer(1)]],
                             uint id [[vertex_id]]) {
    Vertex p = v[id];
    return {u.viewProj*float4(p.pos,1), p.pos, p.normal, p.color, p.material, float2(0)};
}
vertex Surface windSurfaceVertex(const device Vertex *v [[buffer(0)]], constant Uniforms& u [[buffer(1)]],
                                 const device float *heights [[buffer(2)]], uint id [[vertex_id]]) {
    Vertex p = windPose(v[id], heights[id], u.wind);
    return {u.viewProj*float4(p.pos,1), p.pos, p.normal, p.color, p.material, float2(0)};
}
vertex Surface overlayVertex(const device Vertex *v [[buffer(0)]], constant Uniforms& u [[buffer(1)]],
                             const device float2 *uv [[buffer(2)]], uint id [[vertex_id]]) {
    Vertex p = v[id];
    return {u.viewProj*float4(p.pos,1), p.pos, p.normal, p.color, p.material, uv[id]};
}
vertex Surface shadowVertex(const device Vertex *v [[buffer(0)]], constant Uniforms& u [[buffer(1)]],
                            uint id [[vertex_id]]) {
    Vertex p = v[id];
    return {u.lightProj*float4(p.pos,1), p.pos, p.normal, p.color, p.material, float2(0)};
}
vertex Surface windShadowVertex(const device Vertex *v [[buffer(0)]], constant Uniforms& u [[buffer(1)]],
                                const device float *heights [[buffer(2)]], uint id [[vertex_id]]) {
    Vertex p = windPose(v[id], heights[id], u.wind);
    return {u.lightProj*float4(p.pos,1), p.pos, p.normal, p.color, p.material, float2(0)};
}

float hash21(float2 p) {
    float3 h = fract(float3(p.xyx)*float3(.1031,.1030,.0973));
    h += dot(h,h.yzx+33.33);
    return fract((h.x+h.y)*h.z);
}
float noise2(float2 p) {
    float2 q=floor(p), f=fract(p);
    f=f*f*(3.-2.*f);
    return mix(mix(hash21(q),hash21(q+float2(1,0)),f.x),
               mix(hash21(q+float2(0,1)),hash21(q+1.),f.x),f.y);
}
float bandNoise(float2 p) {
    float band=smoothstep(.17,1.25,max(length(dfdx(p)),length(dfdy(p))));
    return mix(noise2(p),.5,band);
}
float noise3(float3 p) {
    float y=floor(p.y), t=fract(p.y);
    t=t*t*(3.-2.*t);
    float2 offset=float2(37.3,19.9);
    return mix(noise2(p.xz+y*offset),noise2(p.xz+(y+1.)*offset),t);
}
float bandNoise3(float3 p) {
    float band=smoothstep(.24,1.5,max(length(dfdx(p)),length(dfdy(p))));
    return mix(noise3(p),.5,band);
}
float fractal(float2 p) {
    float2x2 turn=float2x2(float2(.84,.54),float2(-.54,.84));
    float sum=.54*noise2(p);
    p=turn*p*2.04+13.7;sum+=.27*noise2(p);
    p=turn*p*2.09+4.1;sum+=.13*noise2(p);
    p=turn*p*2.01+2.3;return sum+.06*noise2(p);
}
float3 skyLinear(float3 ray, float3 sun) {
    float t=pow(saturate(ray.y),.43);
    float3 sky=mix(float3(.69,.79,.91),float3(.10,.27,.64),t);
    float mu=saturate(dot(ray,sun));
    // The warm circumsolar glow is tightly concentrated around the sun.
    sky+=float3(.48,.29,.12)*pow(mu,38.)+float3(1.8,1.04,.34)*pow(mu,475.);
    if(ray.y>0.012){
        // Multiple scales on a horizontal cloud layer as seen along this ray.
        float2 p=ray.xz/(ray.y+.08);
        float wisps=fractal(p*float2(1.4,3.2)+float2(21.3,4.7));
        float streak=fractal(p*float2(.72,7.5)+float2(3.1,1.9)+.78*wisps);
        float cover=smoothstep(.55,.78,wisps*.62+streak*.38)*smoothstep(.015,.24,ray.y);
        float strata=fractal(p*float2(.58,.31)+float2(15.7,-3.2));
        cover*=.18+.45*smoothstep(.26,.68,strata);
        sky=mix(sky,mix(float3(.76,.81,.87),float3(1.16,1.13,1.04),smoothstep(.50,.70,wisps)), cover);
    }
    sky+=float3(1.7,1.40,.95)*smoothstep(.999969,.999991,mu);
    return sky;
}
float3 display(float3 linear) {
    // A gentle shoulder leaves pale plaster, clouds and sunlit grass distinct.
    float3 mapped=linear*(1.+.12*linear)/(1.+.30*linear);
    return saturate(1.055*pow(max(mapped,0.),float3(1./2.4))-.055);
}
fragment float4 skyFragment(SkySample s [[stage_in]],constant Uniforms& u [[buffer(1)]]) {
    float3 ray=normalize(u.forward.xyz+s.screen.x*u.right.xyz*u.right.w+s.screen.y*u.up.xyz*u.up.w);
    return float4(display(skyLinear(ray,u.sun.xyz)),1);
}

float shadowAt(float3 w, float3 n, constant Uniforms& u, depth2d<float> shadow) {
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear, compare_func::less_equal);
    constexpr sampler nearestDepth(coord::normalized,address::clamp_to_edge,filter::nearest);
    float4 ls=u.lightProj*float4(w+n*.015,1);
    float2 uv=float2(ls.x*.5+.5,.5-ls.y*.5);
    if(any(uv<.002)||any(uv>.998)||ls.z<=0||ls.z>=1)return 1;
    // A half-degree sun gives a long branch a softer shadow than a pebble.
    // Convert the actual caster/receiver separation in light depth to metres.
    float texel=1./shadow.get_width();
    float depth=shadow.sample(nearestDepth,uv);
    depth=min(depth,shadow.sample(nearestDepth,uv+float2(1.7,.9)*texel));
    depth=min(depth,shadow.sample(nearestDepth,uv-float2(.8,1.8)*texel));
    float3 depthRow=float3(u.lightProj[0].z,u.lightProj[1].z,u.lightProj[2].z);
    float blockerDistance=max(0.,ls.z-depth)/max(length(depthRow),1e-6);
    float2 projectionScale=.5*float2(length(float3(u.lightProj[0].x,u.lightProj[1].x,u.lightProj[2].x)),
                                     length(float3(u.lightProj[0].y,u.lightProj[1].y,u.lightProj[2].y)));
    float2 penumbra=clamp(blockerDistance*.00465*projectionScale,texel*.52,texel*4.);
    const float2 disk[8]={{-.61,-.49},{.08,-.95},{.76,-.57},{.90,.21},
                           {.45,.76},{-.27,.94},{-.92,.37},{-.08,-.08}};
    float sum=0;
    for(int k=0;k<8;k++)
        sum+=shadow.sample_compare(s,uv+disk[k]*penumbra,ls.z-.00011);
    return sum*.125;
}
float skyAccess(float3 point, float3 normal, constant Uniforms& u, depth2d_array<float> atlas) {
    constexpr sampler compare(coord::normalized,address::clamp_to_edge,filter::linear,compare_func::less_equal);
    const float2 disk[4]={{-.83,-.43},{.47,-.71},{-.27,.88},{.79,.42}};
    float sum=0.;
    for(uint i=0;i<3;i++){
        float4 p=u.skyProj[i]*float4(point+normal*.055,1);
        float2 uv=float2(.5+.5*p.x,.5-.5*p.y);
        if(any(uv<0.)||any(uv>1.)){sum+=1.;continue;}
        float visibility=0.;
        for(uint j=0;j<4;j++)
            visibility+=atlas.sample_compare(compare,uv+disk[j]*2.4/atlas.get_width(),i,p.z-.0003);
        sum+=.25*visibility;
    }
    return sum/3.;
}
float pebble(float2 p,float random) {
    float2 id=floor(p), local=fract(p)-.5;
    float gate=hash21(id+random);
    float2 c=float2(hash21(id+1.3),hash21(id+23.7))*.42-.21;
    float d=length((local-c)*float2(1.25,1.75));
    float radius=mix(.07,.23,hash21(id+8.7));
    float aa=max(.014,fwidth(d));
    return step(.59,gate)*(1.-smoothstep(radius-aa,radius+aa,d))*
           (1.-smoothstep(.16,.64,max(length(dfdx(p)),length(dfdy(p)))));
}
// World-anchored, band-limited photograph crops. Mirroring gives adjacent
// tiles a continuous border; a second scale breaks up the visible repetition.
float3 samplePlane(texture2d_array<float> maps, uint layer, float2 uv, float blend) {
    constexpr sampler materialSampler(coord::normalized,address::mirrored_repeat,filter::linear,
                                      mip_filter::linear,max_anisotropy(4));
    float3 first=maps.sample(materialSampler,uv,layer).rgb;
    float3 second=maps.sample(materialSampler,uv*1.31+float2(.76,2.18),layer).rgb;
    return mix(first,second,blend);
}
float3 materialSample(texture2d_array<float> maps,uint layer,float3 p,float3 n,float4 info){
    float2 scale=info.xy;
    float3 weight=pow(abs(n),float3(5.));
    weight/=max(1e-5,weight.x+weight.y+weight.z);
    float blend=.13+.70*smoothstep(.30,.65,noise3(p*float3(.47,.45,.47)*scale.x));
    float2 groundUV=float2(p.x*.961+p.z*.276,p.z*.961-p.x*.276)*scale;
    if(layer==0u||layer==1u||layer==2u)
        return samplePlane(maps,layer,groundUV,blend);
    float3 color=0.;
    if(weight.x>.001) color+=weight.x*samplePlane(maps,layer,float2(p.z,-p.y)*scale,blend);
    if(weight.y>.001) color+=weight.y*samplePlane(maps,layer,groundUV,blend);
    if(weight.z>.001) color+=weight.z*samplePlane(maps,layer,float2(p.x,-p.y)*scale,blend);
    return color;
}
fragment float4 surfaceFragment(Surface s [[stage_in]], constant Uniforms& u [[buffer(1)]],
                                depth2d<float> shadow [[texture(0)]],texture2d_array<float> maps [[texture(1)]],
                                depth2d_array<float> skyDepth [[texture(2)]],
                                texture2d<float> actorAlbedo [[texture(3)]],
                                constant float4 *swatches [[buffer(2)]]) {
    float3 normal=normalize(s.normal);
    float3 delta=s.world-u.eye.xyz;
    float distance=max(.001,length(delta));
    float3 ray=delta/distance;
    float2 ground=s.world.xz;
    float2 plane=abs(normal.y)>.55?ground:(abs(normal.x)>abs(normal.z)?s.world.zy:s.world.xy);
    float2 fiber=float2(s.world.x*.82+s.world.z*.58,s.world.y);
    float3 albedo=s.color;
    float relief=0;
    if(s.mat==0u){
        float patch=fractal(ground*.17);
        float moss=bandNoise(ground*.75+.62*patch);
        float fiber1=bandNoise(ground*float2(14.,6.)+3.5*moss);
        albedo*=mix(.74,1.15,patch)*mix(.85,1.10,moss)*mix(.84,1.12,fiber1);
        albedo+=float3(.060,.039,-.021)*(moss-.42);
        relief=.012*moss+.004*fiber1;
    }else if(s.mat==1u){
        float broad=fractal(ground*.41);
        float grit=bandNoise(ground*12.+.8*broad);
        float ruts=bandNoise(float2(ground.x+.34*ground.y,ground.y)*float2(4.3,1.2));
        albedo*=mix(.76,1.16,broad)*mix(.73,1.20,grit)*mix(.86,1.07,ruts);
        albedo=mix(albedo,albedo*float3(.71,.77,.84),pebble(ground*6.7,7.)*.72);
        float lightGravel=pebble(ground*13.2+6.8,27.);
        albedo=mix(albedo,mix(albedo,float3(.72,.69,.59),.61),lightGravel);
        float2 chipUV=ground*3.9+37.4;
        float chip=pebble(chipUV,14.);
        float chipValue=hash21(floor(chipUV)+2.6);
        float chipShade=pebble(chipUV+float2(.048,-.037),14.);
        albedo*=1.-.29*chipShade;
        albedo=mix(albedo,mix(float3(.34,.32,.30),float3(.68,.64,.56),chipValue)*(.91+.18*grit),chip);
        float sand=bandNoise(ground*45.+4.*grit);
        albedo*=.82+.32*sand;
        relief=.008*grit+.004*lightGravel+.008*ruts+.012*chip+.002*sand;
    }else if(s.mat==2u){
        albedo*=.83+.32*bandNoise(s.world.xz*6.8+s.world.y);
        albedo*=float3(.94,.98,1.06);
    }else if(s.mat==3u){
        // Folded vertical fibers, cross cracks and patchy pale lichen.
        float3 p=s.world;
        float rough=noise3(p*float3(2.2,.7,2.2));
        p.xz+=float2(.17*rough,.13*noise3(p*float3(2.8,.75,2.8)+3.2));
        float macro=bandNoise3(p*float3(8.4,1.3,8.4));
        float flake=bandNoise3(p*float3(22.,3.8,22.)+float3(1.2*macro,.7*macro,macro));
        float grain=bandNoise3(p*float3(68.,18.,68.)+.95*flake);
        float fissure=1.-smoothstep(.23,.49,.70*flake+.30*macro);
        float plate=smoothstep(.38,.76,flake)*(.37+.63*grain);
        float split=smoothstep(.62,.78,bandNoise3(p*float3(8.,26.,8.)+2.*macro))*(.30+.70*fissure);
        float moss=smoothstep(.51,.72,noise3(p*1.4+3.6)*.56+noise3(p*3.2)*.44);
        albedo=mix(albedo,float3(.49,.47,.40),plate*.86);
        albedo=mix(albedo,float3(.36,.38,.23),moss*(.25+.46*flake));
        albedo*=mix(.80,1.18,macro)*(.71+.64*grain)*(1.-.45*fissure)*(1.-.39*split);
        relief=.017*macro+.009*plate-.012*fissure-.003*split+.0035*grain;
    }else if(s.mat==6u){
        float grain=bandNoise(fiber*float2(26.,1.4)+2.8*noise2(fiber*.94));
        albedo*=.70+.48*grain;
        relief=.006*grain;
    }else if(s.mat==4u){
        float clump=fractal(float2(s.world.x+.4*s.world.z,s.world.y+.24*s.world.z)*1.34);
        float sprig=bandNoise(plane*float2(13.4,6.1));
        albedo*=mix(.79,1.19,clump)*mix(.88,1.10,sprig);
        // Translucent needles receive light from either side of a sprig.
        float needles=bandNoise3(s.world*float3(18.,10.,18.)+.87*clump);
        albedo*=.70+.55*needles;
        relief=.003*sprig+.003*needles;
    }else if(s.mat==5u){
        float chips=fractal(plane*1.72);
        float speckle=bandNoise(plane*16.7);
        albedo*=mix(.72,1.26,chips)*mix(.80,1.14,speckle);
        float lichen=smoothstep(.59,.75,chips)*smoothstep(.20,.90,normal.y);
        albedo=mix(albedo,float3(.44,.46,.32),.30*lichen);
        albedo=mix(albedo,float3(dot(albedo,float3(.27,.62,.11))),.29)*float3(.98,1.,1.04);
        relief=.033*chips+.006*speckle;
    }else if(s.mat==7u){
        albedo*=.87+.25*bandNoise(plane*5.);
    }else if(s.mat==8u){
        float lime=bandNoise(plane*.70),grit=bandNoise(plane*26.);
        albedo*=.91+.095*lime+.035*grit;
        relief=.001*grit;
    }
    if(s.mat<16u && swatches[s.mat].w>0.){
        float4 info=swatches[s.mat];
        float3 sample=materialSample(maps,s.mat,s.world,normal,info);
        float luma=max(.025,dot(sample,float3(.2126,.7152,.0722)));
        float3 host=mix(albedo,s.color,.74);
        float3 tinted=mix(host,dot(host,float3(.2126,.7152,.0722))*sample/luma,.41);
        albedo=tinted*mix(1.,clamp(luma/info.z,.32,2.3),.88);
        float amplitude=(s.mat==3u||s.mat==5u)?.045:(s.mat==1u?.0038:.009);
        relief=.23*relief+amplitude*(luma-info.z)*clamp(1./info.x,.30,1.70);
    }
    float3 sx=dfdx(s.world),sy=dfdy(s.world);
    float3 rx=cross(sy,normal),ry=cross(normal,sx);
    float determinant=dot(sx,rx);
    if(abs(determinant)>1e-12){
        float3 slope=(dfdx(relief)*rx+dfdy(relief)*ry)/determinant;
        normal=normalize(normal-slope/(1.+.65*length(slope)));
    }
    bool thin=s.mat==2u||s.mat==4u||s.mat==9u;
    float3 face=thin&&dot(normal,-ray)<0.?-normal:normal;
    float sunDot=dot(face,u.sun.xyz);
    float diffuse=max(sunDot,0.);
    float visible=shadowAt(s.world,normalize(s.normal),u,shadow);
    float access=skyAccess(s.world,normalize(s.normal),u,skyDepth);
    float skyFace=.5+.5*face.y;
    float3 skylight=float3(.29,.36,.50)*(.25+.75*skyFace)*(.28+.72*access);
    float3 bounce=float3(.14,.095,.055)*(.30+.70*(1.-skyFace))*(.44+.56*access);
    float3 fill=skylight*u.gains.y+bounce*u.gains.z;
    float3 base=pow(max(albedo,0.),float3(2.2));
    if(s.mat==10u){
        constexpr sampler actorSampler(address::repeat,filter::linear,mip_filter::linear,max_anisotropy(4));
        base*=actorAlbedo.sample(actorSampler,s.uv).rgb;
    }
    float3 sunlight=float3(3.1,2.58,1.93)*u.gains.x;
    float3 lit=base*(fill+diffuse*visible*sunlight);
    if(thin){
        // Negative incidence lights the far face. Direct transmission keeps the
        // edge of backlit grasses amber while an occluding branch still blocks it.
        float transmission=s.mat==4u?.24:(s.mat==9u?.63:.74);
        float back=max(-sunDot,0.)+.15;
        lit+=base*sunlight*float3(1.10,.98,.58)*transmission*back*visible;
    }
    if(s.mat==5u||s.mat==7u){
        // Rough ceramic rolls pick up the bright sky reflected across the roof,
        // even on a roof plane facing away from the sun. Stone has a wider lobe.
        float rough=s.mat==7u?.38:.71, nv=max(.02,dot(face,-ray)),nl=max(0.,sunDot);
        float3 reflected=reflect(ray,face);
        float fresnel=.043+.957*pow(1.-nv,5.);
        float3 environment=mix(float3(.12,.106,.080),float3(.57,.66,.79),
                               smoothstep(-rough,.30+rough,reflected.y));
        float horizon=mix(.24,1.,access);
        lit+=environment*fresnel*(1.-.55*rough)*horizon;
        float3 halfVector=normalize(u.sun.xyz-ray);
        float nh=saturate(dot(face,halfVector)), vh=saturate(dot(-ray,halfVector));
        float alpha2=rough*rough*rough*rough, nh2=nh*nh;
        float denom=nh2*(alpha2-1.)+1.;
        float dist=alpha2/(3.14159*denom*denom);
        float k=.5*rough*rough;
        float vSmith=.25/((nv*(1.-k)+k)*(nl*(1.-k)+k));
        float fSun=.043+.957*pow(1.-vh,5.);
        lit+=sunlight*(dist*vSmith*fSun*nl)*visible;
    }
    float fog=1.-exp(-pow(max(0.,distance-16.)*.0060,1.40));
    float3 air=mix(float3(.30,.43,.60),float3(.78,.77,.67),.38*pow(saturate(dot(ray,u.sun.xyz)),7.));
    // Forward scattering uses visibility along this camera ray. Needles can
    // interrupt it, so light shafts stay attached to their actual casters.
    float mu=saturate(dot(ray,u.sun.xyz)), aureole=pow(mu,110.);
    if(aureole>.025){
        float lengthM=min(distance,38.), clear=0.;
        for(uint i=0;i<4;i++)
            clear+=shadowAt(u.eye.xyz+ray*(lengthM*(i+.5)/4.),float3(0),u,shadow);
        lit+=float3(.44,.26,.086)*u.gains.x*aureole*clear*.25*(1.-exp(-lengthM*.045));
    }
    return float4(display(mix(lit,air,fog)),1);
}
)MSL";
