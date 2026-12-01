#include <cassert>
#include <cstdlib>
#include <unistd.h>
#include "placement_store.h"

using namespace spider;
HostLittleFS LittleFS;
HostESP ESP;

int main() {
    char dir[] = "/tmp/spider-placement-XXXXXX";
    assert(mkdtemp(dir));
    LittleFS.dir = dir;
    Placement first{"site", "first-9", 8}, next{"site", "first-9", 9}, restart{"site", "new-10", 1}, none{};
    PlacementStore board;
    board.begin();
    assert(board.ready() && !board.managed() && board.admit(none, false));
    assert(board.admit(first, false) && board.admit(next, false));
    assert(!board.admit(first, false) && !board.admit(none, false));
    assert(board.admit(none, true) && board.admit(first, true) && !board.admit(first, false));
    assert(!board.admit(Placement{"other", "new-10", 100}, false));
    assert(!board.admit(Placement{"site", "ambiguous-09", 100}, false));
    assert(!board.admit(Placement{"site", "opaque", 100}, false));
    assert(board.admit(restart, false));
    PlacementStore rebooted;
    rebooted.begin();
    assert(rebooted.ready() && rebooted.managed());
    assert(!rebooted.admit(next, false) && !rebooted.admit(none, false));
    assert(rebooted.admit(restart, false));
    LittleFS.refuseRename = true;
    assert(!rebooted.admit(Placement{"site", "new-10", 2}, false));
    assert(!rebooted.admit(restart, false) && rebooted.admit(none, true));
    PlacementStore recovered;
    recovered.begin();
    assert(recovered.admit(restart, false) && !recovered.admit(next, false));
    File corrupt = LittleFS.open("/controller-fence", "w");
    corrupt.close();
    PlacementStore damaged;
    damaged.begin();
    assert(!damaged.ready() && !damaged.admit(none, false) && damaged.admit(none, true));
    assert(remove((LittleFS.dir+"/controller-fence").c_str()) == 0);
    assert(remove((LittleFS.dir+"/controller-fence.tmp").c_str()) == 0);
    assert(rmdir(dir) == 0);
}
