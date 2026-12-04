#pragma once
#include "FieldAnalysis.hpp"
struct ProbeRay {simd_float4 origin,direction;};
struct ProbeHit {simd_float4 point,normal;};
inline void runFieldProbes(const std::string& file,const std::string& output,const Params& p,id<MTLLibrary> lib,id<MTLDevice> device,id<MTLCommandQueue> queue){
 std::ifstream in(file);std::string line;std::getline(in,line);if(line!="forge_field_probes 1")throw std::runtime_error("invalid probe file");std::vector<std::string> names;std::vector<ProbeRay> rays;std::string name;float x,y,z,dx,dy,dz;
 while(in>>name>>x>>y>>z>>dx>>dy>>dz){if(!std::isfinite(x+y+z+dx+dy+dz)||dx*dx+dy*dy+dz*dz<.1)throw std::runtime_error("invalid probe ray");names.push_back(name);rays.push_back({{x,y,z,0},{dx,dy,dz,0}});}if(rays.empty()||rays.size()>128)throw std::runtime_error("invalid probe count");
 NSError* error=nil;auto pipe=[device newComputePipelineStateWithFunction:[lib newFunctionWithName:@"probeField"] error:&error];if(!pipe)throw std::runtime_error(error.localizedDescription.UTF8String);
 auto rb=[device newBufferWithBytes:rays.data() length:rays.size()*sizeof(ProbeRay) options:MTLResourceStorageModeShared];auto hb=[device newBufferWithLength:rays.size()*sizeof(ProbeHit) options:MTLResourceStorageModeShared];auto pb=[device newBufferWithBytes:&p length:sizeof(p) options:MTLResourceStorageModeShared];
 auto cmd=[queue commandBuffer];auto enc=[cmd computeCommandEncoder];[enc setComputePipelineState:pipe];[enc setBuffer:rb offset:0 atIndex:0];[enc setBuffer:hb offset:0 atIndex:1];[enc setBuffer:pb offset:0 atIndex:2];[enc dispatchThreads:MTLSizeMake(rays.size(),1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];[enc endEncoding];[cmd commit];[cmd waitUntilCompleted];if(cmd.status==MTLCommandBufferStatusError)throw std::runtime_error("probe GPU dispatch failed");
 auto hits=static_cast<const ProbeHit*>(hb.contents);std::ofstream out(output+".fpoints");out<<"forge_field_points 1\n";for(size_t i=0;i<rays.size();i++)out<<names[i]<<" "<<hits[i].point.x<<" "<<hits[i].point.y<<" "<<hits[i].point.z<<" "<<hits[i].normal.x<<" "<<hits[i].normal.y<<" "<<hits[i].normal.z<<" "<<hits[i].point.w<<"\n";
}
