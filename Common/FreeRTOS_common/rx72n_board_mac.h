/* SPDX-License-Identifier: BSD-3-Clause */

#ifndef RX72N_BOARD_MAC_H
#define RX72N_BOARD_MAC_H

#include <stdint.h>

/* Derive the Ethernet MAC before starting the IP stack. Returns 0 on success. */
int rx72n_board_mac(uint8_t mac[6]);

#endif /* RX72N_BOARD_MAC_H */
