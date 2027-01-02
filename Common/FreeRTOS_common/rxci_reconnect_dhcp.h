/* CI only: included by FreeRTOSIPConfig.h of the image for the reconnect test. */
#ifndef RXCI_RECONNECT_DHCP_H
#define RXCI_RECONNECT_DHCP_H

/* The test acts as if the DHCP server were stopped: the replies are ignored,
 * because the transaction ID changes after each message. It starts like this,
 * until the default IP address is used. */
extern volatile BaseType_t xRxciDhcpStopped;
#define iptraceSENDING_DHCP_DISCOVER()                                                                         \
    do {                                                                                                       \
        if( xRxciDhcpStopped != pdFALSE )                                                                      \
        {                                                                                                      \
            pxEndPoint->xDHCPData.ulTransactionId++;                                                           \
        }                                                                                                      \
    } while( 0 )
#define iptraceSENDING_DHCP_REQUEST()    iptraceSENDING_DHCP_DISCOVER()

/* A lease of 120 s that is renewed after 60 s, whatever the server offers. */
#define rxciDHCP_SUCCEEDED()                                                                                   \
    do {                                                                                                       \
        pxEndPoint->xDHCPData.ulServerLeaseTime = 120U;                                                        \
        pxEndPoint->xDHCPData.ulLeaseTime = pdMS_TO_TICKS( 60000U );                                           \
        if( pxEndPoint->bits.bEndPointUp == pdFALSE_UNSIGNED )                                                 \
        {                                                                                                      \
            configPRINTF( ( "RX263 DHCP\n" ) );                                                                \
        }                                                                                                      \
    } while( 0 )
#define rxciDHCP_DEFAULT_ADDRESS()    do { xRxciDhcpStopped = pdFALSE; } while( 0 )

#endif
