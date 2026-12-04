/*
 * Runtime accessors for TSIP provisioning blobs stored in littlefs.
 */
#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE) || defined(RX72N_TSIP_COMPAT)

#include <stdint.h>
#include <string.h>

#include "FreeRTOS.h"
#include "lfs.h"
#include "lfs_common_data.h"
#include "r_common_api_tsip.h"
#include "r_tsip_rx_if.h"
#include "tsip_provisioning_store.h"

#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE) && defined(BSP_MCU_RX65N)
#define MBEDTLS_ALLOW_PRIVATE_ACCESS
#include "mbedtls/private_access.h"
#include "mbedtls/rsa.h"
#include "mbedtls/x509_crt.h"
#endif

#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE)
#define SKMT_WUFPK_SIZE                                (32U)
#define SKMT_IV_SIZE                                   (16U)
#define SKMT_CRC_SIZE                                  (4U)
#define SKMT_LEGACY_SCALAR_PLACEHOLDER_SIZE            (2U)
/* keytype and shared_key_number (two uint32_t) in front of the key block, as the RX671 key blobs have them */
#define SKMT_KEY_BLOCK_HEADER_SIZE                     (8U)

#define TSIP_TLS_RSA2048_PUBLIC_ENCRYPTED_KEY_SIZE     (288U)
#define TSIP_RSA2048_PUBLIC_ENCRYPTED_KEY_SIZE         (288U)
#define TSIP_RSA2048_PRIVATE_ENCRYPTED_KEY_SIZE        (528U)

#define TSIP_ROOT_SIGNER_KEY_INDEX_STORAGE_NAME        "tsip_rootca_pub_id"
#define TSIP_CLIENT_PUBLIC_KEY_INDEX_STORAGE_NAME      "tsip_client_pub_id"
#define TSIP_CLIENT_PRIVATE_KEY_INDEX_STORAGE_NAME     "tsip_client_pri_id"

#define ROOT_SIGNER_MAX_STORED_SIZE \
    (SKMT_KEY_BLOCK_HEADER_SIZE + SKMT_WUFPK_SIZE + SKMT_IV_SIZE + \
     TSIP_TLS_RSA2048_PUBLIC_ENCRYPTED_KEY_SIZE + SKMT_CRC_SIZE)
#define CLIENT_PRIVATE_MAX_STORED_SIZE \
    (SKMT_KEY_BLOCK_HEADER_SIZE + SKMT_WUFPK_SIZE + SKMT_IV_SIZE + \
     TSIP_RSA2048_PRIVATE_ENCRYPTED_KEY_SIZE + SKMT_CRC_SIZE)

typedef struct SkmtWrappedKeyView
{
    uint8_t * pucWufpk;
    uint8_t * pucIv;
    uint8_t * pucEncryptedKey;
} SkmtWrappedKeyView_t;

#endif

typedef struct TsipProvisioningSlotInfo
{
    const char * pcCliName;
    const char * pcStorageName;
    uint32_t ulExpectedSize;
} TsipProvisioningSlotInfo_t;

static BaseType_t prvReadFile(const char * pcStorageName,
                              uint8_t * pucBuffer,
                              uint32_t ulBufferSize,
                              uint32_t * pulActualSize);
#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE)
static BaseType_t prvWriteFile(const char * pcStorageName,
                               const uint8_t * pucBuffer,
                               uint32_t ulBufferSize);
static BaseType_t prvParseSkmtWrappedKey(uint8_t * pucStoredData,
                                         uint32_t ulStoredLength,
                                         uint32_t ulEncryptedKeySize,
                                         SkmtWrappedKeyView_t * pxView);
static BaseType_t prvImportRootSignerPublicKey(void);
static BaseType_t prvLoadOrImportClientPublicKey(void);
static BaseType_t prvLoadOrImportClientPrivateKey(void);

#endif

static const TsipProvisioningSlotInfo_t xSlotInfo[TSIP_PROVISIONING_SLOT_COUNT] =
{
    { "rootca-sig", "tsip_rootca_sig_id", TSIP_PROVISIONING_ROOT_CA_SIGNATURE_SIZE },
    { "root-signer", "tsip_rootca_pub_wrapped_id", 0U },
    { "client-pub", "tsip_client_pub_wrapped_id", 0U },
    { "client-pri", "tsip_client_pri_wrapped_id", 0U },
    { "rootca-der", "tsip_rootca_der_id", 0U },
    { "kuk", "tsip_kuk_id", 108U },
    { "kuk-cbc", "tsip_kuk_cbc_id", 92U },
    { "kuk-cbc-mac", "tsip_kuk_cbc_mac_id", 92U },
};

#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE)
/* Where the last prepare failed (see tsipprov prepare): a stage number and the TSIP driver result. */
static uint32_t ulPrepareFailureStage = 0U;
static int32_t lPrepareFailureCode = 0;
#define PREPARE_FAILED(stage, code)     do { ulPrepareFailureStage = (stage); lPrepareFailureCode = (int32_t)(code); } while (0)

uint32_t ulTsipProvisioningPrepareFailureStage(void)
{
    return ulPrepareFailureStage;
}

int32_t lTsipProvisioningPrepareFailureCode(void)
{
    return lPrepareFailureCode;
}

static tsip_tls_ca_certification_public_key_index_t xRootSignerPublicKeyIndex;
static BaseType_t xRootCaTrustAnchorReady = pdFALSE;
static uint8_t ucRootSignerBlob[ROOT_SIGNER_MAX_STORED_SIZE];
static uint8_t ucClientPrivateBlob[CLIENT_PRIVATE_MAX_STORED_SIZE];

extern tsip_rsa2048_private_key_index_t rsa2048_private_key;
extern tsip_rsa2048_public_key_index_t rsa2048_public_key;

#endif

const char * pcTsipProvisioningSlotCliName(TsipProvisioningSlot_t xSlot)
{
    if ((uint32_t)xSlot >= (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        return "";
    }

    return xSlotInfo[xSlot].pcCliName;
}

const char * pcTsipProvisioningSlotStorageName(TsipProvisioningSlot_t xSlot)
{
    if ((uint32_t)xSlot >= (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        return "";
    }

    return xSlotInfo[xSlot].pcStorageName;
}

uint32_t ulTsipProvisioningSlotExpectedSize(TsipProvisioningSlot_t xSlot)
{
    if ((uint32_t)xSlot >= (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        return 0U;
    }

    return xSlotInfo[xSlot].ulExpectedSize;
}

uint32_t ulTsipProvisioningGetStoredLength(TsipProvisioningSlot_t xSlot)
{
    struct lfs_info xFileInfo;

    if ((uint32_t)xSlot >= (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        return 0U;
    }

    if (LFS_ERR_OK == LfsCommon_Stat(LfsCommon_GetLfs(), xSlotInfo[xSlot].pcStorageName, &xFileInfo))
    {
        return xFileInfo.size;
    }

    return 0U;
}

BaseType_t xTsipProvisioningReadSlot(TsipProvisioningSlot_t xSlot,
                                     uint8_t * pucBuffer,
                                     uint32_t ulBufferSize,
                                     uint32_t * pulActualSize)
{
    if ((uint32_t)xSlot >= (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        return pdFALSE;
    }

    return prvReadFile(xSlotInfo[xSlot].pcStorageName, pucBuffer, ulBufferSize, pulActualSize);
}

void vTsipProvisioningEraseSlot(TsipProvisioningSlot_t xSlot)
{
    if ((uint32_t)xSlot < (uint32_t)TSIP_PROVISIONING_SLOT_COUNT)
    {
        (void)LfsCommon_Remove(LfsCommon_GetLfs(), xSlotInfo[xSlot].pcStorageName);
    }
}

#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE)
BaseType_t xTsipProvisioningReadRootCaSignature(uint8_t * pucBuffer,
                                                uint32_t ulBufferSize,
                                                uint32_t * pulActualSize)
{
    BaseType_t xResult;
    uint32_t ulActualSize = 0U;

    xResult = xTsipProvisioningReadSlot(TSIP_PROVISIONING_SLOT_ROOT_CA_SIGNATURE,
                                        pucBuffer,
                                        ulBufferSize,
                                        &ulActualSize);
    if ((pdTRUE != xResult) || (TSIP_PROVISIONING_ROOT_CA_SIGNATURE_SIZE != ulActualSize))
    {
        return pdFALSE;
    }

    if (NULL != pulActualSize)
    {
        *pulActualSize = ulActualSize;
    }

    return pdTRUE;
}

BaseType_t xTsipProvisioningPrepareTlsRootCaTrustAnchor(void)
{
    BaseType_t xResult;
    uint32_t ulRootSignerSize = 0U;
    e_commonapi_err_t xCommonApiResult;
#if !defined(BSP_MCU_RX671)
    e_tsip_err_t xTsipResult;
#endif

    if (pdTRUE == xRootCaTrustAnchorReady)
    {
        return pdTRUE;
    }

    ulPrepareFailureStage = 0U;
    lPrepareFailureCode = 0;

    xCommonApiResult = R_Demo_Common_API_TSIP_Open(NULL, NULL);
    if (COMMONAPI_SUCCESS != xCommonApiResult)
    {
        PREPARE_FAILED(1U, xCommonApiResult);
        return pdFALSE;
    }

    vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_ROOT_CA_DER);

    xResult = prvReadFile(TSIP_ROOT_SIGNER_KEY_INDEX_STORAGE_NAME,
                          (uint8_t *)&xRootSignerPublicKeyIndex,
                          sizeof(xRootSignerPublicKeyIndex),
                          &ulRootSignerSize);
    if ((pdTRUE != xResult) || (sizeof(xRootSignerPublicKeyIndex) != ulRootSignerSize))
    {
        xResult = prvImportRootSignerPublicKey();
        if ((pdTRUE != xResult) ||
            (pdTRUE != prvWriteFile(TSIP_ROOT_SIGNER_KEY_INDEX_STORAGE_NAME,
                                    (const uint8_t *)&xRootSignerPublicKeyIndex,
                                    sizeof(xRootSignerPublicKeyIndex))))
        {
            if (0U == ulPrepareFailureStage)
            {
                PREPARE_FAILED(4U, 0);
            }
            (void)R_Demo_Common_API_TSIP_Close();
            return pdFALSE;
        }
    }

    vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_ROOT_SIGNER_PUBLIC_KEY);

    (void)R_Demo_Common_API_TSIP_Close();

    xCommonApiResult = R_Demo_Common_API_TSIP_Open(&xRootSignerPublicKeyIndex, NULL);
    if (COMMONAPI_SUCCESS != xCommonApiResult)
    {
        PREPARE_FAILED(5U, xCommonApiResult);
        return pdFALSE;
    }

#if !defined(BSP_MCU_RX671)
    /* The r_tsip_rx target of RX671 has no such function. R_TSIP_Open() above
     * has already taken the same key index on every target. */
    xTsipResult = R_TSIP_TlsRegisterCaCertificationPublicKeyIndex(TSIP_TLS_MODE_CLIENT, &xRootSignerPublicKeyIndex);
    if (TSIP_SUCCESS != xTsipResult)
    {
        return pdFALSE;
    }
#endif

    xRootCaTrustAnchorReady = pdTRUE;
    return pdTRUE;
}

BaseType_t xTsipProvisioningLoadClientRsa2048KeyPair(void)
{
    if (pdTRUE != xTsipProvisioningPrepareTlsRootCaTrustAnchor())
    {
        return pdFALSE;
    }

    return ((pdTRUE == prvLoadOrImportClientPublicKey()) &&
            (pdTRUE == prvLoadOrImportClientPrivateKey())) ? pdTRUE : pdFALSE;
}

#endif

static BaseType_t prvReadFile(const char * pcStorageName,
                              uint8_t * pucBuffer,
                              uint32_t ulBufferSize,
                              uint32_t * pulActualSize)
{
    lfs_file_t xFile;
    lfs_soff_t xFileSize;
    lfs_ssize_t xReadSize;

    if ((NULL == pcStorageName) || (NULL == pucBuffer) || (NULL == pulActualSize))
    {
        return pdFALSE;
    }

    if (LFS_ERR_OK != LfsCommon_FileOpen(LfsCommon_GetLfs(), &xFile, pcStorageName, LFS_O_RDONLY))
    {
        return pdFALSE;
    }

    xFileSize = LfsCommon_FileSize(LfsCommon_GetLfs(), &xFile);
    if ((xFileSize < 0) || ((uint32_t)xFileSize > ulBufferSize))
    {
        (void)LfsCommon_FileClose(LfsCommon_GetLfs(), &xFile);
        return pdFALSE;
    }

    xReadSize = LfsCommon_FileRead(LfsCommon_GetLfs(), &xFile, pucBuffer, (lfs_size_t)xFileSize);
    (void)LfsCommon_FileClose(LfsCommon_GetLfs(), &xFile);

    if (xReadSize != xFileSize)
    {
        return pdFALSE;
    }

    *pulActualSize = (uint32_t)xReadSize;
    return pdTRUE;
}

#if defined(TSIP_RUNTIME_PROVISIONING_ENABLE)
static BaseType_t prvWriteFile(const char * pcStorageName,
                               const uint8_t * pucBuffer,
                               uint32_t ulBufferSize)
{
    lfs_file_t xFile;
    lfs_ssize_t xWriteSize;

    if ((NULL == pcStorageName) || (NULL == pucBuffer) || (0U == ulBufferSize))
    {
        return pdFALSE;
    }

    (void)LfsCommon_Remove(LfsCommon_GetLfs(), pcStorageName);

    if (LFS_ERR_OK != LfsCommon_FileOpen(LfsCommon_GetLfs(),
                                    &xFile,
                                    pcStorageName,
                                    LFS_O_WRONLY | LFS_O_TRUNC | LFS_O_CREAT))
    {
        return pdFALSE;
    }

    xWriteSize = LfsCommon_FileWrite(LfsCommon_GetLfs(), &xFile, pucBuffer, ulBufferSize);
    (void)LfsCommon_FileClose(LfsCommon_GetLfs(), &xFile);

    return (xWriteSize == (lfs_ssize_t)ulBufferSize) ? pdTRUE : pdFALSE;
}

static BaseType_t prvParseSkmtWrappedKey(uint8_t * pucStoredData,
                                         uint32_t ulStoredLength,
                                         uint32_t ulEncryptedKeySize,
                                         SkmtWrappedKeyView_t * pxView)
{
    uint32_t ulOffset = 0U;
    uint32_t ulCompactLength = SKMT_WUFPK_SIZE + SKMT_IV_SIZE + ulEncryptedKeySize;
    uint32_t ulCompactLengthWithCrc = ulCompactLength + SKMT_CRC_SIZE;

    if ((NULL == pucStoredData) || (NULL == pxView))
    {
        return pdFALSE;
    }

    if (ulStoredLength == (ulCompactLengthWithCrc + SKMT_LEGACY_SCALAR_PLACEHOLDER_SIZE))
    {
        ulOffset = SKMT_LEGACY_SCALAR_PLACEHOLDER_SIZE;
    }
    else if (ulStoredLength == (ulCompactLengthWithCrc + SKMT_KEY_BLOCK_HEADER_SIZE))
    {
        ulOffset = SKMT_KEY_BLOCK_HEADER_SIZE;
    }
    else if ((ulStoredLength != ulCompactLengthWithCrc) && (ulStoredLength != ulCompactLength))
    {
        return pdFALSE;
    }

    pxView->pucWufpk = &pucStoredData[ulOffset];
    pxView->pucIv = &pucStoredData[ulOffset + SKMT_WUFPK_SIZE];
    pxView->pucEncryptedKey = &pucStoredData[ulOffset + SKMT_WUFPK_SIZE + SKMT_IV_SIZE];
    return pdTRUE;
}

static BaseType_t prvImportRootSignerPublicKey(void)
{
    BaseType_t xResult;
    uint32_t ulStoredLength = 0U;
    SkmtWrappedKeyView_t xWrappedKey;
    e_tsip_err_t xTsipResult;

    memset(&xRootSignerPublicKeyIndex, 0, sizeof(xRootSignerPublicKeyIndex));

    xResult = xTsipProvisioningReadSlot(TSIP_PROVISIONING_SLOT_ROOT_SIGNER_PUBLIC_KEY,
                                        ucRootSignerBlob,
                                        sizeof(ucRootSignerBlob),
                                        &ulStoredLength);
    if ((pdTRUE != xResult) ||
        (pdTRUE != prvParseSkmtWrappedKey(ucRootSignerBlob,
                                          ulStoredLength,
                                          TSIP_TLS_RSA2048_PUBLIC_ENCRYPTED_KEY_SIZE,
                                          &xWrappedKey)))
    {
        PREPARE_FAILED(2U, ulStoredLength);
        return pdFALSE;
    }

    xTsipResult = R_TSIP_GenerateTlsRsaPublicKeyIndex(xWrappedKey.pucWufpk,
                                                      xWrappedKey.pucIv,
                                                      xWrappedKey.pucEncryptedKey,
                                                      &xRootSignerPublicKeyIndex);

    if (TSIP_SUCCESS != xTsipResult)
    {
        PREPARE_FAILED(3U, xTsipResult);
    }

    return (TSIP_SUCCESS == xTsipResult) ? pdTRUE : pdFALSE;
}

#if defined(BSP_MCU_RX65N)
/* Test the uploaded wrapper itself. Do not use or persist a cached KeyIndex. */
BaseType_t xTsipProvisioningVerifyUploadedRootCa(int32_t *result)
{
    uint32_t der[2048U / sizeof(uint32_t)];
    uint32_t signature[TSIP_PROVISIONING_ROOT_CA_SIGNATURE_SIZE / sizeof(uint32_t)];
    uint32_t output[140];
    uint32_t der_len = 0U;
    uint32_t sig_len = 0U;
    mbedtls_x509_crt ca;
    mbedtls_rsa_context *rsa;
    BaseType_t verified = pdFALSE;

    if (xRootCaTrustAnchorReady ||
        !xTsipProvisioningReadSlot(TSIP_PROVISIONING_SLOT_ROOT_CA_DER,
                                  (uint8_t *)der, sizeof(der), &der_len) ||
        !xTsipProvisioningReadRootCaSignature((uint8_t *)signature, sizeof(signature), &sig_len) ||
        sig_len != sizeof(signature))
    {
        return pdFALSE;
    }
    mbedtls_x509_crt_init(&ca);
    if (mbedtls_x509_crt_parse_der(&ca, (const uint8_t *)der, der_len) != 0 ||
        mbedtls_pk_get_bitlen(&ca.pk) != 2048U || (rsa = mbedtls_pk_rsa(ca.pk)) == NULL)
    {
        goto end;
    }
    if (R_Demo_Common_API_TSIP_Open(NULL, NULL) != COMMONAPI_SUCCESS)
    {
        goto end;
    }
    if (!prvImportRootSignerPublicKey())
    {
        (void)R_Demo_Common_API_TSIP_Close();
        goto end;
    }
    (void)R_Demo_Common_API_TSIP_Close();
    if (R_Demo_Common_API_TSIP_Open(&xRootSignerPublicKeyIndex, NULL) != COMMONAPI_SUCCESS)
    {
        goto end;
    }
    if (R_TSIP_TlsRegisterCaCertificationPublicKeyIndex(TSIP_TLS_MODE_CLIENT,
                                                       &xRootSignerPublicKeyIndex) == TSIP_SUCCESS)
    {
        /* Use the same modulus and exponent offsets as the protected TLS transport. */
        uint32_t ca_addr = (uint32_t)ca.raw.p;
        uint32_t n = rsa->pubkey_n_spos - ca_addr;
        uint32_t e = rsa->pubkey_e_spos - ca_addr;
        *result = (int32_t)R_TSIP_TlsRootCertificateVerification(
            R_TSIP_TLS_PUBLIC_KEY_TYPE_RSA2048, ca.raw.p, (uint32_t)ca.raw.len,
            n + 1U, n + rsa->pubkey_n_epos - 1U,
            e, e + rsa->pubkey_e_epos - 1U, (uint8_t *)signature, output);
        verified = pdTRUE;
    }
    (void)R_Demo_Common_API_TSIP_Close();
end:
    mbedtls_x509_crt_free(&ca);
    return verified;
}
#endif

static BaseType_t prvLoadOrImportClientPublicKey(void)
{
    BaseType_t xResult;
    uint32_t ulStoredLength = 0U;
    SkmtWrappedKeyView_t xWrappedKey;
    e_tsip_err_t xTsipResult;

    xResult = prvReadFile(TSIP_CLIENT_PUBLIC_KEY_INDEX_STORAGE_NAME,
                          (uint8_t *)&rsa2048_public_key,
                          sizeof(rsa2048_public_key),
                          &ulStoredLength);
    if ((pdTRUE == xResult) && (sizeof(rsa2048_public_key) == ulStoredLength))
    {
        vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_CLIENT_PUBLIC_KEY);
        return pdTRUE;
    }

    xResult = xTsipProvisioningReadSlot(TSIP_PROVISIONING_SLOT_CLIENT_PUBLIC_KEY,
                                        ucRootSignerBlob,
                                        sizeof(ucRootSignerBlob),
                                        &ulStoredLength);
    if ((pdTRUE != xResult) ||
        (pdTRUE != prvParseSkmtWrappedKey(ucRootSignerBlob,
                                          ulStoredLength,
                                          TSIP_RSA2048_PUBLIC_ENCRYPTED_KEY_SIZE,
                                          &xWrappedKey)))
    {
        PREPARE_FAILED(6U, ulStoredLength);
        return pdFALSE;
    }

    xTsipResult = R_TSIP_GenerateRsa2048PublicKeyIndex(xWrappedKey.pucWufpk,
                                                       xWrappedKey.pucIv,
                                                       xWrappedKey.pucEncryptedKey,
                                                       &rsa2048_public_key);
    if (TSIP_SUCCESS != xTsipResult)
    {
        PREPARE_FAILED(7U, xTsipResult);
        return pdFALSE;
    }

    xResult = prvWriteFile(TSIP_CLIENT_PUBLIC_KEY_INDEX_STORAGE_NAME,
                           (const uint8_t *)&rsa2048_public_key,
                           sizeof(rsa2048_public_key));
    if (pdTRUE == xResult)
    {
        vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_CLIENT_PUBLIC_KEY);
    }

    return xResult;
}

static BaseType_t prvLoadOrImportClientPrivateKey(void)
{
    BaseType_t xResult;
    uint32_t ulStoredLength = 0U;
    SkmtWrappedKeyView_t xWrappedKey;
    e_tsip_err_t xTsipResult;

    xResult = prvReadFile(TSIP_CLIENT_PRIVATE_KEY_INDEX_STORAGE_NAME,
                          (uint8_t *)&rsa2048_private_key,
                          sizeof(rsa2048_private_key),
                          &ulStoredLength);
    if ((pdTRUE == xResult) && (sizeof(rsa2048_private_key) == ulStoredLength))
    {
        vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_CLIENT_PRIVATE_KEY);
        return pdTRUE;
    }

    xResult = xTsipProvisioningReadSlot(TSIP_PROVISIONING_SLOT_CLIENT_PRIVATE_KEY,
                                        ucClientPrivateBlob,
                                        sizeof(ucClientPrivateBlob),
                                        &ulStoredLength);
    if ((pdTRUE != xResult) ||
        (pdTRUE != prvParseSkmtWrappedKey(ucClientPrivateBlob,
                                          ulStoredLength,
                                          TSIP_RSA2048_PRIVATE_ENCRYPTED_KEY_SIZE,
                                          &xWrappedKey)))
    {
        PREPARE_FAILED(9U, ulStoredLength);
        return pdFALSE;
    }

    xTsipResult = R_TSIP_GenerateRsa2048PrivateKeyIndex(xWrappedKey.pucWufpk,
                                                        xWrappedKey.pucIv,
                                                        xWrappedKey.pucEncryptedKey,
                                                        &rsa2048_private_key);
    if (TSIP_SUCCESS != xTsipResult)
    {
        PREPARE_FAILED(10U, xTsipResult);
        return pdFALSE;
    }

    xResult = prvWriteFile(TSIP_CLIENT_PRIVATE_KEY_INDEX_STORAGE_NAME,
                           (const uint8_t *)&rsa2048_private_key,
                           sizeof(rsa2048_private_key));
    if (pdTRUE == xResult)
    {
        vTsipProvisioningEraseSlot(TSIP_PROVISIONING_SLOT_CLIENT_PRIVATE_KEY);
    }

    return xResult;
}

#endif

#endif
