#ifndef FREERTOS_NETWORK_ID_H
#define FREERTOS_NETWORK_ID_H

#include <stdint.h>

/* Zero until IP is up. A new value invalidates transports from the previous network.
 * The network event hook of the project provides it. */
uint32_t ulFreeRTOSNetworkId(void);

#endif
