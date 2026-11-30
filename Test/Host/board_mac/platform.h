/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef BOARD_MAC_TEST_PLATFORM_H
#define BOARD_MAC_TEST_PLATFORM_H

#include <stdbool.h>
#include <stdint.h>

#define BSP_MCU_RX72N 1

struct test_flashconst {
    uint32_t UIDR0, UIDR1, UIDR2, UIDR3;
};

extern struct test_flashconst FLASHCONST;

#endif
