/* Compiled only in the dedicated RX72N software TLS 1.2 test image. */
#include "FreeRTOS_IP.h"
#include "onchip_rx_ether/freertos_ip_hook.h"
#include "rx72n_link_cycle.h"

static char cExpectedTopic[mqttexampleOUTPUT_TOPIC_BUFFER_LENGTH];
static char cExpectedPayload[mqttexampleSTRING_BUFFER_LENGTH];
static volatile BaseType_t xLoopbackReceived;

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

static BaseType_t prvRunReconnectTest(char *topic, size_t length)
{
    MQTTAgentConnectionInfo_t connection;
    uint32_t run;
    unsigned long cycle;
    if (length >= sizeof(cExpectedTopic) || xApplicationGetRandomNumber(&run) != pdTRUE)
        return pdFAIL;

    for (cycle = 0; cycle <= 4; cycle++)
    {
        TickType_t start;
        char payload[mqttexampleSTRING_BUFFER_LENGTH];
        int size;
        /* The last cycle is as short as moving the cable to another LAN. */
        if (cycle && prvCycleLink(cycle, cycle == 4 ? 3000U : 20100U) != pdPASS) return pdFAIL;
        start = xTaskGetTickCount();
        while (ulEthernetNetworkId() != cycle + 1 ||
               xGetMQTTAgentConnectionInfo(&connection) != pdPASS ||
               connection.ulConnectionGeneration != cycle + 1)
        {
            if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(90000U)) return pdFAIL;
            vTaskDelay(pdMS_TO_TICKS(100U));
        }

        size = snprintf(payload, sizeof(payload), "RX263-%08lx-%lu", (unsigned long)run, cycle);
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
        if (ulEthernetNetworkId() != cycle + 1 ||
            xGetMQTTAgentConnectionInfo(&connection) != pdPASS ||
            connection.ulConnectionGeneration != cycle + 1) return pdFAIL;
        configPRINTF(("RX263 RX %s\n", payload));
    }
    return pdPASS;
}
