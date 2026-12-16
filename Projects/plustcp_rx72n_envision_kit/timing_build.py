"""Instrument build-local copies of the pinned sources, never the originals."""
import re


def instrument(source, out):
    name = source.name
    if name not in {"NetworkInterface.c", "phy.c", "tasks.c", "FreeRTOS_IP.c", "BufferAllocation_2.c",
                    "port.c", "mcu_interrupts.c", "r_bsp_interrupts.c", "r_sci_rx72n.c"}:
        return source
    text = source.read_bytes().decode("latin1").replace("\r\n", "\n")
    header = '#include "timing.h"\n'

    def replace(key, value):
        nonlocal text
        if text.count(key) != 1:
            raise ValueError((name, key, text.count(key)))
        text = text.replace(key, value)

    def around(statement, tag, result="0"):
        replace(statement, f'MARK("{tag}.in", 0);\n{statement}\nMARK("{tag}.out", {result});')

    def isr(func, tag):
        nonlocal text
        pattern = r"(void " + func + r"\s*\(\s*void\s*\)\s*\{)(.*?)(\n\})"
        text, count = re.subn(pattern, lambda m: m[1] + f'\nMARK("{tag}.in", 0);' +
                              m[2] + f'\nMARK("{tag}.out", 0);' + m[3], text, flags=re.S)
        if count != 1:
            raise ValueError((name, func, count))

    if name == "NetworkInterface.c":
        around("vPrintResourceStats();", "stats")
        replace("ulTaskNotifyTake( pdFALSE, ulMaxBlockTime );",
                'MARK("wait.in", 0);\nMARK("wait.out", ulTaskNotifyTake( pdFALSE, ulMaxBlockTime ));')
        read = "xBytesReceived = R_ETHER_Read_ZC2( ETHER_CHANNEL_0, ( void ** ) &buffer_pointer );"
        assert text.count(read) == 2
        for tag in ["read", "discard"]:
            text = text.replace(read, f'MARK("{tag}.in", 0);\n' + read.replace(" = ", "  = ") +
                                '\nrxFrame(xBytesReceived > 0 ? buffer_pointer : NULL, xBytesReceived);', 1)
        around("pxBufferDescriptor = pxGetNetworkBufferWithDescriptor( ( size_t ) xBytesReceived, 0 );",
               "alloc", "pxBufferDescriptor")
        around("memcpy( pxBufferDescriptor->pucEthernetBuffer, buffer_pointer, ( size_t ) xBytesReceived );", "copy")
        around("pxBufferDescriptor->pxEndPoint = FreeRTOS_MatchingEndpoint( pxMyInterface, pxBufferDescriptor->pucEthernetBuffer );", "match")
        release = "R_ETHER_Read_ZC2_BufRelease( ETHER_CHANNEL_0 );"
        text = text.replace(release, 'MARK("release.in", 0);\n' + release + '\nMARK("release.out", 0);')
        replace("if( ( eConsiderFrameForProcessing", 'MARK("filter.in", 0);\nif( ( eConsiderFrameForProcessing')
        replace("xRxEvent.eEventType = eNetworkRxEvent;", 'MARK("filter.pass", 0);\nxRxEvent.eEventType = eNetworkRxEvent;')
        replace("if( xSendEventStructToIPTask( &xRxEvent, 0 ) == pdFALSE )",
                'MARK("send.in", pxBufferDescriptor);\nif( xSendEventStructToIPTask( &xRxEvent, 0 ) == pdFALSE )')
        replace("iptraceNETWORK_INTERFACE_RECEIVE();", 'MARK("send.ok", pxBufferDescriptor);\niptraceNETWORK_INTERFACE_RECEIVE();')
        replace("clear_all_ether_rx_discriptors( 1 );", 'MARK("empty", 0);\nclear_all_ether_rx_discriptors( 1 );')
        link = "R_ETHER_LinkProcess( ETHER_CHANNEL_0 );"
        replace(link, 'rxLinkBegin();\n' + link + '\nrxLinkEnd();')
        replace("pdecode = ( ether_cb_arg_t * ) ectrl;", 'pdecode = ( ether_cb_arg_t * ) ectrl;\nMARK("EINT", pdecode->status_eesr);')
    elif name == "phy.c":
        replace("phy_reg_set(ether_channel, reg_addr, PHY_MII_READ);",
                'phy_reg_set(ether_channel, reg_addr, PHY_MII_READ);\n    MARK("phy.cmd", reg_addr);')
        start = text.index("uint16_t phy_read(uint32_t ether_channel, uint16_t reg_addr)\n{")
        end = text.index("return (data);", start)
        text = text[:start] + text[start:end].replace("phy_preamble(ether_channel);",
               'MARK("phy.in", reg_addr);\n    phy_preamble(ether_channel);') + 'MARK("phy.out", data);\n    ' + text[end:]
    elif name == "tasks.c":
        header += """#define traceTASK_SWITCHED_IN() rxSwitch("in", pxCurrentTCB->pcTaskName)
#define traceTASK_SWITCHED_OUT() rxSwitch("out", pxCurrentTCB->pcTaskName)
#define traceENTER_vTaskSwitchContext() MARK("SW.in", 0)
#define traceRETURN_vTaskSwitchContext() MARK("SW.out", 0)
"""
    elif name == "FreeRTOS_IP.c":
        replace("iptraceNETWORK_EVENT_RECEIVED( xReceivedEvent.eEventType );",
                'if (xReceivedEvent.eEventType == eNetworkRxEvent) { MARK("ip.rx", xReceivedEvent.pvData); }\n'
                'else { MARK("ip.other", xReceivedEvent.eEventType); }\n'
                'iptraceNETWORK_EVENT_RECEIVED( xReceivedEvent.eEventType );')
    elif name == "BufferAllocation_2.c":
        header += '#define iptraceNETWORK_BUFFER_RELEASED(p) MARK("free", p)\n'
        replace("uxCount = listCURRENT_LIST_LENGTH( &xFreeBuffersList );",
                'uxCount = listCURRENT_LIST_LENGTH( &xFreeBuffersList );\nMARK("#left", uxCount);')
    elif name == "port.c":
        isr("vTickISR", "tick")
        replace("if( xTaskIncrementTick() != pdFALSE )",
                'MARK("ms", xTaskGetTickCountFromISR());\nif( xTaskIncrementTick() != pdFALSE )')
    elif name == "mcu_interrupts.c":
        for group in ["bl0", "bl1", "bl2", "al0", "al1", "ie0", "be0"]:
            isr(f"group_{group}_handler_isr", group.upper())
    elif name == "r_bsp_interrupts.c":
        isr("bus_error_isr", "BUS")
    elif name == "r_sci_rx72n.c":
        for ch in (2, 7):
            for kind in ("txi", "rxi"):
                isr(f"sci{ch}_{kind}{ch}_isr", kind.upper() + str(ch))
    shadow = out / name
    shadow.write_bytes((header + text).encode("latin1"))
    return shadow
