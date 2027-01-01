#ifndef RX_FREERTOS_IP_HOOK_H
#define RX_FREERTOS_IP_HOOK_H

#include <stdint.h>

/* Zero until IP is up. A new value invalidates transports from the previous network. */
uint32_t ulEthernetNetworkId(void);

#endif
