"""The application reports an update as successful only after it erased the previous image.

The test compiles the product code from the flash callback to the job status, with doubles for the flash, MQTT and FreeRTOS.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.ci.tests import test_product_oss_api as host  # noqa: E402
from tools.ci.tests.test_public_signer_cli_commands import _function  # noqa: E402


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


DOUBLES = r'''
#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef int BaseType_t;
typedef int flash_err_t;
typedef uint32_t flash_block_address_t;
#define pdTRUE 1
#define pdFALSE 0
#define portMAX_DELAY 0U
#define pdMS_TO_TICKS(x) (x)
#define portYIELD_FROM_ISR(x) (void)(x)
#define LogInfo(x)
#define LogError(x)
#define RX_OTA_CFG_AREA_SIZE 0x10000U
#define RX_OTA_CFG_CF_BLK_SIZE 0x8000U
#define RX_OTA_CFG_BUF_AREA_ADDR_L 0xFFE00000U
enum {FLASH_SUCCESS, FLASH_ERR_BUSY};
enum {FLASH_INT_EVENT_ERASE_COMPLETE=1, FLASH_INT_EVENT_WRITE_COMPLETE, FLASH_INT_EVENT_BLANK, FLASH_INT_EVENT_NOT_BLANK,
      FLASH_INT_EVENT_ERR_FAILURE};
enum {FLASH_RES_BLANK, FLASH_RES_NOT_BLANK};
typedef enum {OtaPalSuccess, OtaPalEraseFailed} OtaPalStatus_t;
typedef enum {OtaPalJobDocFileCreated, OtaPalJobDocFileCreateFailed, OtaPalNewImageBootFailed, OtaPalNewImageBooted,
              OtaPalNewImageSameVersionSelfTestOK, OtaPalNewImageSameVersionSelfTestNG, OtaPalJobDocParseFailed,
              OtaPalJobDocProcessingStateInvalid} OtaPalJobDocProcessingResult_t;
enum {OtaAgentEventRequestFileBlock, OtaAgentEventRequestJobDocument, OtaAgentStateCreatingFile};
typedef struct {int eventId; void *jobEvent;} OtaEventMsg_t;
static struct {uint32_t status;} update_data_flash_control_block;
static int g_blank_check_result, xSemaphoreFlashAccess, jobFields, otaAgentState;
static jmp_buf reset;
static BaseType_t trial;
static int eraseReturns, eraseEvent;
static unsigned successes, failures, confirmed, gaveUp;
static OtaPalJobDocProcessingResult_t job;
void flashing_callback(void *event);
static void xSemaphoreTake(int semaphore, unsigned wait) {(void)semaphore;(void)wait;}
static void xSemaphoreGive(int semaphore) {(void)semaphore;}
static void xSemaphoreGiveFromISR(int semaphore, BaseType_t *woken) {(void)semaphore;(void)woken;}
static void vTaskDelay(unsigned ticks) {(void)ticks;}
static flash_err_t R_FLASH_Erase(flash_block_address_t address, uint32_t blocks) {
    uint32_t event = (uint32_t)eraseEvent;
    (void)address; (void)blocks;
    if (FLASH_SUCCESS == eraseReturns) { flashing_callback(&event); }
    return eraseReturns;
}
static BaseType_t prvEnsureFlashResources(void) {return pdTRUE;}
static BaseType_t prvWaitForFlashQueueDrained(void) {return pdTRUE;}
static BaseType_t OtaTrial_IsRunning(void) {return trial;}
static void OtaTrial_Confirm(void) {confirmed++; trial = pdFALSE;}
static void OtaTrial_GiveUp(void) {gaveUp++; longjmp(reset, 1);}
static void OtaSendEvent_FreeRTOS(OtaEventMsg_t *event) {(void)event;}
static bool sendSuccessMessage(void) {successes++; return true;}
static bool sendFailedMessage(void) {failures++; return true;}
static void otaPal_ResetDevice(int *fields) {(void)fields;}
static OtaPalJobDocProcessingResult_t receivedJobDocumentHandler(void *event) {(void)event; return job;}
static BaseType_t prvEraseBufferArea(void);
static void deleteBufferArea(void) {(void)prvEraseBufferArea();}
'''

MAIN = r'''
static void run(OtaPalJobDocProcessingResult_t result, BaseType_t onTrial, int returns, int event) {
    job = result; trial = onTrial; eraseReturns = returns; eraseEvent = event;
    successes = failures = confirmed = gaveUp = 0U;
    if (0 == setjmp(reset)) { received_job_document(); }
}
int main(void) {
    /* The erase works: the update is permanent, and AWS hears of the success. */
    run(OtaPalNewImageBooted, pdTRUE, FLASH_SUCCESS, FLASH_INT_EVENT_ERASE_COMPLETE);
    assert(1U == confirmed && 1U == successes && 0U == gaveUp);
    /* The erase does not start. */
    run(OtaPalNewImageBooted, pdTRUE, FLASH_ERR_BUSY, 0);
    assert(0U == confirmed && 0U == successes && 1U == gaveUp);
    /* The erase starts, and the flash reports an error later. */
    run(OtaPalNewImageBooted, pdTRUE, FLASH_SUCCESS, FLASH_INT_EVENT_ERR_FAILURE);
    assert(0U == confirmed && 0U == successes && 1U == gaveUp);
    /* Another answer of AWS than the job of this update. */
    run(OtaPalJobDocProcessingStateInvalid, pdTRUE, FLASH_ERR_BUSY, 0);
    assert(0U == confirmed && 0U == successes && 1U == gaveUp);
    /* No trial: the boot loader has no previous image to return to. */
    run(OtaPalNewImageBooted, pdFALSE, FLASH_SUCCESS, FLASH_INT_EVENT_ERASE_COMPLETE);
    assert(0U == confirmed && 1U == successes && 0U == gaveUp);
    return 0;
}
'''


@unittest.skipUnless(host.GCC or host.MSVC, "Host C compiler required")
class CommitTests(unittest.TestCase):
    def program(self):
        demo, port = read("Demos/OtaOverMqtt/OtaOverMqttDemo.c"), read("Common/ports/ota_pal/ota_pal.c")
        states = re.findall(r"^#define DATA_FLASH_UPDATE_STATE_\w+\s+\(\d+\)", read("Common/common_api/r_common_api_flash.h"), re.M)
        start = demo.index("OtaPalJobDocProcessingResult_t JobResult = ")
        handler = demo[start:demo.index("case OtaAgentEventRequestFileBlock:", start)]
        return "\n".join((
            *states, DOUBLES,
            _function(read("Common/common_api/r_common_api_flash.c"), r"void\s+flashing_callback\s*\(void \*event\)"),
            _function(port, r"static\s+BaseType_t\s+prvEraseBufferArea\s*\(void\)"),
            _function(port, r"OtaPalStatus_t\s+otaPal_CommitImage\s*\(void\)"),
            _function(demo, r"static\s+void\s+rollBackOldFirmware\s*\(void\)"),
            "static void received_job_document(void) {\nOtaEventMsg_t recvEvent = {0}, nextEvent = {0};\nswitch (0) {\ncase 0:;",
            handler, "}\n}", MAIN))

    def test_a_failed_erase_is_not_a_success(self):
        host.ProductApiTests.compile_run(self, self.program())

    def test_the_test_finds_each_missing_check(self):
        program = self.program()
        for name, pattern, new in (
                ("job status", r"if \(false == committed\)(\s*\{\s*/\* The boot loader can)", r"if (false)\1"),
                ("flash callback", r"\(DATA_FLASH_UPDATE_STATE_ERROR != update_data_flash_control_block\.status\)", "(1)")):
            with self.subTest(name):
                broken, count = re.subn(pattern, new, program)
                self.assertEqual(1, count)
                with self.assertRaises(AssertionError):
                    host.ProductApiTests.compile_run(self, broken)


if __name__ == "__main__":
    unittest.main()
