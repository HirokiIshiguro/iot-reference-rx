/*
 * WHD bring-up entry point for EK-RX671 + Murata Type 1YN.
 */
#ifndef WHD_BRINGUP_H_
#define WHD_BRINGUP_H_

#include <stdbool.h>
#include <stdint.h>

#include "whd.h"

/* False also when the module runs, but has not joined the access point. */
bool whd_bringup_run(void);
/* The module runs, and its MAC address is known. */
bool whd_bringup_is_started(void);
/* The module runs, and is not joined to the access point. */
bool whd_bringup_is_lost(void);
/* One try to join again: up to about 10 s. Only the task that called
 * whd_bringup_run() may call it. */
void whd_bringup_rejoin(void);
whd_interface_t whd_bringup_get_interface(void);
void whd_bringup_get_sta_mac(uint8_t mac[6]);

#ifdef RXCI_RECONNECT
/* False: the module leaves the access point, and does not find it until the call with true. */
bool whd_bringup_test_access_point(bool present);
#endif

#endif /* WHD_BRINGUP_H_ */
