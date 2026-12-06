// Real Tape wrapper, private worker peak storage and exact LV2 float page codec.
#include "../plugins/tape/lv2/eka_tape.cpp"
#include <cassert>
#include <cstdlib>

static bool rt = false;
static unsigned heap = 0;
extern "C" {
void* __real_malloc(size_t); void* __real_calloc(size_t,size_t); void* __real_realloc(void*,size_t); void __real_free(void*);
void* __wrap_malloc(size_t n) { if(rt) ++heap; return __real_malloc(n); }
void* __wrap_calloc(size_t n,size_t s) { if(rt) ++heap; return __real_calloc(n,s); }
void* __wrap_realloc(void* p,size_t n) { if(rt) ++heap; return __real_realloc(p,n); }
void __wrap_free(void* p) { if(rt) ++heap; __real_free(p); }
}
static std::vector<std::string> uris;
static LV2_URID map_uri(LV2_URID_Map_Handle,const char* u) {
  for(size_t i=0;i<uris.size();++i) if(uris[i]==u) return (LV2_URID)i+1;
  uris.emplace_back(u); return (LV2_URID)uris.size();
}
static LV2_Worker_Status schedule(LV2_Worker_Schedule_Handle,uint32_t,const void*) { return LV2_WORKER_SUCCESS; }
static void request(Plugin* p,int n) {
  alignas(8) uint8_t bytes[128]; LV2_Atom_Forge forge; LV2_Atom_Forge_Frame frame;
  LV2_URID_Map map{nullptr,map_uri}; lv2_atom_forge_init(&forge,&map);
  lv2_atom_forge_set_buffer(&forge,bytes,sizeof bytes);
  lv2_atom_forge_object(&forge,&frame,0,p->u.patch_Set);
  lv2_atom_forge_key(&forge,p->u.patch_property); lv2_atom_forge_urid(&forge,p->peak_page_urid);
  lv2_atom_forge_key(&forge,p->u.patch_value); lv2_atom_forge_float(&forge,(float)n);
  lv2_atom_forge_pop(&forge,&frame);
  rt=true; handle_patch_set(p,reinterpret_cast<LV2_Atom_Object*>(bytes)); rt=false;
}
static void publish(Plugin* p) { rt=true; publish_peaks(p); rt=false; }
static const PeakWave& wave_at(const PeakTrack& t,int w) {
  return w==0?t.sum:w==1?t.dub:w==2?t.rec:t.layer[w-3];
}
int main(int argc,char** argv) {
  LV2_URID_Map map{nullptr,map_uri}; LV2_Worker_Schedule sched{nullptr,schedule};
  Plugin* p=create_plugin(48000,&map,&sched,64); assert(p && p->peaks);
  float outputs[P_COUNT]{};
  for(unsigned i=O_PEAK_A;i<P_COUNT;++i) connect_port(p,i,outputs+i);
  for(int tr=0;tr<6;++tr) {
    auto& t=p->peaks->t[tr]; t.seq=2; t.live=7; t.nlayers=8;
    t.dub_active=1; t.rec_cols=512; t.rec_col_s=.25f;
    for(int w=0;w<11;++w) {
      auto& wave=const_cast<PeakWave&>(wave_at(t,w));
      for(unsigned j=0;j<kPeakCols;++j) { wave.mn[j]=(int8_t)(-((j+w+tr)%128)); wave.mx[j]=(int8_t)((j*3+w+tr)%128); }
    }
    for(int j=0;j<8;++j) t.layer_no[j]=1024+j;
  }
  if(argc>1 && !std::strcmp(argv[1],"--serve")) {
    int n;
    while(std::scanf("%d",&n)==1) {
      if(n==-1) { p->peaks->t[0].live++; } else if(n==-2) { p->peaks->t[0].seq|=1; }
      else if(n==-3) { p->peaks->t[0].seq=(p->peaks->t[0].seq|1)+1; }
      else request(p,n);
      publish(p);
      for(unsigned i=O_PEAK_A;i<P_COUNT;++i) std::printf("%f%c",outputs[i],i+1==P_COUNT?'\n':' ');
      std::fflush(stdout);
    }
    cleanup(p); return 0;
  }
  for(int tr=0;tr<6;++tr) for(int w=0;w<11;++w) {
    uint8_t raw[1050]{};
    for(int page=0;page<7;++page) {
      request(p,(tr<<7)|(w<<3)|page); publish(p);
      assert(outputs[O_PEAK_A]>=0 && outputs[O_PEAK_A]==outputs[O_PEAK_B]);
      assert(outputs[O_PEAK_REQUEST]==((tr<<7)|(w<<3)|page));
      for(int k=0;k<50;++k) {
        uint32_t v=(uint32_t)outputs[O_PEAK_DATA+k]; assert((float)v==outputs[O_PEAK_DATA+k]);
        for(int b=0;b<3;++b) raw[page*150+k*3+b]=(uint8_t)(v>>(b*8));
      }
      if(page==0) { // Frozen pages survive audio/worker updates, then source revision advertises changes.
        const auto first=wave_at(p->peaks->t[tr],w).mn[0];
        (void)first;
      }
    }
    const auto& wave=wave_at(p->peaks->t[tr],w);
    for(unsigned j=0;j<kPeakCols;++j) {
      assert((int)raw[j*2]-128==wave.mn[j]); assert((int)raw[j*2+1]-128==wave.mx[j]);
    }
    if(w>=3) assert(outputs[O_PEAK_LAYER]==1024+w-3);
  }
  request(p,0); publish(p);
  const float rev=outputs[O_PEAK_REV]; const auto original=p->peak_wave.mn[0];
  p->peaks->t[0].sum.mn[0]=-111; p->peaks->t[0].live++;
  request(p,1); publish(p); assert(p->peak_wave.mn[0]==original && outputs[O_PEAK_REV]==rev);
  assert(outputs[O_PEAK_CHANGED]!=rev);
  request(p,0); publish(p); assert(p->peak_wave.mn[0]==-111 && outputs[O_PEAK_REV]!=rev);
  p->peaks->t[0].seq|=1; request(p,0); publish(p); assert(outputs[O_PEAK_A]==-1 && outputs[O_PEAK_B]==-1);
  p->peaks->t[0].seq++; publish(p); assert(outputs[O_PEAK_A]>=0);
  request(p,767); publish(p); assert(outputs[O_PEAK_A]==-1);
  request(p,0); publish(p); assert(outputs[O_PEAK_A]>=0);
  const uint32_t pub_before=p->peak_publication; const float tok_before=outputs[O_PEAK_A];
  publish(p); assert(p->peak_publication==pub_before && outputs[O_PEAK_A]==tok_before); // idle publish does not spam
  auto other=create_plugin(48000,&map,&sched,64); assert(other && other->peaks!=p->peaks);
  assert(other->peaks->t[0].sum.mn[0]==0); publish(other); cleanup(other);
  for(unsigned i=O_PEAK_A;i<P_COUNT;++i) connect_port(p,i,nullptr);
  publish(p); // Legacy host may leave every appended output disconnected.
  assert(heap==0);
  cleanup(p);
  std::puts("OK: Tape exact 67584 extrema, frozen/live revisions, busy worker, optional ports, instance isolation, RT heap=0");
}
