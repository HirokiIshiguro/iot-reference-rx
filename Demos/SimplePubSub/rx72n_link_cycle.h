/* RX72N CI only. Call from the low-priority PubSub task, never from the IP task. */
#ifndef RXCI_RX72N_LINK_CYCLE_H
#define RXCI_RX72N_LINK_CYCLE_H

#include "platform.h"
#include "r_ether_rx_if.h"

#if ETHER_CFG_NON_BLOCKING != 0
#error The link test requires synchronous MDIO.
#endif

static uint16_t prvReadPhy(uint16_t reg)
{
    uint16_t value;
    return R_ETHER_ReadPHY(0, reg, &value) == ETHER_SUCCESS ? value : 0xffffU;
}

static BaseType_t prvLinkDown(void)
{
    uint16_t status;
    /* The first read consumes the latched link state. */
    (void)prvReadPhy(PHY_REG_STATUS);
    status = prvReadPhy(PHY_REG_STATUS);
    return status != 0xffffU && (status & PHY_STATUS_LINK_UP) == 0;
}

#define rxciHOLD_MS(cycle) (20100U)

/* RX runs above us and cannot be preempted by this task. Suspend scheduling
 * only during the synchronous MDIO transactions, never over a delay. */
static BaseType_t prvCycleLink(unsigned long cycle, uint32_t hold_ms)
{
    uint16_t original, control;
    BaseType_t ok, restored;
    configASSERT(appmainMQTT_PUBSUB_TASK_PRIORITY < configMAX_PRIORITIES - 1);
    vTaskSuspendAll();
    original = prvReadPhy(PHY_REG_CONTROL);
    ok = (original != 0xffffU) && !(original & (PHY_CONTROL_RESET | PHY_CONTROL_POWER_DOWN));
    if (ok)
    {
        ok = R_ETHER_WritePHY(0, PHY_REG_CONTROL, original | PHY_CONTROL_POWER_DOWN) == ETHER_SUCCESS;
    }
    (void)xTaskResumeAll();
    if (!ok) return pdFAIL;

    /* A single power-down can freeze BMSR at link-up. Briefly wake the PHY
     * and hold it down again during renegotiation, as on the RX72N bench. */
    vTaskDelay(pdMS_TO_TICKS(300U));
    vTaskSuspendAll();
    ok = R_ETHER_WritePHY(0, PHY_REG_CONTROL, original) == ETHER_SUCCESS && prvLinkDown();
    if (ok)
    {
        ok = R_ETHER_WritePHY(0, PHY_REG_CONTROL, original | PHY_CONTROL_POWER_DOWN) == ETHER_SUCCESS;
    }
    (void)xTaskResumeAll();
    if (ok)
    {
        configPRINTF(("RX263 HOLD %lu\n", cycle));
        vTaskDelay(pdMS_TO_TICKS(hold_ms));
    }

    /* Restore even on a failed status check. */
    vTaskSuspendAll();
    control = prvReadPhy(PHY_REG_CONTROL);
    ok = ok && control != 0xffffU && (control & PHY_CONTROL_POWER_DOWN) && prvLinkDown();
    restored = R_ETHER_WritePHY(0, PHY_REG_CONTROL, original) == ETHER_SUCCESS;
    control = prvReadPhy(PHY_REG_CONTROL);
    (void)xTaskResumeAll();
    if (!ok || !restored || (control & PHY_CONTROL_POWER_DOWN)) return pdFAIL;
    configPRINTF(("RX263 RESTORE %lu\n", cycle));
    return pdPASS;
}
#endif
