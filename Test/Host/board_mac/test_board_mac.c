/* SPDX-License-Identifier: BSD-3-Clause */

#include <assert.h>
#include <string.h>

#include "platform.h"
#include "rx72n_board_mac.h"

struct test_flashconst FLASHCONST = {
    0x00010203U, 0x04050607U, 0x08090a0bU, 0x0c0d0e0fU
};

int main(void)
{
    /* Synthetic UID bytes 00..0f, in register and most-significant-byte order. */
    const uint8_t expected[] = { 0x1a, 0xfe, 0x09, 0x59, 0x55, 0x2e };
    const uint8_t openai_live[] = { 0x2a, 0x9c, 0xc6, 0x01, 0x6e, 0x42 };
    const uint8_t different_board[] = { 0x86, 0x91, 0xdb, 0x2e, 0x49, 0xcd };
    uint8_t mac[6];

    assert(rx72n_board_mac(mac) == 0);
    assert(memcmp(mac, expected, sizeof(mac)) == 0);
    assert(memcmp(mac, openai_live, sizeof(mac)) != 0);
    assert((mac[0] & 3U) == 2U);

    FLASHCONST.UIDR3 ^= 1U;
    assert(rx72n_board_mac(mac) == 0);
    assert(memcmp(mac, different_board, sizeof(mac)) == 0);
    return 0;
}
