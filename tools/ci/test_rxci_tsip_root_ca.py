"""Exercise the real root CA key check of the TSIP TLS transport with a stub Mbed TLS."""
from pathlib import Path
import unittest

from tools.ci.tests import test_product_oss_api as host


TRANSPORT = Path("Middleware/network_transport/using_mbedtls_pkcs11_with_tsip/transport_mbedtls_pkcs11_with_tsip.c")


@unittest.skipUnless(host.GCC or host.MSVC, "Host C compiler required")
class TsipRootCaTests(unittest.TestCase):
    def test_only_a_modulus_of_exactly_2048_bits_is_accepted(self):
        source = (host.ROOT / TRANSPORT).read_text(encoding="utf-8", errors="replace")
        signature = "static BaseType_t prvIsRsa2048("
        check = signature + source.split(signature, 1)[1].split("\n}\n", 1)[0] + "\n}\n"
        # The TSIP reads the root CA only after this check.
        before, after = source.split("if( prvIsRsa2048( p_tmprsa ) == pdFALSE )", 1)
        self.assertNotIn("R_TSIP_TlsRootCertificateVerification(", before)
        self.assertIn("R_TSIP_TlsRootCertificateVerification(", after)
        host.ProductApiTests().compile_run(
            r"""
#include <assert.h>
#include <stddef.h>

typedef long BaseType_t;
#define pdTRUE 1
#define pdFALSE 0
#define MBEDTLS_PRIVATE(member) private_##member
typedef struct { size_t bits; } mbedtls_mpi;
typedef struct { mbedtls_mpi MBEDTLS_PRIVATE(N); } mbedtls_rsa_context;

static size_t mbedtls_mpi_bitlen(const mbedtls_mpi *value)
{
    return value->bits;
}

""" + check + r"""
int main(void)
{
    /* 2041 to 2047 bits also take 256 bytes. */
    static const size_t refused[] = {0, 1024, 2040, 2041, 2047, 2049, 4096};
    mbedtls_rsa_context key = {{2048}};
    size_t index;

    assert(prvIsRsa2048(&key) == pdTRUE);
    assert(prvIsRsa2048(NULL) == pdFALSE);
    for (index = 0; index < sizeof(refused) / sizeof(refused[0]); index++)
    {
        key.MBEDTLS_PRIVATE(N).bits = refused[index];
        assert(prvIsRsa2048(&key) == pdFALSE);
    }
    return 0;
}
""")
