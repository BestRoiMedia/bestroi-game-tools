// Native C++20 authoring utility. This emits a proposed semantic registry;
// it does not implement an anatomy solver or measure the illustrated person.
#include <filesystem>
#include <fstream>
#include <iostream>
#include <set>
#include <regex>
#include <sstream>
#include <string>
#include <vector>
struct Feature {std::string id,family,frame,inputs,tier;};
std::vector<Feature> nodes;
void add(std::string id,std::string family,std::string frame,std::string inputs,std::string tier="hero") {nodes.push_back({id,family,frame,inputs,tier});}
std::vector<std::string> words(const std::string& text){std::istringstream s(text);std::vector<std::string> r;std::string v;while(s>>v)r.push_back(v);return r;}
void group(const std::string& prefix,const std::string& names,const std::string& family,const std::string& frame,const std::string& tier="hero"){
 for(auto& n:words(names))add(prefix+"."+n,family,frame,"measure."+prefix+"."+n,tier);
}
int main(int argc,char** argv){try{std::filesystem::path out=argc>1?argv[1]:".";std::filesystem::create_directories(out);
 // Closed exterior and cavity charts: external skin is one stitched domain,
 // not a smooth union of all the rigid/deformable regions listed below.
 group("skin.head","scalp frontal temporal parietal occipital forehead glabella nasal_bridge nasal_tip columella philtrum upper_lip lower_lip chin under_chin mandibular_border","skin_chart","frame.skull");
 group("cavity.head","oral vestibule pharyngeal_stub","cavity","frame.skull");
 group("surface.oral","palate_hard palate_soft tongue_dorsal tongue_ventral tongue_tip upper_gingiva lower_gingiva inner_upper_lip inner_lower_lip","surface_patch","frame.skull");
 group("skin.trunk","anterior_neck posterior_neck throat suprasternal_notch thorax sternum upper_abdomen lower_abdomen umbilicus lumbar sacral perineal_bridge","skin_chart","frame.pelvis");
 group("skin.variant","breast_envelope areola nipple external_genital_envelope","skin_chart","frame.pelvis","optional_variant");
 group("layer.body","epidermis dermis subcutaneous_adipose superficial_fascia deep_fascia","layer_shell","frame.body");
 group("detail.skin","pores fine_wrinkles expression_creases scars stretch_marks pigmentation roughness vascular_tint","bounded_detail","frame.body","detail");
 group("detail.hair","scalp eyebrows eyelashes facial_body_hair","strand_field","frame.body","detail");
 group("skin.trunk","midline_back iliac_crest waist","skin_chart","frame.pelvis");
 for(std::string s:{"L","R"}){
  std::string b="bone."+s,sk="skin."+s,m="muscle."+s,j="joint."+s;
  group(sk,"brow upper_eyelid lower_eyelid cheek zygomatic nasolabial_fold oral_commissure alar_wing nostril_rim mandibular_angle","skin_chart","frame.skull");
  group("eye."+s,"globe sclera cornea iris pupil lens anterior_chamber vitreous retina choroid","eye_layer","frame."+s+".eye");
  group("eye."+s,"upper_lid lower_lid wet_margin upper_lower_contact","eyelid_band","frame."+s+".eye");
  group("eye."+s,"inner_canthus outer_canthus lacrimal_caruncle punctum","surface_patch","frame."+s+".eye");
  group("ear."+s,"helix antihelix_superior antihelix_inferior concha_cymba concha_cavum tragus antitragus lobule triangular_fossa scapha posterior_attachment","ear_patch","frame."+s+".ear");
  add("cavity."+s+".ear_canal","cavity","frame."+s+".ear","measure.ear_canal");
  add("cavity."+s+".nostril","cavity","frame.skull","measure.nostril");
  group(sk,"lateral_neck clavicular supraclavicular shoulder axilla pectoral lateral_thorax scapular flank groin inguinal_fold gluteal gluteal_fold","skin_chart","frame.pelvis");
  group(sk,"upper_arm_anterior upper_arm_posterior elbow_olecranon elbow_crease forearm_radial forearm_ulnar forearm_volar forearm_dorsal wrist_volar wrist_dorsal palm dorsum thenar hypothenar knuckle_webs","skin_chart","frame."+s+".upper_limb");
  group(sk,"thigh_anterior thigh_lateral thigh_medial thigh_posterior knee_patellar knee_popliteal shin calf_medial calf_lateral ankle_medial ankle_lateral achilles heel_pad foot_dorsum sole_medial_arch sole_lateral_arch forefoot_pad interdigital_webs","skin_chart","frame."+s+".lower_limb");
  for(auto digit:words("thumb index middle ring little")){
   group("skin."+s+".hand."+digit,"dorsal volar tip crease web","skin_chart","frame."+s+".hand."+digit);
   add("nail."+s+".hand."+digit,"nail_plate","frame."+s+".hand."+digit,"anchor."+s+".hand."+digit+".distal_bed");
  }
  for(int digit=1;digit<=5;digit++){
   std::string d=std::to_string(digit);
   group("skin."+s+".toe"+d,"dorsal plantar tip crease web","skin_chart","frame."+s+".toe"+d);
   add("nail."+s+".toe"+d,"nail_plate","frame."+s+".toe"+d,"anchor."+s+".toe"+d+".distal_bed");
  }
  // Standard adult skeletal blueprint; variants are explicit presence flags.
  group(b,"parietal temporal","bone_volume","frame.skull");
  group(b,"maxilla zygomatic nasal lacrimal palatine inferior_nasal_concha","bone_volume","frame.skull");
  group(b,"malleus incus stapes","bone_volume","frame."+s+".ear","internal");
  group(b,"clavicle scapula humerus radius ulna","bone_volume","frame."+s+".upper_limb");
  group(b,"scaphoid lunate triquetrum pisiform trapezium trapezoid capitate hamate","bone_volume","frame."+s+".wrist");
  for(int k=1;k<=5;k++){
   std::string d=std::to_string(k);
   add(b+".metacarpal"+d,"bone_volume","frame."+s+".hand","anchor."+s+".hand.ray"+d);
   add(b+".hand"+d+"_proximal","bone_volume","frame."+s+".hand","anchor."+s+".hand.ray"+d);
   if(k!=1)add(b+".hand"+d+"_middle","bone_volume","frame."+s+".hand","anchor."+s+".hand.ray"+d);
   add(b+".hand"+d+"_distal","bone_volume","frame."+s+".hand","anchor."+s+".hand.ray"+d);
  }
  group(b,"hip femur patella tibia fibula","bone_volume","frame."+s+".lower_limb");
  group(b,"talus calcaneus navicular cuboid cuneiform_medial cuneiform_intermediate cuneiform_lateral","bone_volume","frame."+s+".foot");
  for(int k=1;k<=5;k++){
   std::string d=std::to_string(k);
   add(b+".metatarsal"+d,"bone_volume","frame."+s+".foot","anchor."+s+".foot.ray"+d);
   add(b+".toe"+d+"_proximal","bone_volume","frame."+s+".toe"+d,"anchor."+s+".foot.ray"+d);
   if(k!=1)add(b+".toe"+d+"_middle","bone_volume","frame."+s+".toe"+d,"anchor."+s+".foot.ray"+d);
   add(b+".toe"+d+"_distal","bone_volume","frame."+s+".toe"+d,"anchor."+s+".foot.ray"+d);
  }
  group(j,"temporomandibular sternoclavicular acromioclavicular scapulothoracic glenohumeral humeroulnar humeroradial proximal_radioulnar distal_radioulnar radiocarpal midcarpal sacroiliac hip patellofemoral tibiofemoral proximal_tibiofibular distal_tibiofibular talocrural subtalar midtarsal","joint_constraint","frame."+s);
  for(int k=1;k<=5;k++){
   std::string d=std::to_string(k);
   group(j+".hand"+d,k==1?"CMC MCP IP":"CMC MCP PIP DIP","joint_constraint","frame."+s+".hand");
   group(j+".toe"+d,k==1?"TMT MTP IP":"TMT MTP PIP DIP","joint_constraint","frame."+s+".foot");
  }
  group("cartilage."+s,"costal shoulder_articular elbow_articular wrist_articular hip_articular meniscus_medial meniscus_lateral knee_articular ankle_articular auricular nasal","cartilage_layer","frame."+s,"internal");
  group("ligament."+s,"shoulder_capsule elbow_collateral wrist_capsule ACL PCL MCL LCL patellar_retinacula ankle_deltoid ATFL CFL PTFL plantar_fascia","tension_constraint","frame."+s);
  // Major pose/surface muscles. Each template requires independently bound
  // origin/insertion surface anchors; names alone are not numerical anatomy.
  group(m,"orbicularis_oculi corrugator_supercilii procerus nasalis levator_labii_superioris zygomaticus_major zygomaticus_minor buccinator orbicularis_oris depressor_anguli_oris depressor_labii_inferioris mentalis masseter temporalis pterygoid_medial pterygoid_lateral platysma sternocleidomastoid digastric mylohyoid scalenes splenius_capitis","muscle_bundle","frame.skull");
  group(m,"trapezius_upper trapezius_middle trapezius_lower levator_scapulae rhomboid_major rhomboid_minor serratus_anterior pectoralis_minor pectoralis_major_clavicular pectoralis_major_sternocostal latissimus_dorsi deltoid_anterior deltoid_middle deltoid_posterior supraspinatus infraspinatus teres_minor subscapularis teres_major","muscle_bundle","frame."+s+".shoulder");
  group(m,"biceps_long biceps_short brachialis coracobrachialis triceps_long triceps_lateral triceps_medial anconeus brachioradialis pronator_teres pronator_quadratus supinator flexor_carpi_radialis flexor_carpi_ulnaris palmaris_longus flexor_digitorum_superficialis flexor_digitorum_profundus flexor_pollicis_longus extensor_carpi_radialis_longus extensor_carpi_radialis_brevis extensor_carpi_ulnaris extensor_digitorum extensor_indicis extensor_digiti_minimi abductor_pollicis_longus extensor_pollicis_longus extensor_pollicis_brevis","muscle_bundle","frame."+s+".upper_limb");
  group(m,"abductor_pollicis_brevis flexor_pollicis_brevis opponens_pollicis adductor_pollicis abductor_digiti_minimi flexor_digiti_minimi_brevis opponens_digiti_minimi","muscle_bundle","frame."+s+".hand");
  for(int k=1;k<=4;k++)add(m+".hand_lumbrical"+std::to_string(k),"muscle_bundle","frame."+s+".hand","measure."+m+".hand_lumbrical"+std::to_string(k));
  for(int k=1;k<=4;k++)add(m+".hand_dorsal_interosseous"+std::to_string(k),"muscle_bundle","frame."+s+".hand","measure."+m+".hand_dorsal_interosseous"+std::to_string(k));
  for(int k=1;k<=3;k++)add(m+".hand_palmar_interosseous"+std::to_string(k),"muscle_bundle","frame."+s+".hand","measure."+m+".hand_palmar_interosseous"+std::to_string(k));
  group(m,"rectus_abdominis external_oblique internal_oblique transversus_abdominis erector_spinae multifidus quadratus_lumborum intercostals","muscle_bundle","frame.trunk");
  group(m,"iliacus psoas_major gluteus_maximus gluteus_medius gluteus_minimus tensor_fasciae_latae piriformis obturator_internus obturator_externus gemellus_superior gemellus_inferior quadratus_femoris sartorius rectus_femoris vastus_lateralis vastus_medialis vastus_intermedius pectineus adductor_longus adductor_brevis adductor_magnus gracilis biceps_femoris_long biceps_femoris_short semitendinosus semimembranosus popliteus","muscle_bundle","frame."+s+".lower_limb");
  group(m,"gastrocnemius_medial gastrocnemius_lateral soleus plantaris tibialis_anterior tibialis_posterior fibularis_longus fibularis_brevis fibularis_tertius extensor_digitorum_longus extensor_hallucis_longus flexor_digitorum_longus flexor_hallucis_longus","muscle_bundle","frame."+s+".lower_limb");
  group(m,"abductor_hallucis flexor_digitorum_brevis abductor_digiti_minimi_foot quadratus_plantae flexor_hallucis_brevis adductor_hallucis flexor_digiti_minimi_brevis_foot extensor_digitorum_brevis extensor_hallucis_brevis","muscle_bundle","frame."+s+".foot");
  for(int k=1;k<=4;k++)add(m+".foot_lumbrical"+std::to_string(k),"muscle_bundle","frame."+s+".foot","measure."+m+".foot_lumbrical"+std::to_string(k));
  for(int k=1;k<=4;k++)add(m+".foot_dorsal_interosseous"+std::to_string(k),"muscle_bundle","frame."+s+".foot","measure."+m+".foot_dorsal_interosseous"+std::to_string(k));
  for(int k=1;k<=3;k++)add(m+".foot_plantar_interosseous"+std::to_string(k),"muscle_bundle","frame."+s+".foot","measure."+m+".foot_plantar_interosseous"+std::to_string(k));
  group("tendon."+s,"biceps_distal triceps quadriceps patellar achilles tibialis_anterior tibialis_posterior fibularis_longus fibularis_brevis","routed_tendon","frame."+s);
  for(int k=1;k<=5;k++){
   std::string d=std::to_string(k);
   group("tendon."+s+".hand"+d,"flexor extensor","routed_tendon","frame."+s+".hand");
   group("tendon."+s+".toe"+d,"flexor extensor","routed_tendon","frame."+s+".foot");
  }
  group("route."+s,"carpal_tunnel flexor_retinaculum extensor_retinaculum achilles_sheath digital_pulleys plantar_aponeurosis","routing_surface","frame."+s);
  group("artery."+s,"carotid subclavian axillary brachial radial ulnar palmar_arch femoral popliteal anterior_tibial posterior_tibial fibular dorsalis_pedis plantar_arch","branching_tube","frame."+s,"internal");
  group("vein."+s,"jugular cephalic basilic radial ulnar femoral great_saphenous small_saphenous","branching_tube","frame."+s,"internal");
  group("nerve."+s,"facial trigeminal brachial_plexus radial median ulnar musculocutaneous axillary femoral obturator sciatic tibial common_fibular","branching_tube","frame."+s,"internal");
  group("organ."+s,"lung kidney adrenal salivary_glands eye_lacrimal_gland gonad","organ_volume","frame.body","internal_optional");
 }
 group("bone.mid","frontal occipital sphenoid ethmoid vomer mandible hyoid","bone_volume","frame.skull");
 for(int n=1;n<=7;n++)add("bone.mid.C"+std::to_string(n),"bone_volume","frame.spine","anchor.spine.C"+std::to_string(n));
 for(int n=1;n<=12;n++)add("bone.mid.T"+std::to_string(n),"bone_volume","frame.spine","anchor.spine.T"+std::to_string(n));
 for(int n=1;n<=5;n++)add("bone.mid.L"+std::to_string(n),"bone_volume","frame.spine","anchor.spine.L"+std::to_string(n));
 group("bone.mid","sacrum coccyx sternum","bone_volume","frame.pelvis");
 for(auto s:words("L R"))for(int n=1;n<=12;n++)add("bone."+s+".rib"+std::to_string(n),"bone_volume","frame.thorax","anchor."+s+".rib"+std::to_string(n));
 for(int n=1;n<=23;n++)add("joint.spine.segment"+std::to_string(n),"joint_constraint","frame.spine","anchor.spine.segment"+std::to_string(n));
 group("joint.mid","atlanto_occipital atlanto_axial lumbosacral sacrococcygeal pubic_symphysis sternomanubrial","joint_constraint","frame.spine");
 group("cartilage.mid","intervertebral_discs rib_cartilage laryngeal epiglottis nasal_septum nasal_upper_lateral nasal_lower_lateral","cartilage_layer","frame.body","internal");
 group("muscle.mid","frontalis occipitalis diaphragm pelvic_floor","muscle_bundle","frame.body");
 for(auto jaw:words("upper lower"))for(auto side:words("L R"))for(int n=1;n<=8;n++)add("tooth."+jaw+"."+side+"."+std::to_string(n),"tooth_layer","frame."+jaw+"_jaw","anchor.dental."+jaw+"."+side+"."+std::to_string(n),"optional_variant");
 group("organ.mid","cerebrum cerebellum brainstem spinal_cord thyroid parathyroid larynx trachea esophagus heart pericardium thymus stomach liver gallbladder pancreas spleen small_intestine large_intestine rectum bladder reproductive_tract","organ_volume","frame.body","internal_optional");
 group("artery.mid","aorta pulmonary_trunk","branching_tube","frame.body","internal");
 group("vein.mid","vena_cava_superior vena_cava_inferior portal","branching_tube","frame.body","internal");
 // Agent-visible interfaces use frames + chart coordinates, never floating prop coordinates.
 group("socket.body","crown neck_collar sternum scapular_pair shoulder_pair waist_obi pelvis hip_pair wrist_cuff_pair palm_grip_pair ankle_cuff_pair sole_pair gaze mouth_opening","attachment_socket","frame.body");
 group("garment","kimono_torso kimono_sleeve_L kimono_sleeve_R obi hakama tabi_L tabi_R armor_chest armor_shoulder_L armor_shoulder_R helmet","garment_shell","frame.body","clothing");
 std::set<std::string> ids;size_t bones=0;for(auto& n:nodes){if(!ids.insert(n.id).second)throw std::runtime_error("duplicate feature "+n.id);bones+=n.family=="bone_volume";}
 std::set<std::string> families;std::ifstream catalog(out/"FAMILIES.tsv");std::string row;std::getline(catalog,row);while(std::getline(catalog,row))families.insert(row.substr(0,row.find('\t')));std::regex path(R"([A-Za-z_][A-Za-z0-9_]*(\.([A-Za-z_][A-Za-z0-9_]*|[0-9]+))*)");for(auto& n:nodes){if(!families.contains(n.family))throw std::runtime_error("undefined family "+n.family);for(auto& value:{n.id,n.frame,n.inputs})if(!std::regex_match(value,path))throw std::runtime_error("invalid FANA path "+value);auto p=n.id.find(".L.");if(p!=std::string::npos){auto partner=n.id;partner.replace(p,3,".R.");if(!ids.contains(partner))throw std::runtime_error("missing bilateral partner "+partner);}}
 if(bones!=206)throw std::runtime_error("standard blueprint bone instance count changed: "+std::to_string(bones));
 std::ofstream t(out/"registry.tsv"),f(out/"registry.fana");t<<"id\tfamily\tframe\tinputs\ttier\tevidence\n";f<<"FANA_REGISTRY 0.1;\n";
 for(auto& n:nodes){t<<n.id<<'\t'<<n.family<<'\t'<<n.frame<<'\t'<<n.inputs<<'\t'<<n.tier<<"\tUNBOUND\n";f<<"feature "<<n.id<<" : "<<n.family<<" { frame "<<n.frame<<"; inputs ["<<n.inputs<<"]; tier "<<n.tier<<"; evidence UNBOUND; }\n";}
 std::ofstream(out/"registry-counts.txt")<<"features="<<nodes.size()<<"\nbone_blueprint_instances="<<bones<<"\nmeasurement_bindings=0\nstatus=PROPOSED_UNIMPLEMENTED\n";
 std::cout<<nodes.size()<<" unique features; "<<bones<<" standard bone blueprint instances; all bindings explicitly UNBOUND\n";
 }catch(std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
