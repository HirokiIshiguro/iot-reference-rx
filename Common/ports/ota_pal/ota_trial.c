/*
 * Trial of a new image after an OTA update, and the watchdog. See ota_trial.h.
 *
 * SPDX-License-Identifier: MIT
 */
#include "FreeRTOS.h"
#include "task.h"

#include "platform.h"
#include "demo_config.h"
#include "rx_ota_config.h"
#include "ota_trial.h"

#if defined(BSP_MCU_RX65N)
#include "../../../Projects/boot_loader_ck_rx65n/e2studio_ccrx/lib/rx_bootloader/rx_bootloader_trial.h"
#elif defined(BSP_MCU_RX72N)
#include "../../../Projects/boot_loader_rx72n_envision_kit/e2studio_ccrx/lib/rx_bootloader/rx_bootloader_trial.h"
#elif defined(BSP_MCU_RX671)
#include "../../../Projects/boot_loader_rx671_ek/e2studio_ccrx/lib/rx_bootloader/rx_bootloader_trial.h"
#else
#error "Unsupported RX MCU for the trial of a new image"
#endif

/* The release number of the running image, behind its header of 0x200 bytes. */
#define OTA_RUNNING_RELEASE     (*(const uint32_t *)(RX_OTA_CFG_MAIN_AREA_ADDR_L + 0x200U))
#define OTA_WATCHDOG_WAIT_TICKS (pdMS_TO_TICKS(10U))

static volatile uint32_t ulTrialTicks = 0U;

BaseType_t OtaTrial_IsRunning(void)
{
    return (0U != rx_bootloader_trial_starts(OTA_RUNNING_RELEASE)) ? pdTRUE : pdFALSE;
}

void OtaTrial_Confirm(void)
{
    ulTrialTicks = 0U;
    rx_bootloader_trial_write(0U, 0U);
}

void OtaTrial_GiveUp(void)
{
    if (pdTRUE == OtaTrial_IsRunning())
    {
        rx_bootloader_trial_write(OTA_RUNNING_RELEASE, RX_BOOTLOADER_TRIAL_REJECTED);
    }
    R_BSP_SoftwareReset();
}

/* A hang with interrupts disabled (an assertion, a stack overflow, an exception) also stops the tick, so the watchdog resets
 * the board after about 35 s: 16384 cycles of IWDTCLK (120 kHz) / 256, no window. */
void OtaTrial_Tick(void)
{
    static uint32_t ulTicks = 0U;

    if (ulTicks <= OTA_WATCHDOG_WAIT_TICKS)
    {
        if (0U == ulTicks)
        {
            /* During a trial the boot loader has already started the watchdog. These settings then change nothing. */
            R_BSP_RegisterProtectDisable(BSP_REG_PROTECT_CGC);
            SYSTEM.ILOCOCR.BIT.ILCSTP = 0;
            R_BSP_RegisterProtectEnable(BSP_REG_PROTECT_CGC);
            ulTrialTicks = (pdTRUE == OtaTrial_IsRunning()) ? (OTA_TRIAL_SECONDS * configTICK_RATE_HZ) : 0U;
        }
        if (OTA_WATCHDOG_WAIT_TICKS == ulTicks)
        {
            IWDT.IWDTCR.WORD = 0x3353U;
        }
        ulTicks++;
        return;
    }

    IWDT.IWDTRR = 0x00U;
    IWDT.IWDTRR = 0xFFU;

    if ((0U != ulTrialTicks) && (0U == --ulTrialTicks))
    {
        OtaTrial_GiveUp();
    }
}

void OtaTrial_LogStart(void)
{
    if (1U == SYSTEM.RSTSR2.BIT.IWDTRF)
    {
        LogError(("Restarted by the watchdog."));
        SYSTEM.RSTSR2.BIT.IWDTRF = 0;
    }
    if (pdTRUE == OtaTrial_IsRunning())
    {
        LogInfo(("The new image is on trial. It must reach AWS IoT Core within %u s.", (unsigned int)OTA_TRIAL_SECONDS));
    }
}
