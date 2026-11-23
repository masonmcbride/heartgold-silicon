#include "local_plaza_join.h"
#include "native_network.h"
#include <stdio.h>
#include <unistd.h>
int main(void) {
    if (!HG_NetUseLocal()) { fputs("Use HEARTGOLD_WFC_BACKEND=local\n",stderr); return 3; }
    HG_LocalPlazaJoinReset();
    for (int attempt=0;attempt<1900;attempt++) {
        int status=HG_LocalPlazaJoinPoll();
        if (status) {
            puts(status>0 ? "CaseSignal join authorized; lobby admission remains separate." : "CaseSignal join denied.");
            return status>0 ? 0 : 2;
        }
        usleep(100000);
    }
    fputs("Local join authorization timed out\n",stderr); return 4;
}
