"""Exercise the real PKCS #11 random number helper with a stub PKCS #11 module."""
import unittest

from tools.ci.tests import test_product_oss_api as host


@unittest.skipUnless(host.GCC or host.MSVC, "Host C compiler required")
class Pkcs11RandomTests(unittest.TestCase):
    def test_every_opened_session_is_closed(self):
        headers = {
            "FreeRTOS.h": (
                "#include <stddef.h>\n#include <stdint.h>\n"
                "typedef long BaseType_t;\n#define pdPASS 1\n#define pdFAIL 0\n"
            ),
            "core_pkcs11_config.h": "#define LogError(message) ((void)0)\n",
            "pkcs11.h": "",
            "core_pkcs11.h": (
                "#ifndef CORE_PKCS11_H\n#define CORE_PKCS11_H\n"
                "typedef unsigned long CK_RV, CK_ULONG, CK_SESSION_HANDLE;\n"
                "typedef unsigned char CK_BYTE;\n"
                "typedef struct\n{\n"
                "    CK_RV (*C_GenerateRandom)(CK_SESSION_HANDLE, CK_BYTE *, CK_ULONG);\n"
                "    CK_RV (*C_CloseSession)(CK_SESSION_HANDLE);\n"
                "} CK_FUNCTION_LIST, *CK_FUNCTION_LIST_PTR;\n"
                "#define CKR_OK 0UL\n#define CKR_FUNCTION_FAILED 6UL\n#define CK_INVALID_HANDLE 0UL\n"
                "CK_RV C_GetFunctionList(CK_FUNCTION_LIST_PTR *);\n"
                "CK_RV xInitializePkcs11Session(CK_SESSION_HANDLE *);\n"
                "#endif\n"
            ),
        }
        host.ProductApiTests().compile_run(
            r"""
#include <assert.h>
#include <string.h>
#include "core_pkcs11.h"
#include "Demos/common/pkcs11_helpers/pkcs11_helpers.h"

static CK_RV open_result, generate_result, close_result;
static unsigned int generate_calls, close_calls;

static CK_RV generate(CK_SESSION_HANDLE session, CK_BYTE *output, CK_ULONG length)
{
    assert(session == 7);
    generate_calls++;
    if (CKR_OK == generate_result)
    {
        memset(output, 0x5a, length);
    }
    return generate_result;
}

static CK_RV close_session(CK_SESSION_HANDLE session)
{
    assert(session == 7);
    close_calls++;
    return close_result;
}

static CK_FUNCTION_LIST functions = {generate, close_session};

CK_RV C_GetFunctionList(CK_FUNCTION_LIST_PTR *list)
{
    *list = &functions;
    return CKR_OK;
}

CK_RV xInitializePkcs11Session(CK_SESSION_HANDLE *session)
{
    if (CKR_OK == open_result)
    {
        *session = 7;
    }
    return open_result;
}

static void check(CK_RV open, CK_RV generated, CK_RV closed,
                  BaseType_t expected, unsigned int expected_generate, unsigned int expected_close)
{
    uint8_t output[4] = {0};

    open_result = open;
    generate_result = generated;
    close_result = closed;
    generate_calls = 0;
    close_calls = 0;
    assert(xPkcs11GenerateRandomNumber(output, sizeof(output)) == expected);
    assert(generate_calls == expected_generate);
    assert(close_calls == expected_close);
}

int main(void)
{
    check(CKR_OK, CKR_OK, CKR_OK, pdPASS, 1, 1);
    check(CKR_OK, CKR_FUNCTION_FAILED, CKR_OK, pdFAIL, 1, 1);
    check(CKR_OK, CKR_OK, CKR_FUNCTION_FAILED, pdFAIL, 1, 1);
    check(CKR_OK, CKR_FUNCTION_FAILED, CKR_FUNCTION_FAILED, pdFAIL, 1, 1);
    check(CKR_FUNCTION_FAILED, CKR_OK, CKR_OK, pdFAIL, 0, 0);
    return 0;
}
""",
            headers=headers,
            extra_sources=[host.ROOT / "Demos/common/pkcs11_helpers/pkcs11_helpers.c"],
        )
