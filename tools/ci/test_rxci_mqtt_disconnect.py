"""The MQTT agent ends its loop when the broker closes the connection, also while no task has a command for it.

The test compiles the callback of the product with doubles of coreMQTT: the check job has no submodules.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.ci.tests import test_product_oss_api as host  # noqa: E402
from tools.ci.tests.test_public_signer_cli_commands import _function  # noqa: E402

SOURCE = (ROOT / "Demos/mqtt_agent/mqtt_agent_task.c").read_text(encoding="utf-8")

DOUBLES = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define LogWarn(x)
#define MQTT_PACKET_TYPE_PUBACK 0x40
#define MQTT_PACKET_TYPE_DISCONNECT 0xE0
typedef struct {size_t index;} MQTTContext_t;
typedef struct {unsigned char type;} MQTTPacketInfo_t;
typedef int MQTTDeserializedInfo_t, MQTTSuccessFailReasonCode_t, MQTTPropBuilder_t;
typedef bool (*MQTTEventCallback_t)(MQTTContext_t *, MQTTPacketInfo_t *, MQTTDeserializedInfo_t *, MQTTSuccessFailReasonCode_t *,
                                    MQTTPropBuilder_t *, MQTTPropBuilder_t *);
static unsigned agentCalls;
static bool agent(MQTTContext_t *context, MQTTPacketInfo_t *packet, MQTTDeserializedInfo_t *info, MQTTSuccessFailReasonCode_t *reason,
                  MQTTPropBuilder_t *send, MQTTPropBuilder_t *get) {
    (void)context; (void)packet; (void)info; (void)reason; (void)send; (void)get;
    agentCalls++;
    return true;
}
static MQTTEventCallback_t xAgentEventCallback = agent;
'''

MAIN = r'''
int main(void) {
    MQTTContext_t context = {4U};
    MQTTPacketInfo_t packet = {MQTT_PACKET_TYPE_PUBACK};
    assert(prvMQTTEventCallback(&context, &packet, NULL, NULL, NULL, NULL));
    assert(1U == agentCalls && 4U == context.index);
    /* An error for MQTT_ProcessLoop, and the next session does not read the packet again. */
    packet.type = MQTT_PACKET_TYPE_DISCONNECT;
    assert(!prvMQTTEventCallback(&context, &packet, NULL, NULL, NULL, NULL));
    assert(0U == context.index);
    return 0;
}
'''


class DisconnectTests(unittest.TestCase):
    @unittest.skipUnless(host.GCC or host.MSVC, "Host C compiler required")
    def test_a_disconnect_is_an_error_and_other_packets_go_to_the_agent(self):
        callback = _function(SOURCE, r"static bool prvMQTTEventCallback\([^{;]*\)")
        host.ProductApiTests.compile_run(self, "\n".join((DOUBLES, callback, MAIN)))

    def test_the_callback_replaces_the_one_of_the_agent(self):
        init = _function(SOURCE, r"static MQTTStatus_t prvMQTTInit\(void\)")
        self.assertRegex(init, re.compile(
            r"MQTTAgent_Init\(.*"
            r"xAgentEventCallback = xGlobalMqttAgentContext\.mqttContext\.appCallback;\s*"
            r"xGlobalMqttAgentContext\.mqttContext\.appCallback = prvMQTTEventCallback;", re.S))


if __name__ == "__main__":
    unittest.main()
