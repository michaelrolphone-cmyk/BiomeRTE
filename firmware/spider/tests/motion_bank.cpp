#include <cassert>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>
#include "motion_engine.h"

using namespace spider;
using Bytes = std::vector<uint8_t>;
static std::map<std::string,Bytes> files;
static bool failIndex;
struct Flash {
    size_t read(const char* path, uint8_t* bytes, size_t cap) {
        const auto& data = files[path];
        if (data.empty() || data.size() > cap) return 0;
        memcpy(bytes,data.data(),data.size());
        return data.size();
    }
    bool replace(const char* path, const uint8_t* bytes, size_t n) {
        if (failIndex && !strcmp(path,"/motion.idx")) return false;
        files[path] = Bytes(bytes,bytes+n);
        return true;
    }
};
using Store = MotionStore<Flash>;

static void upload(Store& store, const char* path, bool commit = true) {
    std::ifstream in(path);
    std::string line;
    int n = 0;
    while (std::getline(in,line)) {
        assert(!store.update(line.c_str(),false));
        if (*line.c_str() == 'c' && !commit) return;
        bool accepted = store.update(line.c_str(),true);
        assert(accepted == !(failIndex && line[0]=='c'));
        if (line[0]=='d') assert(!store.update(line.c_str(),true));
        ++n;
    }
    assert(n >= 3);
}
int main(int argc, char** argv) {
    Store store;
    store.begin();
    assert(!store.bank());
    assert(!store.update("c.00000000",true));
    if (argc == 2) {
        upload(store,argv[1]);
        store.begin();
        assert(store.bank());
        for (const auto& e : store.bank()->entries) {
            if (!e.count) break;
            MotionEngine m;
            m.setBank(store.bank());
            assert(m.play(e.name,0));
            uint8_t count,loop;
            const auto* frames = store.bank()->find(e.name,count,loop);
            uint32_t t = 0;
            for (int i=0;i<count;i++) {
                t += frames[i].durationMs;
                m.tick(t,false);
                assert(!memcmp(m.angles(),frames[i].angles,8));
            }
            assert(m.state()==State::Idle);
            std::cout << e.name << " " << int(e.count) << " targets " << t << " ms\n";
        }
        return 0;
    }
    assert(argc == 3);
    upload(store,argv[1],false);
    store.begin();
    assert(!store.bank());
    upload(store,argv[1]);
    const uint32_t first = store.id();
    auto bad = *store.bank();
    auto size = files["/motion1"].size();
    assert(bad.valid(size) && !bad.valid(size-1));
    bad.frames[0].angles[0] = 0;
    assert(!bad.valid(size));
    bad = *store.bank();
    bad.entries[1] = bad.entries[0];
    assert(!bad.valid(size));
    bad = *store.bank();
    bad.entries[0].loop = bad.entries[0].count;
    assert(!bad.valid(size));
    bad = *store.bank();
    bad.frames[1].durationMs = 19;
    assert(!bad.valid(size));
    store.begin();
    MotionEngine motion;
    motion.setBank(store.bank());
    assert(!motion.play("unknown",0));
    assert(motion.play("jump",0));
    assert(!motion.play("jump",10));
    motion.tick(20,false);
    assert(motion.angles()[0]==62);
    assert(motion.command({Kind::Stop,Action::None},21,false));
    motion.tick(521,false);
    assert(!memcmp(motion.angles(),stand[0].angles,8));
    assert(motion.command({Kind::Gait,Action::Forward,1,100},600,false));
    assert(motion.learned());
    motion.tick(640,false);
    assert(motion.completedWalkCycles()==1 && motion.keyframe()==1);
    motion.tick(660,false);
    assert(motion.completedWalkCycles()==2);
    motion.command({Kind::FinishGait,Action::None},665,false);
    motion.tick(680,false);
    assert(motion.state()==State::Returning && !motion.learned());
    motion.tick(1180,false);
    assert(motion.command({Kind::Gait,Action::Backward,2,100},1200,false));
    assert(!motion.learned());
    assert(motion.command({Kind::CarpetGait,Action::Forward,3,100},1300,false));
    assert(motion.carpetWalking());
    motion.command({Kind::Stop,Action::None},1400,false);
    motion.tick(1900,false);
    assert(motion.command({Kind::Pose,Action::Stand},2000,false));
    assert(motion.learned());
    motion.tick(2020,false);
    assert(motion.state()==State::Idle && motion.angles()[0]==62);
    motion.command({Kind::Stop,Action::None},2021,false);
    motion.tick(2521,false);
    assert(motion.angles()[0]==60);
    failIndex=true;
    upload(store,argv[2]);
    failIndex=false;
    store.begin();
    assert(store.id()==first);
    upload(store,argv[2]);
    const uint32_t second=store.id();
    assert(second!=first);
    assert(store.update("rollback",true) && store.id()==first);
    assert(store.update("rollback",true) && store.id()==second);
    files["/motion2"].back() ^= 1;
    store.begin();
    assert(store.id()==first);
    assert(store.update("factory",true));
    store.begin();
    assert(!store.bank());
    assert(store.update("rollback",true) && store.id()==first);
    files["/motion.idx"][0] ^= 1;
    store.begin();
    assert(!store.bank());
    std::cout << "Motion bank fault and playback checks passed\n";
}
