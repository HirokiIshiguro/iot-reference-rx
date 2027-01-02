/* RX65N (BG96) CI only. The test starts without the network too: see RXCI_RECONNECT in
 * r_cellular_network.c and main.c. */
#ifndef RXCI_RX65N_LINK_CYCLE_H
#define RXCI_RX65N_LINK_CYCLE_H

#include <stdbool.h>

extern bool RCellular_TestNetwork(bool present);

#define rxciHOLD_MS(cycle) (20100U)

/* The radio of the module stops, and does not connect until the end of the hold. */
static BaseType_t prvCycleLink(unsigned long cycle, uint32_t hold_ms)
{
    MQTTAgentConnectionInfo_t connection;
    TickType_t start = xTaskGetTickCount();

    configPRINTF(("RX263 HOLD %lu\n", cycle));
    if (!RCellular_TestNetwork(false)) return pdFAIL;
    /* Nobody tells the agent: it finds the loss when its keep-alive gets no answer. */
    while (xGetMQTTAgentConnectionInfo(&connection) == pdPASS)
    {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(240000U)) return pdFAIL;
        vTaskDelay(pdMS_TO_TICKS(100U));
    }
    vTaskDelay(pdMS_TO_TICKS(hold_ms));
    configPRINTF(("RX263 RESTORE %lu\n", cycle));
    (void)RCellular_TestNetwork(true);
    return pdPASS;
}
#endif
