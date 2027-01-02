/* Compiled only in the test images that define RXCI_RECONNECT. */
#include "platform.h"
#include "pkcs11_helpers.h"
#if defined(BSP_MCU_RX65N)
/* The cellular module has the IP stack: no network ID, and no DHCP. */
#include "rx65n_link_cycle.h"
#define rxciIN_NETWORK(id) (1)
#define rxciWAIT_MS (300000U)
#else
#include "FreeRTOS_IP.h"
#include "FreeRTOS_Routing.h"
#include "freertos_network_id.h"
#define rxciIN_NETWORK(id) (ulFreeRTOSNetworkId() == (id))
#define rxciWAIT_MS (90000U)
#if defined(BSP_MCU_RX671)
#include "rx671_link_cycle.h"
#else
#include "rx72n_link_cycle.h"
#endif
#endif

static char cExpectedTopic[mqttexampleOUTPUT_TOPIC_BUFFER_LENGTH];
static char cExpectedPayload[mqttexampleSTRING_BUFFER_LENGTH];
static volatile BaseType_t xLoopbackReceived;
/* See mqtt_agent_task.c. */
extern volatile uint32_t ulRxciResubscribed;
#ifndef BSP_MCU_RX65N
/* See rxci_reconnect_dhcp.h. */
volatile BaseType_t xRxciDhcpStopped = pdTRUE;
#endif

static void prvMatchLoopback(const MQTTPublishInfo_t *msg)
{
    taskENTER_CRITICAL();
    if (!msg->retain && cExpectedPayload[0] != 0 &&
        msg->topicNameLength == strlen(cExpectedTopic) &&
        msg->payloadLength == strlen(cExpectedPayload) &&
        memcmp(msg->pTopicName, cExpectedTopic, msg->topicNameLength) == 0 &&
        memcmp(msg->pPayload, cExpectedPayload, msg->payloadLength) == 0)
    {
        xLoopbackReceived = pdTRUE;
    }
    taskEXIT_CRITICAL();
}

/* Wait for a network, an MQTT connection and its subscription, and exchange a fresh message over them. The broker does
 * not return a message that it receives before it has subscribed the board again. */
static BaseType_t prvExchange(char *topic, size_t length, uint32_t run, unsigned long number,
                              uint32_t network, uint32_t generation)
{
    MQTTAgentConnectionInfo_t connection;
    char payload[mqttexampleSTRING_BUFFER_LENGTH];
    TickType_t start = xTaskGetTickCount();
    int size;

    (void)network;
    while (!rxciIN_NETWORK(network) ||
           xGetMQTTAgentConnectionInfo(&connection) != pdPASS ||
           connection.ulConnectionGeneration != generation ||
           (generation > 1 && ulRxciResubscribed != generation))
    {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(rxciWAIT_MS)) return pdFAIL;
        vTaskDelay(pdMS_TO_TICKS(100U));
    }

    size = snprintf(payload, sizeof(payload), "RX263-%08lx-%lu", (unsigned long)run, number);
    if (size <= 0 || (size_t)size >= sizeof(payload)) return pdFAIL;
    taskENTER_CRITICAL();
    memcpy(cExpectedTopic, topic, length + 1);
    memcpy(cExpectedPayload, payload, (size_t)size + 1);
    xLoopbackReceived = pdFALSE;
    taskEXIT_CRITICAL();

    configPRINTF(("RX263 PUB %s\n", payload));
    if (prvPublishToTopic(MQTTQoS1, topic, length, (uint8_t *)payload, (size_t)size, 0) != MQTTSuccess)
        return pdFAIL;
    configPRINTF(("RX263 ACK %s\n", payload));
    /* The broker's loopback can precede PUBACK. */
    start = xTaskGetTickCount();
    while (!xLoopbackReceived)
    {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(15000U)) return pdFAIL;
        vTaskDelay(pdMS_TO_TICKS(50U));
    }
    if (!rxciIN_NETWORK(network) ||
        xGetMQTTAgentConnectionInfo(&connection) != pdPASS ||
        connection.ulConnectionGeneration != generation) return pdFAIL;
    configPRINTF(("RX263 RX %s\n", payload));
    return pdPASS;
}

#ifndef BSP_MCU_RX65N
/* Use the lease until 10 s before its end, while the DHCP server is stopped. */
static BaseType_t prvWaitForLeaseEnd(void)
{
    const DHCPData_t *dhcp = &FreeRTOS_FirstEndPoint(NULL)->xDHCPData;
    TickType_t start = xTaskGetTickCount();

    while (xTaskGetTickCount() - dhcp->xLeaseStart < pdMS_TO_TICKS(110000U))
    {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(130000U)) return pdFAIL;
        vTaskDelay(pdMS_TO_TICKS(100U));
    }
    return pdPASS;
}

static BaseType_t prvStopDhcp(char *topic, size_t length, uint32_t run)
{
    MQTTAgentConnectionInfo_t connection;
    TickType_t start;

    xRxciDhcpStopped = pdTRUE;
    configPRINTF(("RX263 STOP\n"));
    if (prvWaitForLeaseEnd() != pdPASS) return pdFAIL;
    /* The same network and the same connection. */
    if (prvExchange(topic, length, run, 5, 6, 5) != pdPASS) return pdFAIL;

    /* The lease ends. Start the DHCP server when the connection is closed. */
    start = xTaskGetTickCount();
    while (ulFreeRTOSNetworkId() == 6 || xGetMQTTAgentConnectionInfo(&connection) == pdPASS)
    {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(30000U)) return pdFAIL;
        vTaskDelay(pdMS_TO_TICKS(50U));
    }
    xRxciDhcpStopped = pdFALSE;
    return prvExchange(topic, length, run, 6, 7, 6);
}
#endif

/* Network 1 had the default IP address, because the DHCP server was stopped at the start. */
static BaseType_t prvRunReconnectTest(char *topic, size_t length)
{
    uint32_t run;
    unsigned long cycle;
    if (length >= sizeof(cExpectedTopic) || xPkcs11GenerateRandomNumber((uint8_t *)&run, sizeof(run)) != pdPASS)
        return pdFAIL;

    for (cycle = 0; cycle <= 4; cycle++)
    {
        /* The last cycle is short, like moving the cable to another LAN. */
        if (cycle && prvCycleLink(cycle, cycle == 4 ? 3000U : rxciHOLD_MS(cycle)) != pdPASS) return pdFAIL;
        if (prvExchange(topic, length, run, cycle, cycle + 2, cycle + 1) != pdPASS) return pdFAIL;
    }
#ifdef BSP_MCU_RX65N
    return pdPASS;
#else
    return prvStopDhcp(topic, length, run);
#endif
}
