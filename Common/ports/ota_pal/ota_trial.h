/*
 * Trial of a new image after an OTA update, and the watchdog.
 *
 * The boot loader keeps the previous image until the new one reaches AWS IoT Core. It returns to the previous image when
 * the new one restarts three times before that, or gives up.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef OTA_TRIAL_H_
#define OTA_TRIAL_H_

#include "FreeRTOS.h"

/* A new image that does not reach AWS IoT Core within this time gives up. */
#ifndef OTA_TRIAL_SECONDS
#define OTA_TRIAL_SECONDS    (600U)
#endif

/* Call from vApplicationTickHook(). It keeps the watchdog from resetting the board, and counts the time of a trial. */
void OtaTrial_Tick(void);

/* Log a restart by the watchdog, and the trial. */
void OtaTrial_LogStart(void);

/* pdTRUE: this is a new image that has not reached AWS IoT Core yet. */
BaseType_t OtaTrial_IsRunning(void);

/* End the trial. Erase the previous image first: that is what makes the new image permanent. */
void OtaTrial_Confirm(void);

/* Reset the board. During a trial the boot loader returns to the previous image. */
void OtaTrial_GiveUp(void);

#endif /* OTA_TRIAL_H_ */
