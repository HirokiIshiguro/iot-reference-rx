/* Stand-alone RX72N Ethernet receive test. No application traffic after DHCP. */
#include <string.h>
#include "timing.h"
#include "platform.h"
#include "FreeRTOS.h"
#include "task.h"
#include "FreeRTOS_IP.h"
#include "iot_logging_task.h"
#include "serial.h"
#include "Pin.h"
#include "r_sci_rx_if.h"

extern void CLI_Support_Settings(void);
static char output[SCI_CFG_CH5_TX_BUFSIZ * 5];
char *txBuffer = output;

void vOutputString(const char *message)
{
    vSerialPutString((const signed char *)message, (unsigned short)strlen(message));
}

/* Test-only PRNG for DHCP transaction IDs. No cryptographic provider. */
uint32_t ulRand(void)
{
    static uint32_t state = 0x72A258UL;
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state;
}

BaseType_t xApplicationGetRandomNumber(uint32_t *number)
{
    *number = ulRand();
    return pdTRUE;
}

uint32_t ulApplicationGetNextSequenceNumber(uint32_t src, uint16_t sport,
                                           uint32_t dst, uint16_t dport)
{
    (void)src; (void)sport; (void)dst; (void)dport;
    return ulRand();
}

const char *pcApplicationHostnameHook(void)
{
    return "rx72n-plustcp";
}

void vApplicationMallocFailedHook(void)
{
    vAssertCalled();
}

void vApplicationStackOverflowHook(TaskHandle_t task, char *name)
{
    (void)task;
    (void)name;
    vAssertCalled();
}

void vApplicationGetIdleTaskMemory(StaticTask_t **tcb, StackType_t **stack, uint32_t *size)
{
    static StaticTask_t idle;
    static StackType_t storage[configMINIMAL_STACK_SIZE];
    *tcb = &idle;
    *stack = storage;
    *size = configMINIMAL_STACK_SIZE;
}

void vApplicationGetTimerTaskMemory(StaticTask_t **tcb, StackType_t **stack, uint32_t *size)
{
    static StaticTask_t timer;
    static StackType_t storage[configTIMER_TASK_STACK_DEPTH];
    *tcb = &timer;
    *stack = storage;
    *size = configTIMER_TASK_STACK_DEPTH;
}

void main_task(void *arg)
{
    static const uint8_t mac[] = { 0x56, 0x27, 0xc7, 0xa3, 0x24, 0xf0 };
    static const uint8_t ip[] = { configIP_ADDR0, configIP_ADDR1, configIP_ADDR2, configIP_ADDR3 };
    static const uint8_t mask[] = { configNET_MASK0, configNET_MASK1, configNET_MASK2, configNET_MASK3 };
    static const uint8_t gateway[] = { configGATEWAY_ADDR0, configGATEWAY_ADDR1,
                                       configGATEWAY_ADDR2, configGATEWAY_ADDR3 };
    static const uint8_t dns[] = { configDNS_SERVER_ADDR0, configDNS_SERVER_ADDR1,
                                   configDNS_SERVER_ADDR2, configDNS_SERVER_ADDR3 };
    (void)arg;
    CLI_Support_Settings();
    xLoggingTaskInitialize(configMINIMAL_STACK_SIZE * 6, tskIDLE_PRIORITY + 2, 15);
    R_Pins_Create();
    (void)xSerialPortInitMinimal(BSP_CFG_SCI_UART_TERMINAL_BITRATE, 2048);
    configPRINTF(("RX72N Plus-TCP DHCP, buffers=%u\n", (unsigned)ipconfigNUM_NETWORK_BUFFER_DESCRIPTORS));
    rxTimingStart();
    configASSERT(FreeRTOS_IPInit(ip, mask, gateway, dns, mac) == pdPASS);
    vTaskDelete(NULL);
}
