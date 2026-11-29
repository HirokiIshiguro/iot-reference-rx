/* SPDX-License-Identifier: BSD-3-Clause */

#include "platform.h"

#if defined(BSP_MCU_RX72N)

#include <string.h>

#include "rx72n_board_mac.h"
#include "unique_id.h"
#include "mbedtls/build_info.h"

#if defined(MBEDTLS_SHA256_ALT) || defined(MBEDTLS_SHA256_PROCESS_ALT)
#error "The RX72N board MAC requires Mbed TLS software SHA-256"
#endif

#if defined(TSIP_TLS_API_ENABLE)
/* The TSIP fork can route its public SHA-256 API to hardware. Instantiate
 * the parent's stock Mbed TLS implementation here with distinct symbols. */
#undef TSIP_TLS_API_ENABLE
#define mbedtls_sha256                   rx72n_mac_software_sha256
#define mbedtls_sha256_init              rx72n_mac_sha256_init
#define mbedtls_sha256_free              rx72n_mac_sha256_free
#define mbedtls_sha256_clone             rx72n_mac_sha256_clone
#define mbedtls_sha256_starts            rx72n_mac_sha256_starts
#define mbedtls_sha256_update            rx72n_mac_sha256_update
#define mbedtls_sha256_finish            rx72n_mac_sha256_finish
#define mbedtls_internal_sha256_process  rx72n_mac_sha256_process
#define mbedtls_sha256_self_test         rx72n_mac_sha256_self_test
#define mbedtls_sha224_self_test         rx72n_mac_sha224_self_test
#include "../../Middleware/3rdparty/mbedtls/library/sha256.c"
#else
#include "mbedtls/sha256.h"
#endif

int rx72n_board_mac(uint8_t mac[6])
{
    static const char prefix[] = "iot-reference-rx MAC";
    uint8_t input[sizeof(prefix) - 1U + 16U];
    uint8_t digest[32];
    uuid_param_t id;
    size_t offset = sizeof(prefix) - 1U;
    size_t word;
    int result;

    if (!get_unique_id(&id))
    {
        return -1;
    }

    const uint32_t words[] = { id.uuid0, id.uuid1, id.uuid2, id.uuid3 };
    memcpy(input, prefix, offset);
    for (word = 0U; word < sizeof(words) / sizeof(words[0]); ++word)
    {
        input[offset++] = (uint8_t) (words[word] >> 24);
        input[offset++] = (uint8_t) (words[word] >> 16);
        input[offset++] = (uint8_t) (words[word] >> 8);
        input[offset++] = (uint8_t) words[word];
    }

    result = mbedtls_sha256(input, sizeof(input), digest, 0);
    if (result == 0)
    {
        memcpy(mac, digest, 6U);
        mac[0] = (uint8_t) ((mac[0] & 0xFCU) | 0x02U);
    }

    return result;
}

#endif /* BSP_MCU_RX72N */
