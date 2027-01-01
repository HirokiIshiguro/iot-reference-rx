"""RX72N MQTT reconnect: opt-in build, UART ordering and negative cases."""
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxci
import rxci_build
from rxci_reconnect import ReconnectTrace
from test_rxci_tls_version import commands_of


def transcript():
    lines = ["RX263 START", "RX263 UP 1", "IP Address: 192.0.2.114", "RX263 DOWN 1"]
    for i in range(5):
        if i:
            lines += [f"RX263 HOLD {i}", f"RX263 DOWN {i + 1}", f"RX263 DISCONNECTED {i}",
                      f"RX263 RESTORE {i}"]
        lines += ["RX263 DHCP", f"RX263 UP {i + 2}", "IP Address: 192.0.2.4",
                  "(Network connection 1234) TLS handshake successful: version TLSv1.2",
                  f"RX263 MQTT {i + 1}"]
        if i == 0:
            lines.append("RX263 SUB")
        lines += [f"RX263 {k} RX263-cafebabe-{i}" for k in ("PUB", "ACK", "RX")]
    lines += ["RX263 STOP", "DHCP: lease not renewed, 29 s left"]
    lines += [f"RX263 {k} RX263-cafebabe-5" for k in ("PUB", "ACK", "RX")]
    lines += ["RX263 DOWN 6", "RX263 DISCONNECTED 5", "RX263 DHCP", "RX263 UP 7",
              "(Network connection 1234) TLS handshake successful: version TLSv1.2", "RX263 MQTT 6"]
    lines += [f"RX263 {k} RX263-cafebabe-6" for k in ("PUB", "ACK", "RX")]
    return lines + ["RX263 PASS"]


def result(lines):
    trace = ReconnectTrace()
    for line in lines:
        trace.feed("12 345 [PUBSUB] " + line)
    return trace


class ReconnectTests(unittest.TestCase):
    def test_complete_single_boot(self):
        trace = result(transcript())
        self.assertTrue(trace.passed, trace.error)

    def test_only_the_first_connection_may_be_repeated(self):
        lines = transcript()
        tls = [i for i, line in enumerate(lines) if "TLS handshake" in line]
        for number, i in enumerate(tls):
            with self.subTest(number=number):
                self.assertEqual(number == 0, result(lines[:i] + [lines[i]] + lines[i:]).passed)

    def test_no_early_pass_or_missing_evidence(self):
        lines = transcript()
        for i, line in enumerate(lines):
            with self.subTest(i=i, line=line):
                self.assertFalse(result(lines[:i]).passed)
                if not line.startswith(("IP Address", "DHCP: ")):
                    self.assertFalse(result(lines[:i] + lines[i + 1:]).passed)

    def test_wrong_session_payload_order_reset_or_tls(self):
        for value, wrong in [
                ("UP 3", "UP 2"), ("STOP", "DHCP"), ("MQTT 3", "MQTT 2"), ("HOLD 3", "HOLD 2"),
                ("RX RX263-cafebabe-2", "RX RX263-cafebabe-1"),
                ("ACK RX263-cafebabe-1", "ACK RX263-deadbeef-1"),
                ("TLSv1.2", "TLSv1.3"), ("DOWN 2", "FAIL"), ("DOWN 3", "START")]:
            with self.subTest(wrong=wrong):
                self.assertFalse(result([s.replace(value, wrong) for s in transcript()]).passed)
        for line in ("BootLoader", "jump to user program", "software reset", "RX263 START",
                     "RX263 FAIL PHY", "RX263 DOWN 1"):
            self.assertFalse(result(transcript()[:15] + [line] + transcript()[15:]).passed)
        lines = transcript()
        lines[-2], lines[-3] = lines[-3], lines[-2]
        self.assertFalse(result(lines).passed)

    def test_baseline_logs_cannot_pass(self):
        self.assertFalse(result(["IP Address: 192.0.2.2", "Successfully subscribed to topic",
                                 "Successfully sent QoS 1", "Incoming PUBLISH received on topic $aws/things/",
                                 "RX263 PASS"]).passed)

    def test_exact_job_uses_isolated_application_and_existing_mqtt_recipe(self):
        registry = rxci.load_registry()
        name = "rx72n:sw:tls12:reconnect"
        build = "build rx72n/software/reconnect"
        for profile, tested, built in (("smoke", False, False), ("build", False, True), ("full", True, True)):
            jobs, _ = rxci.child_pipeline(registry, profile, "", 1)
            self.assertEqual((tested, built), (name in jobs, build in jobs), profile)
        jobs, _ = rxci.child_pipeline(registry, "full", "^rx72n:sw:tls12:mqtt$", 1)
        self.assertNotIn(build, jobs)
        jobs, summary = rxci.child_pipeline(registry, "full", f"^{name}$", 1)
        self.assertEqual(summary["tests"], [name])
        self.assertEqual([need["job"] for need in jobs[name]["needs"]], ["build rx72n/common", build])
        self.assertEqual(jobs[name]["resource_group"], registry["boards"]["rx72n"]["resource_group"])
        self.assertFalse(jobs[name]["interruptible"])
        test = next(t for t in registry["tests"] if t["name"] == name)
        observe = commands_of(test, registry)[-1]
        self.assertIn("--reconnect", observe)
        self.assertEqual(observe[observe.index("--require-tls-version") + 1], "TLSv1.2")
        baseline = next(t for t in registry["tests"] if t["name"] == "rx72n:sw:tls12:mqtt")
        self.assertNotIn("--reconnect", commands_of(baseline, registry)[-1])

    def test_compiler_switch_only_for_test_build(self):
        for variant in ("rx72n/software/reconnect", "rx72n/software/app", "rx72n/tsip-tls12/app",
                        "rx72n/compat-tls12/app"):
            with self.subTest(variant=variant), mock.patch.object(rxci_build, "workspace"), \
                    mock.patch.object(rxci_build, "cleanup"), mock.patch.object(rxci_build, "publish"), \
                    mock.patch.object(rxci_build, "run") as run, mock.patch.object(rxci_build, "ROOT", Path("dummy")), \
                    mock.patch.object(rxci_build, "application_release", return_value=1):
                rxci_build.build_from_source(rxci.load_registry(), variant, Path("out"))
                self.assertEqual("-MqttReconnectTest" in run.call_args_list[0].args[0], variant.endswith("/reconnect"))

class FirmwareTests(unittest.TestCase):
    def test_phy_restore_and_exact_loopback(self):
        from tools.ci.tests import test_product_oss_api as host
        if not (host.GCC or host.MSVC):
            self.skipTest("Host C compiler required")
        host.ProductApiTests().compile_run(r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define appmainMQTT_PUBSUB_TASK_PRIORITY 1
#define configMAX_PRIORITIES 7
#define ETHER_CFG_NON_BLOCKING 0
#define PHY_REG_CONTROL 0
#define PHY_REG_STATUS 1
#define PHY_CONTROL_RESET 32768
#define PHY_CONTROL_POWER_DOWN 2048
#define PHY_STATUS_LINK_UP 4
#define ETHER_SUCCESS 0
#define pdPASS 1
#define pdFAIL 0
#define pdTRUE 1
#define pdFALSE 0
#define configASSERT(x) assert(x)
#define configPRINTF(x) ((void)0)
#define pdMS_TO_TICKS(x) (x)
#define taskENTER_CRITICAL() ((void)0)
#define taskEXIT_CRITICAL() ((void)0)
#define MQTTQoS1 1
#define MQTTSuccess 0
#define mqttexampleOUTPUT_TOPIC_BUFFER_LENGTH 128
#define mqttexampleSTRING_BUFFER_LENGTH 100
typedef int BaseType_t;
typedef unsigned TickType_t;
typedef struct { unsigned long ulConnectionGeneration; } MQTTAgentConnectionInfo_t;
typedef struct { int retain; size_t topicNameLength, payloadLength;
                 char *pTopicName; uint8_t *pPayload; } MQTTPublishInfo_t;
static unsigned tick, generation=1, held, locked, publishes, fault, stale;
static uint16_t control=4096;
static void vTaskSuspendAll(void){assert(!locked);locked=1;}
static int xTaskResumeAll(void){assert(locked);locked=0;return 0;}
static unsigned xTaskGetTickCount(void){return tick;}
static void vTaskDelay(unsigned ms){
    assert(!locked);tick+=ms;
    if(ms==20100 || ms==3000){assert(control==6144);held++;generation++;}
}
static int R_ETHER_ReadPHY(int ch,int reg,uint16_t *v){
    assert(locked && !ch);*v=reg ? (fault ? 4 : 0) : control;return 0;
}
static int R_ETHER_WritePHY(int ch,int reg,uint16_t v){
    assert(locked && !ch && !reg);control=v;return 0;
}
static int xApplicationGetRandomNumber(uint32_t *n){*n=0x1234;return 1;}
static unsigned lease,leases;
/* Without a reply the lease of 120 s ends. With a reply there is a new network. */
static int lost(void);
static unsigned ulEthernetNetworkId(void){return lost() ? 0 : generation+1;}
static int xGetMQTTAgentConnectionInfo(MQTTAgentConnectionInfo_t *c){
    if(lost())return pdFAIL;
    c->ulConnectionGeneration=generation;return pdPASS;
}
static int prvPublishToTopic(int,char*,size_t,uint8_t*,size_t,int);
typedef struct { TickType_t xLeaseStart; } DHCPData_t;
typedef struct { DHCPData_t xDHCPData; } NetworkEndPoint_t;
static NetworkEndPoint_t endpoint;
static NetworkEndPoint_t *FreeRTOS_FirstEndPoint(void *i){(void)i;return &endpoint;}
#include "Demos/SimplePubSub/rx72n_reconnect.inc"
static int lost(void){
    if(tick-lease>=120000){
        if(xRxciDhcpStopped)return 1;
        generation++;leases++;
    }
    if(!xRxciDhcpStopped)endpoint.xDHCPData.xLeaseStart=lease=tick;
    return 0;
}
static int prvPublishToTopic(int qos,char *topic,size_t n,uint8_t *payload,size_t size,int retries){
    MQTTPublishInfo_t msg={1,n,size,topic,payload};
    assert(qos==1 && !retries);
    publishes++;
    prvMatchLoopback(&msg);assert(!xLoopbackReceived);
    msg.retain=0;msg.topicNameLength--;prvMatchLoopback(&msg);assert(!xLoopbackReceived);
    msg.topicNameLength=n;
    if(stale)payload[size-1]='9';
    prvMatchLoopback(&msg);
    return MQTTSuccess;
}
int main(void){
    assert(prvRunReconnectTest("topic",5)==pdPASS);
    assert(held==4 && publishes==7 && leases==1 && generation==6 && control==4096 && !locked);
    fault=1;assert(prvCycleLink(1,20100)==pdFAIL);assert(control==4096 && !locked);
    generation=1;stale=1;
    assert(prvRunReconnectTest("topic",5)==pdFAIL);
    assert(held==4);
    return 0;
}
""",headers={name: "" for name in ("FreeRTOS_IP.h","FreeRTOS_Routing.h","platform.h","r_ether_rx_if.h",
                                      "onchip_rx_ether/freertos_ip_hook.h")})
