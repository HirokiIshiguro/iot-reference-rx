/*
* Copyright (c) 2023-2025 Renesas Electronics Corporation and/or its affiliates
*
* SPDX-License-Identifier: BSD-3-Clause
*/

/***********************************************************************************************************************
 * File Name    : entropy_hardware_poll.c
 * Description  : This file provides the implementation of hardware entropy polling for use with FreeRTOS.
 *                Every supported MCU has TSIP, so the entropy always comes from the Trusted Secure IP Driver.
 **********************************************************************************************************************/

/**********************************************************************************************************************
 Includes   <System Includes> , "Project Includes"
 *********************************************************************************************************************/
#include <string.h>
#include "platform.h"   /* __LIT for all compilers*/

#include "FreeRTOS.h"
#include "task.h"

#include "r_tsip_rx_if.h"
#include "r_tsip_rx_config.h"
#include "r_common_api_tsip.h"
#include "mbedtls/entropy.h"

tsip_tls_ca_certification_public_key_index_t s_inst1 =
{
    0
};

/* Update keyring key index data */
tsip_update_key_ring_t s_inst2 =
{
    0
};

/**********************************************************************************************************************
 * Function Name: mbedtls_hardware_poll
 * Description  : hardware entropy collector(repeatedly called until enough gathered)
 * Arguments    : data
 *              : output
 *              : len
 *              : olen
 * Return Value : .
 *********************************************************************************************************************/
int mbedtls_hardware_poll(void *data,
                            unsigned char *output, size_t len, size_t *olen)
{
    INTERNAL_NOT_USED(data);

    /* FIT writes four words. Keep them private until they have been copied,
     * including after FIT releases its driver lock in threaded builds. */
    uint32_t random_number[4];
    size_t num_bytes = (len < sizeof(uint32_t)) ? len : sizeof(uint32_t);

    *olen = 0;
    if (COMMONAPI_SUCCESS != R_Demo_Common_API_TSIP_Open(&s_inst1, &s_inst2) ||
        TSIP_SUCCESS != R_TSIP_GenerateRandomNumber(random_number))
    {
        return MBEDTLS_ERR_ENTROPY_SOURCE_FAILED;
    }

    memcpy(output, random_number, num_bytes);
    *olen = num_bytes;

    return 0;
}
/*****************************************************************************************
End of function mbedtls_hardware_poll
****************************************************************************************/
