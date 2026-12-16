#include "platform.h"
#include "FreeRTOS.h"
#include "task.h"
#include "serial.h"
#include "timing.h"
#include <stdio.h>
#include <string.h>

#define CAPACITY 4096UL
#define PER_MS ((unsigned long)BSP_PCLKB_HZ / 8UL / 1000UL)
typedef struct {
    unsigned long time;
    const char *event;
    unsigned long data;
} Sample;

static volatile Sample ring[CAPACITY];
static volatile unsigned long total, trigger, triggerIndex;
static volatile int running, triggered;

void rxMark(const char *event, unsigned long data)
{
    unsigned long psw, now;
    volatile Sample *slot;
    if (!running) return;
    psw = R_BSP_GET_PSW();
    R_BSP_CLRPSW_I();
    if (running) {
        now = CMTW0.CMWCNT;
        slot = &ring[total & (CAPACITY - 1)];
        slot->time = now;
        slot->data = data;
        slot->event = event;
        total++;
        /* Arm on the 200 us group or the first exhausted pool on a quiet run. */
        if (!triggered && ((*event == '@' && data >= 30 && data < 40) ||
                           (*event == '#' && data == 0))) {
            trigger = now;
            triggerIndex = total - 1;
            triggered = 1;
        }
        if (triggered && (now - trigger >= 12 * PER_MS || total - triggerIndex >= CAPACITY - 1024))
            running = 0;
    }
    if (psw & 0x10000UL) R_BSP_SETPSW_I();
}

void rxFrame(const unsigned char *p, long len)
{
    MARK("read.end", len);
    if (len >= 42 && p[0] == 1 && p[1] == 0 && p[2] == 0x5e &&
        p[3] == 0x7f && p[4] == 77 && p[5] == 77 && p[23] == 17 &&
        p[36] == 0 && p[37] == 9)
        MARK("@seq", p[18] * 256U + p[19]);
    else if (len >= 14) {
        MARK("type", p[12] * 256U + p[13]);
        MARK("src.mac", ((unsigned long)p[8] << 24) | ((unsigned long)p[9] << 16) |
                        ((unsigned long)p[10] << 8) | p[11]);
        if (len >= 42 && p[12] == 8 && (p[13] == 0 || p[13] == 6)) {
            int i = p[13] == 6 ? 38 : 30;
            MARK("target", ((unsigned long)p[i] << 24) | ((unsigned long)p[i+1] << 16) |
                           ((unsigned long)p[i+2] << 8) | p[i+3]);
        }
    }
}

void rxSwitch(const char *event, const char *name)
{
    /* First four bytes distinguish all tasks in this build, even after deletion. */
    MARK(event, ((unsigned long)name[0] << 24) | ((unsigned long)name[1] << 16) |
                ((unsigned long)name[2] << 8) | (unsigned char)name[3]);
}

/* Keep the first checks and the last one even outside the burst trace. */
static volatile unsigned long checks, started, starts[6], durations[6];

void rxLinkBegin(void)
{
    started = CMTW0.CMWCNT;
    MARK("link.in", 0);
}

void rxLinkEnd(void)
{
    unsigned long end = CMTW0.CMWCNT;
    unsigned long slot = checks < 5 ? checks : 5;
    MARK("link.out", 0);
    starts[slot] = started;
    durations[slot] = end - started;
    checks++;
}

static void sendLine(const char *line)
{
    vSerialPutString((const signed char *)line, (unsigned short)strlen(line));
}

static void dump(void *arg)
{
    char line[100];
    unsigned long i, first;
    (void)arg;
    while (running) vTaskDelay(pdMS_TO_TICKS(50));
    vTaskDelay(pdMS_TO_TICKS(2000));
    first = total > CAPACITY ? total - CAPACITY : 0;
    /* Keep 5 ms of prehistory and one earlier sample. */
    while (first < triggerIndex && trigger - ring[first % CAPACITY].time > 5 * PER_MS)
        first++;
    if (first > (total > CAPACITY ? total - CAPACITY : 0)) first--;
    sprintf(line, "TRACE %lu %lu %lu %lu %lu\r\n", first, total, triggerIndex, trigger, PER_MS);
    sendLine(line);
    for (i = first; i < total; i++) {
        volatile Sample *p = &ring[i % CAPACITY];
        sprintf(line, "T %lu %lu %s %08lx\r\n", i, p->time, p->event, p->data);
        sendLine(line);
        if ((i & 7) == 7) vTaskDelay(4);
    }
    sendLine("TRACE END\r\n");
    while (xTaskGetTickCount() < pdMS_TO_TICKS(21000)) vTaskDelay(pdMS_TO_TICKS(100));
    for (i = 0; i < 6 && i < checks; i++) {
        sprintf(line, "PHY %lu %lu %lu\r\n", i == 5 ? checks : i + 1, starts[i], durations[i]);
        sendLine(line);
    }
    sendLine("PHY END\r\n");
    vTaskDelete(NULL);
}

void rxTimingStart(void)
{
    SYSTEM.PRCR.WORD = 0xA502;
    MSTP(CMTW0) = 0;
    SYSTEM.PRCR.WORD = 0xA500;
    CMTW0.CMWSTR.WORD = 0;
    CMTW0.CMWCR.WORD = 0;
    CMTW0.CMWCOR = 0xffffffffUL;
    CMTW0.CMWCNT = 0;
    CMTW0.CMWSTR.WORD = 1;
    configPRINTF(("CLOCK SCKCR=%08lx SCKCR3=%04x PLLCR=%04x ROMCE=%04x\n",
                  (unsigned long)SYSTEM.SCKCR.LONG, SYSTEM.SCKCR3.WORD, SYSTEM.PLLCR.WORD, FLASH.ROMCE.WORD));
    configPRINTF(("ICLK=%lu PCLKB=%lu CMTW0=%lu Hz\n", (unsigned long)BSP_ICLK_HZ,
                  (unsigned long)BSP_PCLKB_HZ, (unsigned long)PER_MS * 1000));
    configASSERT(xTaskCreate(dump, "Dump", 1024, NULL, 1, NULL) == pdPASS);
    running = 1;
}
