#ifndef RX_TIMING_H
#define RX_TIMING_H
void rxTimingStart(void);
void rxLinkBegin(void);
void rxLinkEnd(void);
void rxMark(const char *event, unsigned long data);
void rxFrame(const unsigned char *packet, long length);
void rxSwitch(const char *event, const char *name);
#define MARK(tag, value) rxMark(tag, (unsigned long)(value))
#endif
