/* RX671 CI only. The test starts without the access point too: see RXCI_RECONNECT in
 * whd_bringup.c and aws_wifi_rx671_ek.c. */
#ifndef RXCI_RX671_LINK_CYCLE_H
#define RXCI_RX671_LINK_CYCLE_H

#include "whd_bringup.h"

/* The access point is away for 90 s once, as when a router starts again (Issue 293). */
#define rxciHOLD_MS(cycle) ((cycle) == 3UL ? 90000U : 20100U)

/* The module leaves the access point, and does not find it until the end of the hold.
 * The application sees only what it sees when the access point goes away. */
static BaseType_t prvCycleLink(unsigned long cycle, uint32_t hold_ms)
{
    configPRINTF(("RX263 HOLD %lu\n", cycle));
    if (!whd_bringup_test_access_point(false)) return pdFAIL;
    vTaskDelay(pdMS_TO_TICKS(hold_ms));
    configPRINTF(("RX263 RESTORE %lu\n", cycle));
    (void)whd_bringup_test_access_point(true);
    return pdPASS;
}
#endif
