/*
 * Copyright (C) 2023 Amazon.com, Inc. or its affiliates.  All Rights Reserved.
 * Modifications Copyright (C) 2023-2025 Renesas Electronics Corporation or its affiliates.
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy of
 * this software and associated documentation files (the "Software"), to deal in
 * the Software without restriction, including without limitation the rights to
 * use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
 * the Software, and to permit persons to whom the Software is furnished to do so,
 * subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
 * FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
 * COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
 * IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
 * CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 *
 * https://www.FreeRTOS.org
 * https://aws.amazon.com/freertos
 *
 */



#ifndef APPLICATION_CODE_STORE_H_
#define APPLICATION_CODE_STORE_H_

/* Standard includes. */
#include <stdio.h>
#include <string.h>
#include "lfs_common_data.h"

#include "FreeRTOS.h"
#include "lfs.h"

#ifndef WHD_JOIN_USE_KVS
#define WHD_JOIN_USE_KVS                  (0)
#endif

#ifndef RX671_OTA_PROVISIONER_ENABLE
#define RX671_OTA_PROVISIONER_ENABLE      (0)
#endif

/* Keep the shared CLI/KVS implementation bit-for-bit on its established path
 * unless an RX671 OTA image actually needs persistent Wi-Fi credentials. */
#if (WHD_JOIN_USE_KVS == 1) || (RX671_OTA_PROVISIONER_ENABLE == 1)
#define RX671_WIFI_CREDENTIAL_KVS_ENABLE  (1)
#else
#define RX671_WIFI_CREDENTIAL_KVS_ENABLE  (0)
#endif

#ifndef CELLULAR_APN_KVS_ENABLE
#define CELLULAR_APN_KVS_ENABLE          (0)
#endif
#if (CELLULAR_APN_KVS_ENABLE != 0) && (CELLULAR_APN_KVS_ENABLE != 1)
#error "CELLULAR_APN_KVS_ENABLE must be 0 or 1."
#endif



#define KVSTORE_KEY_MAX_LEN    32
#define KVSTORE_VAL_MAX_LEN    2048



typedef enum KVStoreKey
{
    KVS_INVALID_KEY = -1,
    KVS_CORE_THING_NAME = 0,
    KVS_CORE_MQTT_ENDPOINT,
    KVS_DEVICE_CERT_ID,
    KVS_DEVICE_PRIVKEY_ID,
	KVS_DEVICE_PUBKEY_ID,
	KVS_ROOT_CA_ID,
	KVS_TEMPLATE_NAME,
	KVS_CLAIM_CERT_ID,
	KVS_CLAIM_PRIVKEY_ID,
    KVS_CODE_SIGN_CERT_ID,
    KVS_BOOTLOADER_CODE_SIGN_PUBLIC_KEY_ID,
    KVS_OTA_IMAGE_STATE,
	KVS_TSIP_ROOTCA_PUBKEY_ID,
	KVS_TSIP_CLIENT_PUBKEY_ID,
	KVS_TSIP_CLIENT_PRIKEY_ID,
#if RX671_WIFI_CREDENTIAL_KVS_ENABLE == 1
    KVS_WIFI_SSID,
    KVS_WIFI_PASSPHRASE,
#endif
#if CELLULAR_APN_KVS_ENABLE == 1
    KVS_CELLULAR_AP_NAME,
    KVS_CELLULAR_AP_USERID,
    KVS_CELLULAR_AP_PASSWORD,
    KVS_CELLULAR_AP_AUTH_TYPE,
#endif
    KVS_NUM_KEYS
} KVStoreKey_t;

typedef struct KVStoreEntry
{
	uint32_t type;
	char key[KVSTORE_KEY_MAX_LEN +1 ];
    uint32_t valueLength;
    char *value;
    BaseType_t xChangePending;

} KVStoreEntry_t;

typedef struct KeyValueStore
{
    KVStoreEntry_t table[ KVS_NUM_KEYS ];
} KeyValueStore_t;

#if RX671_WIFI_CREDENTIAL_KVS_ENABLE == 1
#define RX671_WIFI_KVSTORE_ENTRIES                          \
        [ KVS_WIFI_SSID ] = "wifi_ssid",                  \
        [ KVS_WIFI_PASSPHRASE ] = "wifi_passphrase",
#define RX671_WIFI_CLICMD_ENTRIES                           \
        [ KVS_WIFI_SSID ] = "wifissid",                   \
        [ KVS_WIFI_PASSPHRASE ] = "wifipass",
#else
#define RX671_WIFI_KVSTORE_ENTRIES
#define RX671_WIFI_CLICMD_ENTRIES
#endif

#if CELLULAR_APN_KVS_ENABLE == 1
#define CELLULAR_APN_KVSTORE_ENTRIES                         \
        [ KVS_CELLULAR_AP_NAME ] = "cellular_ap_name",     \
        [ KVS_CELLULAR_AP_USERID ] = "cellular_ap_userid", \
        [ KVS_CELLULAR_AP_PASSWORD ] = "cellular_ap_password", \
        [ KVS_CELLULAR_AP_AUTH_TYPE ] = "cellular_ap_auth_type",
#define CELLULAR_APN_CLICMD_ENTRIES                          \
        [ KVS_CELLULAR_AP_NAME ] = "apn",                 \
        [ KVS_CELLULAR_AP_USERID ] = "apnuser",           \
        [ KVS_CELLULAR_AP_PASSWORD ] = "apnpass",         \
        [ KVS_CELLULAR_AP_AUTH_TYPE ] = "apnauth",
#else
#define CELLULAR_APN_KVSTORE_ENTRIES
#define CELLULAR_APN_CLICMD_ENTRIES
#endif

/* Array to map between strings and KVStoreKey_t IDs */
#define KVSTORE_KEYS                                       \
    {                                                      \
        [ KVS_CORE_THING_NAME ] = "thing_name",            \
        [ KVS_CORE_MQTT_ENDPOINT ] = "mqtt_endpoint",      \
        [ KVS_DEVICE_CERT_ID ] = pkcs11configLABEL_DEVICE_CERTIFICATE_FOR_TLS,                \
		[ KVS_DEVICE_PRIVKEY_ID ] = pkcs11configLABEL_DEVICE_PRIVATE_KEY_FOR_TLS,         \
		[ KVS_DEVICE_PUBKEY_ID ] = pkcs11configLABEL_DEVICE_PUBLIC_KEY_FOR_TLS,         \
		[ KVS_ROOT_CA_ID ] = "root_ca_id",         \
		[ KVS_TEMPLATE_NAME ] = "template_name",         \
		[ KVS_CLAIM_CERT_ID ] = pkcs11configLABEL_CLAIM_CERTIFICATE,         \
		[ KVS_CLAIM_PRIVKEY_ID ] = pkcs11configLABEL_CLAIM_PRIVATE_KEY,         \
        [ KVS_CODE_SIGN_CERT_ID ] = "code_sign_cert_id",         \
        [ KVS_BOOTLOADER_CODE_SIGN_PUBLIC_KEY_ID ] = "code_signer_public_key",         \
        [ KVS_OTA_IMAGE_STATE ] = "ota_image_state",         \
		[ KVS_TSIP_ROOTCA_PUBKEY_ID ] = "tsip_rootca_pub_id",         \
		[ KVS_TSIP_CLIENT_PUBKEY_ID ] = "tsip_client_pub_id",         \
		[ KVS_TSIP_CLIENT_PRIKEY_ID ] = "tsip_client_pri_id",         \
        RX671_WIFI_KVSTORE_ENTRIES                          \
        CELLULAR_APN_KVSTORE_ENTRIES                        \
}
#define CLICMDKEYS                                       \
    {                                                      \
        [ KVS_CORE_THING_NAME ] = "thingname",            \
        [ KVS_CORE_MQTT_ENDPOINT ] = "endpoint",      \
        [ KVS_DEVICE_CERT_ID ] = "cert",                \
		[ KVS_DEVICE_PRIVKEY_ID ] = "key",         \
		[ KVS_DEVICE_PUBKEY_ID ] = "pub",         \
		[ KVS_ROOT_CA_ID ] = "rootca",                \
		[ KVS_TEMPLATE_NAME ] = "template",         \
		[ KVS_CLAIM_CERT_ID ] = "claimcert",                \
		[ KVS_CLAIM_PRIVKEY_ID ] = "claimkey",         \
        [ KVS_CODE_SIGN_CERT_ID ] = "codesigncert",         \
        [ KVS_BOOTLOADER_CODE_SIGN_PUBLIC_KEY_ID ] = "codesignpubkey",         \
        [ KVS_OTA_IMAGE_STATE ] = "otastate",         \
		[ KVS_TSIP_ROOTCA_PUBKEY_ID ] = "tsiprootkey",         \
		[ KVS_TSIP_CLIENT_PUBKEY_ID ] = "tsippubkey",         \
		[ KVS_TSIP_CLIENT_PRIKEY_ID ] = "tsipprikey",         \
        RX671_WIFI_CLICMD_ENTRIES                           \
        CELLULAR_APN_CLICMD_ENTRIES                         \
    }
typedef enum KVStoreKeytype
{
    KV_TYPE_NONE = 0,
    KV_TYPE_INT32,
    KV_TYPE_UINT32,
    KV_TYPE_STRING
} KVStoreValueType_t;

int32_t xprvGetValueLengthFromImpl( KVStoreKey_t keyIndex);
int32_t GetTotalLengthFromImpl();
BaseType_t xprvWriteValueToImpl (KVStoreKey_t keyIndex, char *pucData, uint32_t ulDataSize);
int32_t xprvReadValueFromImpl (KVStoreKey_t keyIndex,
        char **ppucData,
		uint32_t *pulDataSize,
		size_t xBufferSize);
int32_t xprvWriteCacheEntry(size_t KeyLength,
						char * Key,
						size_t ValueLength,
						char * pvNewValue );
static inline void vAllocateDataBuffer( uint32_t key,
                                        size_t xNewLength );
static inline void vReallocDataBuffer( KVStoreKey_t key,
                                       size_t xNewLength );
int32_t Filename2Handle( char * pcFileName,size_t KeyLength);
static inline void vLfsSSizeToErr( lfs_ssize_t * pxReturnValue,
                                   size_t xExpectedLength );
static inline const void * pvGetDataReadPtr( KVStoreKey_t key );
static inline void * pvGetDataWritePtr( KVStoreKey_t key );
int32_t vprvCacheInit( void );
void vprvCacheFormat( void );
BaseType_t xprvCopyValueFromCache( KVStoreKey_t xKey,
                                   KVStoreValueType_t * pxDataType,
                                   size_t * pxDataLength,
                                   void * pvBuffer,
                                   size_t xBufferSize );
size_t xReadEntry( KVStoreKey_t xKey,
                                   void * pvBuffer,
                                   size_t xBufferSize );
char *GetStringValue( KVStoreKey_t key,
        size_t  pxLength );
char *xprvGetCacheEntry(char * Key, size_t pxLength );
BaseType_t KVStore_xCommitChanges( void );
size_t prvGetCacheEntryLength( KVStoreKey_t xKey );
#if RX671_WIFI_CREDENTIAL_KVS_ENABLE == 1
void KVStore_vClearCachedValue( KVStoreKey_t xKey );
size_t KVStore_xReadStoredValue( KVStoreKey_t xKey, void * pvBuffer, size_t xBufferSize );
#endif
#endif /* APPLICATION_CODE_STORE_H_ */
