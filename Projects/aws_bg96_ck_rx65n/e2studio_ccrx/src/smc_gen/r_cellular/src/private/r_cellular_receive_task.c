/**********************************************************************************************************************
 * DISCLAIMER
 * This software is supplied by Renesas Electronics Corporation and is only intended for use with Renesas products. No
 * other uses are authorized. This software is owned by Renesas Electronics Corporation and is protected under all
 * applicable laws, including copyright laws.
 * THIS SOFTWARE IS PROVIDED "AS IS" AND RENESAS MAKES NO WARRANTIES REGARDING
 * THIS SOFTWARE, WHETHER EXPRESS, IMPLIED OR STATUTORY, INCLUDING BUT NOT LIMITED TO WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. ALL SUCH WARRANTIES ARE EXPRESSLY DISCLAIMED. TO THE MAXIMUM
 * EXTENT PERMITTED NOT PROHIBITED BY LAW, NEITHER RENESAS ELECTRONICS CORPORATION NOR ANY OF ITS AFFILIATED COMPANIES
 * SHALL BE LIABLE FOR ANY DIRECT, INDIRECT, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES FOR ANY REASON RELATED TO
 * THIS SOFTWARE, EVEN IF RENESAS OR ITS AFFILIATES HAVE BEEN ADVISED OF THE POSSIBILITY OF SUCH DAMAGES.
 * Renesas reserves the right, without notice, to make changes to this software and to discontinue the availability of
 * this software. By using this software, you agree to the additional terms and conditions found by accessing the
 * following link:
 * http://www.renesas.com/disclaimer
 *
 * Copyright (C) 2024 Renesas Electronics Corporation. All rights reserved.
 *********************************************************************************************************************/
/**********************************************************************************************************************
 * File Name    : r_cellular_receive_task.c
 * Description  : Functions of the receiving task.
 *********************************************************************************************************************/

/**********************************************************************************************************************
 * Includes   <System Includes> , "Project Includes"
 *********************************************************************************************************************/
#include "r_cellular_if.h"
#include "cellular_freertos.h"
#include "cellular_receive_task.h"
#include "cellular_private_api.h"
#include "at_command.h"
#include "bg96_private.h"   /* CELLULAR_TARGET_BG96 master switch */
#if BSP_CFG_RTOS_USED == (1)
#include "FreeRTOS.h"
#include "task.h"
#endif

/**********************************************************************************************************************
 * Macro definitions
 *********************************************************************************************************************/
#define CHAR_CHECK_1    ('+')
#define CHAR_CHECK_2    ('>')
#define CHAR_CHECK_3    (':')
#define CHAR_CHECK_4    ('\n')
#define CHAR_CHECK_5    (',')
#define CHAR_CHECK_6    (' ')
#define CHAR_CHECK_7    ('\r')
#define CHAR_END        ('\0')
#if defined(CELLULAR_TARGET_BG96)
#define BG96_QIRD_READ_CHUNK_MAX   (256U)
#define BG96_QIRD_TRAILER_MAX      (16U)
#define BG96_QIRD_UNREAD_LIMIT     (32767)
#define BG96_RECV_URC_COALESCE_DELAY_MS  (0U)
#define BG96_MALFORMED_URC_LOG_MAX (40U)
#endif /* CELLULAR_TARGET_BG96 */

/**********************************************************************************************************************
 * Typedef definitions
 *********************************************************************************************************************/

/**********************************************************************************************************************
 * Exported global variables
 *********************************************************************************************************************/

/**********************************************************************************************************************
 * Private (static) variables and functions
 *********************************************************************************************************************/
static const uint8_t s_atc_res_go_send[]            = ATC_RES_GO_SEND;
static const uint8_t s_atc_res_ok[]                 = ATC_RES_OK;
static const uint8_t s_atc_res_error[]              = ATC_RES_ERROR;
static const uint8_t s_atc_res_no_carrier[]         = ATC_RES_NO_CARRIER;
static const uint8_t s_atc_res_connect[]            = ATC_RES_CONNECT;
static const uint8_t s_atc_res_exit[]               = ATC_RES_EXIT;
static const uint8_t s_atc_res_data_receive[]       = ATC_RES_DATA_RECEIVE;
static const uint8_t s_atc_res_data_receive_qird[]  = ATC_RES_DATA_RECEIVE_QIRD;
static const uint8_t s_atc_res_read_dns[]           = ATC_RES_READ_DNS;
static const uint8_t s_atc_res_pin_lock_status[]    = ATC_RES_PIN_LOCK_STATUS;
static const uint8_t s_atc_res_socket_close[]       = ATC_RES_SOCKET_CLOSE;
static const uint8_t s_atc_res_system_start[]       = ATC_RES_SYSTEM_START;
static const uint8_t s_atc_res_attach_status[]      = ATC_RES_ATTACH_STATUS;
static const uint8_t s_atc_res_ap_connect_config[]  = ATC_RES_AP_CONNECT_CONFIG;
static const uint8_t s_atc_res_function_level[]     = ATC_RES_FUNCTION_LEVEL;
static const uint8_t s_atc_res_timezone[]           = ATC_RES_TIMEZONE;
static const uint8_t s_atc_res_creg_status[]        = ATC_RES_CREG_STATUS;
static const uint8_t s_atc_res_cereg_status[]       = ATC_RES_CEREG_STATUS;
static const uint8_t s_atc_res_get_time[]           = ATC_RES_GET_TIME;
static const uint8_t s_atc_res_get_service_status[] = ATC_RES_GET_SERVICE_STATUS;
static const uint8_t s_atc_res_get_pdp_status[]     = ATC_RES_GET_PDP_STATUS;
static const uint8_t s_atc_res_get_ip_addr[]        = ATC_RES_GET_IP_ADDR;
static const uint8_t s_atc_res_get_psms[]           = ATC_RES_GET_PSMS;
static const uint8_t s_atc_res_get_edrxs[]          = ATC_RES_GET_EDRXS;
static const uint8_t s_atc_res_set_edrxs[]          = ATC_RES_SET_EDRXS;
static const uint8_t s_atc_res_get_signal[]         = ATC_RES_GET_SIGNAL;
static const uint8_t s_atc_res_command_send_sim[]   = ATC_RES_COMMAND_SEND_SIM;
static const uint8_t s_atc_res_timezene_info[]      = ATC_RES_TIMEZONE_INFO;
static const uint8_t s_atc_res_ind_info[]           = ATC_RES_IND_INFO;
static const uint8_t s_atc_res_svn[]                = ATC_RES_SVN;
static const uint8_t s_atc_res_get_phone_num[]      = ATC_RES_GET_PHONE_NUM;
static const uint8_t s_atc_res_get_iccid[]          = ATC_RES_GET_ICCID;
static const uint8_t s_atc_res_ping[]               = ATC_RES_PING;
static const uint8_t s_atc_res_get_cellinfo[]       = ATC_RES_GET_CELLINFO;
static const uint8_t s_atc_res_get_autoconnect[]    = ATC_RES_GET_AUTOCONNECT;
static const uint8_t s_atc_res_get_ctm[]            = ATC_RES_GET_CTM;
static const uint8_t s_atc_res_smcwrx[]             = ATC_RES_SMCWRX;
static const uint8_t s_atc_res_smcwtx[]             = ATC_RES_SMCWTX;
static const uint8_t s_atc_res_shutdown[]           = ATC_RES_SHUTDOWN;
static const uint8_t s_atc_res_firmupgrade[]        = ATC_RES_FIRMUPGRADE;
static const uint8_t s_atc_res_get_certificate[]    = ATC_RES_GET_CERTIFICATE;
static const uint8_t s_atc_res_pdp_deact[]          = ATC_RES_PDP_DEACT;

static const uint8_t * const sp_cellular_atc_res_tbl[CELLULAR_RES_MAX] =
{
    s_atc_res_go_send,
    s_atc_res_ok,
    s_atc_res_error,
    s_atc_res_no_carrier,
    s_atc_res_connect,
    s_atc_res_exit,
    s_atc_res_data_receive,
    s_atc_res_data_receive_qird,
    s_atc_res_read_dns,
    s_atc_res_pin_lock_status,
    s_atc_res_socket_close,
    s_atc_res_system_start,
    s_atc_res_attach_status,
    s_atc_res_ap_connect_config,
    s_atc_res_function_level,
    s_atc_res_timezone,
    s_atc_res_creg_status,
    s_atc_res_cereg_status,
    s_atc_res_get_time,
    s_atc_res_get_service_status,
    s_atc_res_get_pdp_status,
    s_atc_res_get_ip_addr,
    s_atc_res_get_psms,
    s_atc_res_get_edrxs,
    s_atc_res_set_edrxs,
    s_atc_res_get_signal,
    s_atc_res_command_send_sim,
    s_atc_res_timezene_info,
    s_atc_res_ind_info,
    s_atc_res_svn,
    s_atc_res_get_phone_num,
    s_atc_res_get_iccid,
    s_atc_res_ping,
    s_atc_res_get_cellinfo,
    s_atc_res_get_autoconnect,
    s_atc_res_get_ctm,
    s_atc_res_smcwrx,
    s_atc_res_smcwtx,
    s_atc_res_shutdown,
    s_atc_res_firmupgrade,
    s_atc_res_get_certificate,
    s_atc_res_pdp_deact,
};

static void                cellular_job_check (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static e_atc_return_code_t cellular_response_string_check (uint8_t * p_string);

static void cellular_response_check (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_data_send_command (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_data_reception (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_request_data (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_store_data (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_dns_result (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_ap_connect_status (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_ap_connect_config (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_station_info (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_control_level (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_cpin_status (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_time (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_imei (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_imsi (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_system_start (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_disconnect_socket (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_timezone (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_service_status (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_pdp_status (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_pdp_addr (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_psms (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_edrx (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_signal (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_res_command_send_sim (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_timezone_info (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_ind_info (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_svn (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_lrsvn (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_phone_number (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_iccid (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_ping (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_cellinfo (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_autoconnect (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_ctm (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_set_smcwrx (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_set_smcwtx (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_shutdown_info (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_firmupgrade_info (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_certificate (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_pdp_deact (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_get_revision (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_response_skip (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_memclear (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_exit (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
#if defined(CELLULAR_TARGET_BG96)
static void cellular_bg96_ping_line (st_cellular_bg96_ping_t * const p_ping, const char * const p_line);
static void cellular_qiopen_result (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void cellular_bg96_malformed_urc (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static bool cellular_bg96_cme_error (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static bool cellular_bg96_qird_status (st_cellular_ctrl_t * p_ctrl,
                                       st_cellular_receive_t * cellular_receive,
                                       const char * p_response);
static bool cellular_bg96_qird_fast_drain (st_cellular_ctrl_t * p_ctrl,
                                           st_cellular_receive_t * cellular_receive,
                                           const int32_t length);
static bool cellular_bg96_read_exact (st_cellular_ctrl_t * p_ctrl, uint8_t * p_dst, uint16_t length);
static bool cellular_bg96_read_one (st_cellular_ctrl_t * p_ctrl, uint8_t * p_dst);
static bool cellular_bg96_qird_trailer_has_ok (const uint8_t * p_trailer, uint16_t count, bool allow_partial);
static bool cellular_bg96_read_qird_trailer (st_cellular_ctrl_t * p_ctrl, const int32_t length);
#endif /* CELLULAR_TARGET_BG96 */
static void         cellular_system_state_change (st_cellular_ctrl_t * p_ctrl, int32_t stat);
static e_atc_list_t cellular_get_at_command (st_cellular_ctrl_t * const p_ctrl);
static void    cellular_set_atc_response (st_cellular_ctrl_t * const p_ctrl, const e_cellular_atc_return_t result);
static void    cellular_notify_socket_rx_waiter (st_cellular_ctrl_t * const p_ctrl, const uint8_t socket_idx);
static void    cellular_cleardata (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static void    cellular_charcheck (st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive);
static int32_t binary_conversion (int32_t binary);
static sci_err_t cellular_sci_receive (st_cellular_ctrl_t * const p_ctrl, uint8_t * const p_dst, const uint16_t length);

static void(* p_cellular_recvtask_api[])(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive) =
{
        cellular_data_send_command,
        cellular_memclear,
        cellular_memclear,
        cellular_memclear,
        cellular_memclear,
        cellular_exit,
        cellular_get_data_reception,
        cellular_request_data,
        cellular_dns_result,
        cellular_cpin_status,
        cellular_disconnect_socket,
        cellular_system_start,
        cellular_get_ap_connect_status,
        cellular_get_ap_connect_config,
        cellular_control_level,
        cellular_get_timezone,
        cellular_station_info,
        cellular_station_info,
        cellular_get_time,
        cellular_get_service_status,
        cellular_get_pdp_status,
        cellular_get_pdp_addr,
        cellular_get_psms,
        cellular_get_edrx,
        cellular_get_edrx,
        cellular_get_signal,
        cellular_res_command_send_sim,
        cellular_timezone_info,
        cellular_ind_info,
        cellular_get_svn,
        cellular_get_phone_number,
        cellular_get_iccid,
        cellular_ping,
        cellular_get_cellinfo,
        cellular_get_autoconnect,
        cellular_get_ctm,
        cellular_set_smcwrx,
        cellular_set_smcwtx,
        cellular_shutdown_info,
        cellular_firmupgrade_info,
        cellular_get_certificate,
        cellular_pdp_deact,
        cellular_response_skip,
        cellular_store_data,
        cellular_response_check,
        cellular_job_check
};

/***********************************************************************************************
 * Function Name  @fn            cellular_recv_task
 * Description    @details       Process incoming data from the module.
 * Arguments      @param[in/out] p_pvParameters -
 *                                  Pointer to the parameter given at the time of task creation.
 **********************************************************************************************/
#if BSP_CFG_RTOS_USED == (1)
void cellular_recv_task(void * const p_pvParameters)
#elif BSP_CFG_RTOS_USED == (5)
void cellular_recv_task(ULONG p_pvParameters)
#endif
{
#if BSP_CFG_RTOS_USED == (1)
    st_cellular_ctrl_t * const p_ctrl = p_pvParameters;
#elif BSP_CFG_RTOS_USED == (5)
    st_cellular_ctrl_t * const p_ctrl = gp_cellular_ctrl;
#endif

    sci_err_t             sci_ret          = SCI_SUCCESS;
    st_cellular_receive_t cellular_receive = {0,0,CELLULAR_RES_NONE,JOB_STATUS_NONE,0,0,0};

    memset(p_ctrl->sci_ctrl.receive_buff, 0, sizeof(p_ctrl->sci_ctrl.receive_buff));

    cellular_synchro_event_group(p_ctrl->eventgroup, CELLULAR_RECV_TASK_BIT,
                                (CELLULAR_MAIN_TASK_BIT | CELLULAR_RECV_TASK_BIT), CELLULAR_TIME_WAIT_TASK_START);

    /* WAIT_LOOP */
    while (1)
    {
        sci_ret = cellular_sci_receive(p_ctrl, &cellular_receive.data, 1);
        if (SCI_SUCCESS != sci_ret)
        {
#if BSP_CFG_RTOS_USED == (1)
            /* Wait one tick also in the middle of a response: taskYIELD() would hand the CPU only to tasks of
             * this priority or higher while the rest of the response is on its way. The SCI receive
             * interrupt keeps queueing the bytes that arrive meanwhile. */
            vTaskDelay(1);
#else
            cellular_delay_task(1);
#endif
        }
        else
        {
            if (cellular_receive.recv_count > CELLULAR_ATC_RESPONSE_BUFF_SIZE)
            {
                cellular_receive.overflow_flag = 1;
                CELLULAR_LOG_ERROR(("sci buffer overflow\n"));
                cellular_memclear(p_ctrl, &cellular_receive);
            }
            else
            {
                p_ctrl->sci_ctrl.receive_buff[cellular_receive.recv_count] = cellular_receive.data;
                cellular_receive.recv_count++;
            }
            (* p_cellular_recvtask_api[cellular_receive.job_no])(p_ctrl, &cellular_receive);
        }
        if (CELLULAR_MODULE_OPERATING_RESET == p_ctrl->module_status)
        {
            memset(p_ctrl->sci_ctrl.receive_buff, 0, sizeof(p_ctrl->sci_ctrl.receive_buff));
            memset(&cellular_receive, 0, sizeof(st_cellular_receive_t));
            cellular_receive.job_no = CELLULAR_RES_NONE;
            p_ctrl->module_status   = CELLULAR_MODULE_OPERATING_LEVEL0;
        }
    }
}
/**********************************************************************************************************************
 * End of function cellular_recv_task
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_sci_receive
 * Description    @details       Take received bytes from the SCI queue without a task switch.
 *                               R_SCI_Receive() disables the receive interrupt (RXI) of the channel while it takes
 *                               each byte. A task switch in that time leaves RXI disabled until this task runs
 *                               again, and the characters that arrive meanwhile are lost. The scheduler is
 *                               suspended, not the interrupts, so that RXI itself is not delayed.
 * Arguments      @param[in]     p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[out]    p_dst -
 *                                  Pointer to store the bytes.
 *                @param[in]     length -
 *                                  Number of bytes to take.
 * Return Value   @retval        sci_err_t -
 *                                  Result of R_SCI_Receive().
 **********************************************************************************************/
static sci_err_t cellular_sci_receive(st_cellular_ctrl_t * const p_ctrl, uint8_t * const p_dst, const uint16_t length)
{
    sci_err_t ret = SCI_SUCCESS;

#if BSP_CFG_RTOS_USED == (1)
    vTaskSuspendAll();
#endif
    ret = R_SCI_Receive(p_ctrl->sci_ctrl.sci_hdl, p_dst, length);
#if BSP_CFG_RTOS_USED == (1)
    (void)xTaskResumeAll();
#endif

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_sci_receive
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_job_check
 * Description    @details       Analyze incoming data.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_job_check(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    switch (p_cellular_receive->job_status)
    {
        case JOB_STATUS_NONE:
        {
            if ((char)p_cellular_receive->data == (CHAR_CHECK_4))   // (uint8_t)->(char)
            {
#if defined(CELLULAR_TARGET_BG96)
                /* BG96 has echo ON by default until ATE0 takes effect, so the receive
                 * buffer can hold the echoed command bytes (e.g. "ATE0\r") followed by
                 * the response "\r\nOK\r\n". The original RYZ014A path required the
                 * '\n' to land exactly at recv_count==2 (i.e. buffer is just "\r\n").
                 * Relaxed condition: any "\r\n" boundary is accepted. tmp_recvcnt is
                 * set to recv_count so subsequent slice parsing starts at the byte
                 * after the boundary. The whole-buffer strstr in cellular_response_check
                 * still matches "OK\r\n" / "ERROR\r\n" wherever they appear. */
                if ((p_cellular_receive->recv_count >= 2) &&
                    (CHAR_CHECK_7 ==
                     (char)p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->recv_count - 2]))
                {
                    p_cellular_receive->job_status  = JOB_STATUS_FIRST_CHAR_CHECK;
                    p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
                }
                else
                {
                    cellular_memclear(p_ctrl, p_cellular_receive);
                }
#else
                if ((NULL != strstr((char *)p_ctrl->sci_ctrl.receive_buff, ATC_RES_BEGIN_OR_END)) && //cast
                    (2    == p_cellular_receive->recv_count))
                {
                    p_cellular_receive->job_status  = JOB_STATUS_FIRST_CHAR_CHECK;
                    p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
                }
                else
                {
                    cellular_memclear(p_ctrl, p_cellular_receive);
                }
#endif /* CELLULAR_TARGET_BG96 */
            }
            break;
        }
        case JOB_STATUS_FIRST_CHAR_CHECK:
        {
            if ((char)p_cellular_receive->data == (CHAR_CHECK_1))          //(uint8_t)->(char)
            {
                p_cellular_receive->job_status = JOB_STATUS_COLON_CHECK;
            }
            else if ((char)p_cellular_receive->data == (CHAR_CHECK_2))     //(uint8_t)->(char)
            {
                p_cellular_receive->job_no = CELLULAR_RES_GO_SEND;
            }
            else
            {
                p_cellular_receive->job_no = CELLULAR_RES_CHECK;
            }
            break;
        }
        case JOB_STATUS_COLON_CHECK:
        {
            if ((char)p_cellular_receive->data == (CHAR_CHECK_3))          //(uint8_t)->(char)
            {
#if defined(CELLULAR_TARGET_BG96)
                /* BG96 long-prefix URCs like '+QIURC: "dnsgip"' / '+QIURC:
                 * "recv"' don't carry the subtype yet at the first ':'
                 * (e.g. slice "+QIURC:"). Setting job_no=MAX here would
                 * redirect subsequent bytes to cellular_response_skip,
                 * which eats the URC on the next '\n' before the subtype
                 * is ever inspected. Instead, retry string_check at '\n'
                 * on the full slice and only commit the match if it
                 * succeeds. tmp_recvcnt must not advance in that case
                 * either, so the '\n'-time slice still contains the
                 * '+QIURC:' prefix for matching. */
                e_atc_return_code_t try = cellular_response_string_check(
                    &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
                if (CELLULAR_RES_MAX != try)
                {
                    p_cellular_receive->job_no = try;
                    p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
                }
                /* else: stay in COLON_CHECK, retry match at '\n'. */
#else
                p_cellular_receive->job_no
                = cellular_response_string_check(&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
                p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
#endif
            }
            else if ((char)p_cellular_receive->data == (CHAR_CHECK_4))     //(uint8_t)->(char)
            {
#if defined(CELLULAR_TARGET_BG96)
                if (cellular_bg96_cme_error(p_ctrl, p_cellular_receive))
                {
                    break;
                }
                if ((ATC_GNSS_CMEE_QUERY == p_ctrl->sci_ctrl.at_command) &&
                    (CELLULAR_ATC_RESPONSE_UNCONFIRMED == p_ctrl->sci_ctrl.atc_flg) &&
                    (NULL != p_ctrl->recv_data))
                {
                    const char *line = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
                    int mode = -1;
                    if ((1 == sscanf(line, "+CMEE: %d", &mode)) && (mode >= 0) && (mode <= 2))
                    {
                        *(int *)p_ctrl->recv_data = mode;
                        cellular_memclear(p_ctrl, p_cellular_receive);
                        break;
                    }
                }
#endif
#if defined(CELLULAR_TARGET_BG96)
                if ((ATC_GNSS_STATE_QUERY == p_ctrl->sci_ctrl.at_command) &&
                    (CELLULAR_ATC_RESPONSE_UNCONFIRMED == p_ctrl->sci_ctrl.atc_flg) &&
                    (NULL != p_ctrl->recv_data))
                {
                    const char *line = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
                    int state = -1;
                    if ((1 == sscanf(line, "+QGPS: %d", &state)) && ((0 == state) || (1 == state)))
                    {
                        *(int *)p_ctrl->recv_data = state;
                        cellular_memclear(p_ctrl, p_cellular_receive);
                        break;
                    }
                }
#endif
#if defined(CELLULAR_TARGET_BG96)
                if ((ATC_GNSS_LOCATION == p_ctrl->sci_ctrl.at_command) &&
                    (CELLULAR_ATC_RESPONSE_UNCONFIRMED == p_ctrl->sci_ctrl.atc_flg) &&
                    (NULL != p_ctrl->recv_data))
                {
                    const char *line = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
                    if (0 == strncmp(line, "+QGPSLOC:", 9))
                    {
                        (void)cellular_bg96_gnss_parse_location(line, (st_cellular_gnss_location_t *)p_ctrl->recv_data);
                        cellular_memclear(p_ctrl, p_cellular_receive);
                        break;
                    }
                }
#endif
                p_cellular_receive->job_no
                = cellular_response_string_check(&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
                (* p_cellular_recvtask_api[cellular_receive->job_no])(p_ctrl, cellular_receive);
            }
            else
            {
                /* Do Nothing */
                R_BSP_NOP();
            }
            break;
        }
        default :
        {
            cellular_memclear(p_ctrl, p_cellular_receive);
            break;
        }
    }
    return;
}
/**********************************************************************************************************************
 * End of function cellular_job_check
 *********************************************************************************************************************/

/************************************************************************************************
 * Function Name  @fn            cellular_response_string_check
 * Description    @details       Parse a string.
 * Arguments      @param[in]     p_string -
 *                                  Pointer to parsing string.
 * Return Value   @retval        e_atc_return_code_t -
 *                                  Returns the e-num value corresponding to the analysis result.
 ***********************************************************************************************/
static e_atc_return_code_t cellular_response_string_check(uint8_t * p_string)
{
    uint8_t             cnt = 0;
    e_atc_return_code_t res = CELLULAR_RES_MAX;

    /* WAIT_LOOP */
    while (cnt < CELLULAR_RES_MAX)
    {
        if (NULL != strstr((const char *)p_string,                          //(uint8_t *)->(char *)
                            (const char *)sp_cellular_atc_res_tbl[cnt]))    //(uint8_t *)->(char *)
        {
            break;
        }
        else
        {
            cnt++;
        }
    }
    if (cnt < CELLULAR_RES_MAX)
    {
        res = (e_atc_return_code_t)cnt; //(uint8_t)->(e_atc_return_code_t)
    }

    return res;
}
/**********************************************************************************************************************
 * End of function cellular_response_string_check
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_response_check
 * Description    @details       Parses the received string and returns the result.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_response_check(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if ((char)p_cellular_receive->data == (CHAR_CHECK_4))  //(uint8_t)->(char)
    {
        p_cellular_receive->job_no = cellular_response_string_check(p_ctrl->sci_ctrl.receive_buff);

        switch (p_cellular_receive->job_no)
        {
            case CELLULAR_RES_OK:
            case CELLULAR_RES_CONNECT:
            {
                cellular_set_atc_response(p_ctrl, ATC_RETURN_OK);
                cellular_memclear(p_ctrl, p_cellular_receive);
                break;
            }
            case CELLULAR_RES_ERROR:
            {
                cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
                cellular_memclear(p_ctrl, p_cellular_receive);
                break;
            }
            case CELLULAR_RES_NO_CARRIER:
            {
                cellular_set_atc_response(p_ctrl, ATC_RETURN_SEND_NO_CARRIER);
                cellular_memclear(p_ctrl, p_cellular_receive);
                break;
            }
            case CELLULAR_RES_EXIT:
            {
                cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
                cellular_exit(p_ctrl, cellular_receive);
                break;
            }
            default:
            {
#if defined(CELLULAR_TARGET_BG96)
                /* BG96: with echo ON during the very first ATE0, the buffer
                 * holds "ATE0\r\r\n" at this point and the trailing "OK\r\n"
                 * has not yet arrived. response_string_check returns
                 * CELLULAR_RES_MAX. The original RYZ014A flow would have left
                 * job_no=MAX, so the next byte ('O') is dispatched to
                 * cellular_response_skip — which then eats the OK on the next
                 * '\n'. Keep accumulating in CELLULAR_RES_CHECK state instead
                 * so the next '\n' (after "OK") triggers response_check again
                 * and finds "OK\r\n" via strstr against the whole buffer.
                 * Buffer overflow is bounded by the recv_task overflow guard. */
                if (CELLULAR_RES_MAX == p_cellular_receive->job_no)
                {
                    /* AT+CGSN / AT+CIMI answer with a bare digit line (no '+'),
                     * which also lands here. Pass that line to cellular_get_imei()
                     * / cellular_get_imsi() below only while the command still
                     * waits for its final result; they clear the buffer, and the
                     * following "\r\nOK\r\n" is matched on its own. Any other line
                     * (another command, or a stray non-'+' URC) keeps the
                     * accumulate behavior above; while waiting, the line start
                     * moves past it so the next line can still be checked. */
                    const uint8_t line_top =
                        p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
                    const bool    value_wait =
                        (CELLULAR_ATC_RESPONSE_UNCONFIRMED == p_ctrl->sci_ctrl.atc_flg) &&
                        ((ATC_GET_SERIAL_NUMBER == p_ctrl->sci_ctrl.at_command) ||
                         (ATC_GET_IMSI == p_ctrl->sci_ctrl.at_command));

                    /* BG96 answers the AT+QISEND data with "SEND FAIL" instead of "SEND OK" when its
                     * send buffer is full. It matches no response table entry, so without this check
                     * it was later discarded as a URC and the sender waited for "SEND OK" until its
                     * timeout while holding the AT semaphore. Report it as the final response. */
                    if ((ATC_SQNSSENDEXT_END == p_ctrl->sci_ctrl.at_command) &&
                        (NULL != strstr((char *)p_ctrl->sci_ctrl.receive_buff, ATC_RES_SEND_FAIL))) //cast
                    {
                        cellular_set_atc_response(p_ctrl, ATC_RETURN_SEND_FAIL);
                        cellular_memclear(p_ctrl, p_cellular_receive);
                        return;
                    }

                    if ((false == value_wait) || ('0' > line_top) || ('9' < line_top))
                    {
                        if (true == value_wait)
                        {
                            p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
                        }
                        p_cellular_receive->job_no = CELLULAR_RES_CHECK;
                        return;
                    }
                }
#endif /* CELLULAR_TARGET_BG96 */
                if (ATC_GET_SERIAL_NUMBER == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_get_imei(p_ctrl, cellular_receive);
                }
                if (ATC_GET_MODULE_NAME == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_memclear(p_ctrl, p_cellular_receive);
                }
                if (ATC_GET_MAKER_NAME == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_memclear(p_ctrl, p_cellular_receive);
                }
                if (ATC_GET_IMSI == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_get_imsi(p_ctrl, cellular_receive);
                }
                if (ATC_GET_SW_REVISION == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_get_revision(p_ctrl, cellular_receive);
                }
                if (ATC_GET_LR_SVN == p_ctrl->sci_ctrl.at_command)
                {
                    cellular_get_lrsvn(p_ctrl, cellular_receive);
                }
                break;
            }
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_response_check
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_data_send_command
 * Description    @details       Process of sending data to the module.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_data_send_command(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_6 == p_cellular_receive->data)
    {
        cellular_set_atc_response(p_ctrl, ATC_RETURN_OK_GO_SEND);
        cellular_memclear(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_data_send_command
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_data_reception
 * Description    @details       Get data reception notification from module.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_data_reception(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
#if defined(CELLULAR_TARGET_BG96)
    /* BG96 data-available URC:
     *   +QIURC: "recv",<cid>
     *   +QIURC: "recv",<cid>,<data_len>   when AT+QICFG="recvind",1 is set
     *
     * Use <data_len> when BG96 provides it so the socket task can drain the
     * queued TCP data without a preceding AT+QIRD=<cid>,0 status query. Older
     * firmware/settings without <data_len> still fall back to QIRD status by
     * setting the pending size to zero and waking the socket task. */
    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        const char * slice =
            (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
        const char * comma = strchr(slice, ',');
        bool         notified = false;

        if (NULL != comma)
        {
            int32_t socket_no = 0;
            int32_t data_len  = 0;
            int32_t parsed    = sscanf(comma + 1, "%ld,%ld", &socket_no, &data_len);
            if (1 <= parsed)
            {
                uint8_t sidx = (uint8_t)socket_no - CELLULAR_START_SOCKET_NUMBER;
                if (sidx < p_ctrl->creatable_socket)
                {
                    int32_t pending_size = 0;

                    if (2 == parsed)
                    {
                        pending_size = data_len;
                        if (pending_size > BG96_QIRD_UNREAD_LIMIT)
                        {
                            pending_size = BG96_QIRD_UNREAD_LIMIT;
                        }
                        else if (0 > pending_size)
                        {
                            pending_size = 0;
                        }
                    }

                    p_cellular_receive->socket_no = sidx;
                    if (2 == parsed)
                    {
                        int32_t accumulated_size =
                            (int32_t)p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size + pending_size;

                        if (accumulated_size > BG96_QIRD_UNREAD_LIMIT)
                        {
                            accumulated_size = BG96_QIRD_UNREAD_LIMIT;
                        }
                        p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = (int16_t)accumulated_size;
                    }
                    else
                    {
                        p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = 0;
                    }
                    p_ctrl->p_socket_ctrl[sidx].receive_count            = 0;
#if BG96_RECV_URC_COALESCE_DELAY_MS > 0U
                    if (pending_size > 0)
                    {
                        cellular_delay_task(BG96_RECV_URC_COALESCE_DELAY_MS);
                    }
#endif
                    p_ctrl->p_socket_ctrl[sidx].receive_flg              = CELLULAR_RECEIVE_FLAG_ON;
                    cellular_notify_socket_rx_waiter(p_ctrl, sidx);
                    notified = true;
                }
            }
        }
        if (false == notified)
        {
            cellular_bg96_malformed_urc(p_ctrl, p_cellular_receive);
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
#if BSP_CFG_RTOS_USED == (1)
        taskYIELD();
#endif
    }
    return;
#else
    int32_t sscanf_ret = 0;
    int32_t socket_no  = 0;
    int32_t length     = 0;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != strstr((char *)         //(uint8_t *)->(char *)
                        &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            ATC_RES_BEGIN_OR_END))
        {
            sscanf_ret = sscanf((char *)    //(uint8_t *)->(char *)
                            &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                                " %ld,%ld", &socket_no, &length);
            if (2 == sscanf_ret)
            {
                p_cellular_receive->socket_no  = (uint8_t)socket_no;    // int32_t -> uint8_t
                p_cellular_receive->socket_no -= CELLULAR_START_SOCKET_NUMBER;

                p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_unprocessed_size += (int16_t)length;//cast
                p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_count             = 0;

                p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_flg = CELLULAR_RECEIVE_FLAG_ON;
                cellular_notify_socket_rx_waiter(p_ctrl, p_cellular_receive->socket_no);
            }
            cellular_cleardata(p_ctrl, p_cellular_receive);
        }
    }

    return;
#endif /* CELLULAR_TARGET_BG96 */
}
/**********************************************************************************************************************
 * End of function cellular_get_data_reception
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_request_data
 * Description    @details       Processing of requests to pass data to the module.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_request_data(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 sscanf_ret         = 0;
    int32_t                 length             = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
#if defined(CELLULAR_TARGET_BG96)
    /* BG96 AT+QIRD data response:
     *   "+QIRD: <actual_length>\r\n<binary data>\r\n\r\nOK\r\n"
     * BG96 AT+QIRD status response:
     *   "+QIRD: <total_receive_length>,<have_read_length>,<unread_length>\r\n\r\nOK\r\n"
     * Neither response carries the socket number, so the caller of
     * atc_sqnsrecv records the socket index before issuing AT+QIRD. */
    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        const char * p = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];

        if (0U == p_ctrl->sci_ctrl.active_recv_request_size)
        {
            if (false == cellular_bg96_qird_status(p_ctrl, p_cellular_receive, p))
            {
                cellular_memclear(p_ctrl, p_cellular_receive);
                cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
                CELLULAR_LOG_ERROR(("Incoming data status request failed.\n"));
            }
        }
        else
        {
            /* BG96 has taken the data out of its buffer: it does not return it again. */
            p_ctrl->sci_ctrl.active_recv_state = CELLULAR_QIRD_READING;

            /* Use strtol on the post-":" slice for robust parsing of
             * "+QIRD: <length>" regardless of sscanf("%ld") portability
             * quirks. Skip until the first digit and convert. */
            while ((*p != '\0') && ((*p < '0') || (*p > '9'))) { p++; }
            if ('\0' != *p)
            {
                length     = (int32_t)strtol(p, NULL, 10);
                sscanf_ret = 1;
            }
            if (1 == sscanf_ret)
            {
                /* Use the socket index stamped by atc_sqnsrecv (persists across
                 * cellular_cleardata, unlike p_cellular_receive->socket_no). */
                if (false == cellular_bg96_qird_fast_drain(p_ctrl, p_cellular_receive, length))
                {
                    cellular_memclear(p_ctrl, p_cellular_receive);
                    cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
                    CELLULAR_LOG_ERROR(("Incoming data request failed.\n"));
                }
            }
            else
            {
                cellular_memclear(p_ctrl, p_cellular_receive);
                cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
                CELLULAR_LOG_ERROR(("Incoming data request failed.\n"));
            }
        }
    }
    return;
#else
    int32_t socket_no = 0;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf_ret = sscanf((char *)    //(uint8_t *)->(char *)
                        &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            " %ld,%ld", &socket_no, &length);
        if (2 == sscanf_ret)
        {
            p_cellular_receive->socket_no  = (uint8_t)socket_no;    // int32_t -> uint8_t
            p_cellular_receive->socket_no -= CELLULAR_START_SOCKET_NUMBER;

            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_unprocessed_size -= (int16_t)length; //cast

            if (0 >= p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_unprocessed_size)
            {
                p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_unprocessed_size = 0;

                p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_flg = CELLULAR_RECEIVE_FLAG_OFF;
            }
            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_num   = (uint32_t)length; //cast
            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_count = 0;
            p_cellular_receive->job_no                                         = CELLULAR_RES_PUT_CHAR;
        }
        else
        {
            cellular_memclear(p_ctrl, p_cellular_receive);
            cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
            CELLULAR_LOG_ERROR(("Incoming data request failed.\n"));
        }
    }

    return;
#endif /* CELLULAR_TARGET_BG96 */
}
/**********************************************************************************************************************
 * End of function cellular_request_data
 *********************************************************************************************************************/

#if defined(CELLULAR_TARGET_BG96)
/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_qird_status
 * Description    @details       Parse AT+QIRD=<cid>,0 status and cache unread byte count.
 **********************************************************************************************/
static bool cellular_bg96_qird_status(st_cellular_ctrl_t * p_ctrl,
                                        st_cellular_receive_t * cellular_receive,
                                        const char * p_response)
{
    bool                    ret                = true;
    int32_t                 sscanf_ret         = 0;
    int32_t                 total_length       = 0;
    int32_t                 read_length        = 0;
    int32_t                 unread_length      = 0;
    uint8_t                 sidx               = p_ctrl->sci_ctrl.active_recv_socket;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
    const char *            p_payload          = strchr(p_response, CHAR_CHECK_3);

    if (sidx >= p_ctrl->creatable_socket)
    {
        ret = false;
    }
    else
    {
        if (NULL != p_payload)
        {
            p_payload++;
        }
        else
        {
            p_payload = p_response;
        }
        sscanf_ret = sscanf(p_payload, " %ld,%ld,%ld", &total_length, &read_length, &unread_length);
        if ((3 != sscanf_ret) || (0 > total_length) || (0 > read_length) || (0 > unread_length))
        {
            ret = false;
        }
    }

    if (true == ret)
    {
        ret = cellular_bg96_read_qird_trailer(p_ctrl, 0);
    }

    if (true == ret)
    {
        int32_t pending_size = unread_length;

        if (pending_size > BG96_QIRD_UNREAD_LIMIT)
        {
            pending_size = BG96_QIRD_UNREAD_LIMIT;
        }

        p_cellular_receive->socket_no = sidx;
        p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = (int16_t)pending_size;
        p_ctrl->p_socket_ctrl[sidx].receive_count            = 0;
        p_ctrl->p_socket_ctrl[sidx].receive_num              = 0;

        if (pending_size > 0)
        {
            p_ctrl->p_socket_ctrl[sidx].receive_flg = CELLULAR_RECEIVE_FLAG_ON;
            cellular_notify_socket_rx_waiter(p_ctrl, sidx);
        }
        else
        {
            p_ctrl->p_socket_ctrl[sidx].receive_flg = CELLULAR_RECEIVE_FLAG_OFF;
        }

        cellular_set_atc_response(p_ctrl, ATC_RETURN_OK);
        cellular_memclear(p_ctrl, p_cellular_receive);
#if BSP_CFG_RTOS_USED == (1)
        taskYIELD();
#endif
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_qird_status
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_qird_fast_drain
 * Description    @details       Drain BG96 QIRD payload and terminal response in one receive-task pass.
 **********************************************************************************************/
static bool cellular_bg96_qird_fast_drain(st_cellular_ctrl_t * p_ctrl,
                                            st_cellular_receive_t * cellular_receive,
                                            const int32_t length)
{
    bool                    ret                = true;
    uint8_t                 sidx               = p_ctrl->sci_ctrl.active_recv_socket;
    uint16_t                requested_size     = p_ctrl->sci_ctrl.active_recv_request_size;
    uint16_t                capacity           = p_ctrl->sci_ctrl.active_recv_capacity;
    int32_t                 pending_size       = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    /* BG96 may return more than requested (the rest of the notified data and the start of the next segment),
     * so a reader that gave the room of its buffer accepts up to that. */
    if (0U == capacity)
    {
        capacity = requested_size;
    }

    if ((sidx >= p_ctrl->creatable_socket) ||
        ((length > 0) && (NULL == p_ctrl->p_socket_ctrl[sidx].p_recv)) ||
        (length > (int32_t)capacity))
    {
        CELLULAR_LOG_DEBUG(("BG96 QIRD fast drain parameter error: sidx=%u creatable=%u length=%ld requested=%u.\n",
                            (unsigned int)sidx,
                            (unsigned int)p_ctrl->creatable_socket,
                            (long)length,
                            (unsigned int)requested_size));
        ret = false;
    }

    if (true == ret)
    {
        pending_size = (int32_t)p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size;
    }

    if ((true == ret) && (length > 0))
    {
        uint8_t * p_dst =
            p_ctrl->p_socket_ctrl[sidx].p_recv + p_ctrl->p_socket_ctrl[sidx].total_recv_count;

        ret = cellular_bg96_read_exact(p_ctrl, p_dst, (uint16_t)length);
        if (true == ret)
        {
            p_ctrl->p_socket_ctrl[sidx].total_recv_count += (uint32_t)length;
        }
        else
        {
            CELLULAR_LOG_DEBUG(("BG96 QIRD payload read failed: sidx=%u length=%ld requested=%u pending=%ld.\n",
                                (unsigned int)sidx,
                                (long)length,
                                (unsigned int)requested_size,
                                (long)pending_size));
        }
    }

    if (true == ret)
    {
        ret = cellular_bg96_read_qird_trailer(p_ctrl, length);
        if (false == ret)
        {
            CELLULAR_LOG_DEBUG(("BG96 QIRD trailer read failed: sidx=%u length=%ld requested=%u pending=%ld.\n",
                                (unsigned int)sidx,
                                (long)length,
                                (unsigned int)requested_size,
                                (long)pending_size));
        }
    }

    if ((true == ret) && (p_ctrl->sci_ctrl.active_recv_err_count != p_ctrl->sci_ctrl.sci_err_count))
    {
        /* SCI lost or damaged a character since AT+QIRD was issued. The end of the response can still look right:
         * the number of CR / LF before OK is not fixed, so they can take the place of lost data. */
        CELLULAR_LOG_DEBUG(("BG96 QIRD SCI receive error: sidx=%u length=%ld errors=%lu last=%d.\n",
                            (unsigned int)sidx,
                            (long)length,
                            (unsigned long)(p_ctrl->sci_ctrl.sci_err_count - p_ctrl->sci_ctrl.active_recv_err_count),
                            (int)p_ctrl->sci_ctrl.sci_err_flg));
        ret = false;
    }

    if (true == ret)
    {
        p_cellular_receive->socket_no      = sidx;
        p_ctrl->sci_ctrl.active_recv_state = CELLULAR_QIRD_STORED;

        if (length > 0)
        {
            if (pending_size > length)
            {
                pending_size -= length;
                p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = (int16_t)pending_size;
                p_ctrl->p_socket_ctrl[sidx].receive_flg              = CELLULAR_RECEIVE_FLAG_ON;
                cellular_notify_socket_rx_waiter(p_ctrl, sidx);
            }
            else
            {
                p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = 0;
                p_ctrl->p_socket_ctrl[sidx].receive_flg              = CELLULAR_RECEIVE_FLAG_OFF;
            }
        }
        else
        {
            p_ctrl->p_socket_ctrl[sidx].receive_unprocessed_size = 0;
            p_ctrl->p_socket_ctrl[sidx].receive_flg              = CELLULAR_RECEIVE_FLAG_OFF;
        }

        p_ctrl->p_socket_ctrl[sidx].receive_count = 0;
        p_ctrl->p_socket_ctrl[sidx].receive_num   = 0;
        cellular_set_atc_response(p_ctrl, ATC_RETURN_OK);
        cellular_memclear(p_ctrl, p_cellular_receive);
#if BSP_CFG_RTOS_USED == (1)
        taskYIELD();
#endif
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_qird_fast_drain
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_read_exact
 * Description    @details       Read already queued SCI bytes in chunks, waiting until the requested size is present.
 **********************************************************************************************/
static bool cellular_bg96_read_exact(st_cellular_ctrl_t * p_ctrl, uint8_t * p_dst, uint16_t length)
{
    bool                       ret        = true;
    uint16_t                   copied     = 0;
    e_cellular_timeout_check_t timeout    = CELLULAR_NOT_TIMEOUT;

    while (copied < length)
    {
        uint16_t avail = 0;

        if (SCI_SUCCESS != R_SCI_Control(p_ctrl->sci_ctrl.sci_hdl,
                                         SCI_CMD_RX_Q_BYTES_AVAIL_TO_READ,
                                         &avail))
        {
            CELLULAR_LOG_DEBUG(("BG96 QIRD read_exact queue check failed: length=%u copied=%u.\n",
                                (unsigned int)length,
                                (unsigned int)copied));
            ret = false;
            break;
        }

        if (0U == avail)
        {
            timeout = cellular_check_timeout(&p_ctrl->sci_ctrl.timeout_ctrl);
            if (CELLULAR_TIMEOUT == timeout)
            {
                CELLULAR_LOG_DEBUG(("BG96 QIRD read_exact timeout: length=%u copied=%u sci_err=%d.\n",
                                    (unsigned int)length,
                                    (unsigned int)copied,
                                    (int)p_ctrl->sci_ctrl.sci_err_flg));
                ret = false;
                break;
            }
            R_BSP_NOP();
            continue;
        }

        if (avail > (uint16_t)(length - copied))
        {
            avail = (uint16_t)(length - copied);
        }
        if (avail > BG96_QIRD_READ_CHUNK_MAX)
        {
            avail = BG96_QIRD_READ_CHUNK_MAX;
        }

        if (SCI_SUCCESS == cellular_sci_receive(p_ctrl, &p_dst[copied], avail))
        {
            copied = (uint16_t)(copied + avail);
        }
        else
        {
            CELLULAR_LOG_DEBUG(("BG96 QIRD read_exact receive failed: length=%u copied=%u avail=%u sci_err=%d.\n",
                                (unsigned int)length,
                                (unsigned int)copied,
                                (unsigned int)avail,
                                (int)p_ctrl->sci_ctrl.sci_err_flg));
            ret = false;
            break;
        }
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_read_exact
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_read_one
 * Description    @details       Read one queued SCI byte while sharing the active AT command timeout.
 **********************************************************************************************/
static bool cellular_bg96_read_one(st_cellular_ctrl_t * p_ctrl, uint8_t * p_dst)
{
    bool                       ret     = true;
    e_cellular_timeout_check_t timeout = CELLULAR_NOT_TIMEOUT;

    while (SCI_SUCCESS != cellular_sci_receive(p_ctrl, p_dst, 1U))
    {
        timeout = cellular_check_timeout(&p_ctrl->sci_ctrl.timeout_ctrl);
        if (CELLULAR_TIMEOUT == timeout)
        {
            ret = false;
            break;
        }
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_read_one
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_qird_trailer_has_ok
 * Description    @details       Check that the bytes read so far are CR / LF followed by OK and CR LF.
 *                               With allow_partial, OK followed by CR or by nothing is accepted too.
 **********************************************************************************************/
static bool cellular_bg96_qird_trailer_has_ok(const uint8_t * p_trailer, uint16_t count, bool allow_partial)
{
    uint16_t ok_pos = 0;
    uint16_t i      = 0;
    bool     ret    = false;

    if ((count >= 4U) &&
        ('O' == p_trailer[count - 4U]) &&
        ('K' == p_trailer[count - 3U]) &&
        (CHAR_CHECK_7 == p_trailer[count - 2U]) &&
        (CHAR_CHECK_4 == p_trailer[count - 1U]))
    {
        ok_pos = (uint16_t)(count - 4U);
        ret    = true;
    }
    else if ((true == allow_partial) &&
             (count >= 3U) &&
             ('O' == p_trailer[count - 3U]) &&
             ('K' == p_trailer[count - 2U]) &&
             (CHAR_CHECK_7 == p_trailer[count - 1U]))
    {
        ok_pos = (uint16_t)(count - 3U);
        ret    = true;
    }
    else if ((true == allow_partial) &&
             (count >= 2U) &&
             ('O' == p_trailer[count - 2U]) &&
             ('K' == p_trailer[count - 1U]))
    {
        ok_pos = (uint16_t)(count - 2U);
        ret    = true;
    }
    else
    {
        /* No OK at the end yet. */
    }

    if (true == ret)
    {
        for (i = 0; i < ok_pos; i++)
        {
            if ((CHAR_CHECK_7 != p_trailer[i]) && (CHAR_CHECK_4 != p_trailer[i]))
            {
                ret = false;
                break;
            }
        }
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_qird_trailer_has_ok
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_read_qird_trailer
 * Description    @details       Consume BG96 QIRD terminal CR/LF framing and OK.
 *                               The number of CR / LF before OK is not fixed: the bytes are read one by one
 *                               until they end with OK and CR LF (at most BG96_QIRD_TRAILER_MAX bytes).
 **********************************************************************************************/
static bool cellular_bg96_read_qird_trailer(st_cellular_ctrl_t * p_ctrl, const int32_t length)
{
    uint8_t  trailer[BG96_QIRD_TRAILER_MAX] = {0};
    uint16_t count                          = 0;
    bool     ret                            = false;

    /* WAIT_LOOP */
    while (count < BG96_QIRD_TRAILER_MAX)
    {
        if (false == cellular_bg96_read_one(p_ctrl, &trailer[count]))
        {
            ret = cellular_bg96_qird_trailer_has_ok(trailer, count, true);
            if (false == ret)
            {
                CELLULAR_LOG_DEBUG(("BG96 QIRD trailer timeout: length=%ld count=%u sci_err=%d got=%02x %02x %02x %02x %02x %02x %02x %02x.\n",
                                    (long)length,
                                    (unsigned int)count,
                                    (int)p_ctrl->sci_ctrl.sci_err_flg,
                                    (unsigned int)trailer[0],
                                    (unsigned int)trailer[1],
                                    (unsigned int)trailer[2],
                                    (unsigned int)trailer[3],
                                    (unsigned int)trailer[4],
                                    (unsigned int)trailer[5],
                                    (unsigned int)trailer[6],
                                    (unsigned int)trailer[7]));
            }
            break;
        }

        count++;

        if (true == cellular_bg96_qird_trailer_has_ok(trailer, count, false))
        {
            ret = true;
            break;
        }
    }

    if ((false == ret) && (count >= BG96_QIRD_TRAILER_MAX))
    {
        CELLULAR_LOG_DEBUG(("BG96 QIRD trailer too long: length=%ld count=%u got=%02x %02x %02x %02x %02x %02x %02x %02x.\n",
                            (long)length,
                            (unsigned int)count,
                            (unsigned int)trailer[0],
                            (unsigned int)trailer[1],
                            (unsigned int)trailer[2],
                            (unsigned int)trailer[3],
                            (unsigned int)trailer[4],
                            (unsigned int)trailer[5],
                            (unsigned int)trailer[6],
                            (unsigned int)trailer[7]));
    }

    return ret;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_read_qird_trailer
 *********************************************************************************************************************/
#endif /* CELLULAR_TARGET_BG96 */

/***********************************************************************************************
 * Function Name  @fn            cellular_store_data
 * Description    @details       Store data received from the module in the byte queue.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_store_data(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_count <
        p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_num)
    {
        *(p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].p_recv +
            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].total_recv_count) = p_cellular_receive->data;
        p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_count++;
        p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].total_recv_count++;
    }
    else
    {
        if (CHAR_CHECK_4 == p_cellular_receive->data)
        {
            cellular_cleardata(p_ctrl, p_cellular_receive);
            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_count = 0;
            p_ctrl->p_socket_ctrl[p_cellular_receive->socket_no].receive_num   = 0;
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_store_data
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_dns_result
 * Description    @details       Process the results of dns query execution.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_dns_result(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
#if defined(CELLULAR_TARGET_BG96)
    /* BG96 emits two URCs per AT+QIDNSGIP:
     *   (1) +QIURC: "dnsgip",<err>,<count>,<ttl>   <- status only, no IP
     *   (2) +QIURC: "dnsgip","<ip>"                <- quoted IP string
     *
     * We land here at the trailing '\n' of each URC. The whole line is in
     * receive_buff. Extract the SECOND quoted token after "dnsgip" and
     * copy it (without quotes) to recv_data. Status-only URC (1) has no
     * second quoted field, so the copy is silently skipped. */
    if (CHAR_CHECK_4 == p_cellular_receive->data) /* '\n' */
    {
        if (NULL != p_ctrl->recv_data)
        {
            const char * buff  = (const char *)p_ctrl->sci_ctrl.receive_buff;
            const char * dns_q = strstr(buff, "\"dnsgip\"");
            if (NULL != dns_q)
            {
                /* Find the opening quote of the IP after "dnsgip" and ','. */
                const char * ip_start = strchr(dns_q + 8, '"'); /* 8 = strlen("\"dnsgip\"") */
                if (NULL != ip_start)
                {
                    ip_start++; /* skip opening quote */
                    const char * ip_end = strchr(ip_start, '"');
                    if ((NULL != ip_end) &&
                        ((size_t)(ip_end - ip_start) <= CELLULAR_DNS_LENGTH))
                    {
                        size_t iplen = (size_t)(ip_end - ip_start);
                        memcpy(p_ctrl->recv_data, ip_start, iplen);
                        ((char *)p_ctrl->recv_data)[iplen] = '\0';
                    }
                }
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }
    return;
#else
    uint32_t len = 0;

    if (CHAR_CHECK_5 == p_cellular_receive->data)
    {
        p_cellular_receive->tmp_recvcnt = p_cellular_receive->recv_count;
    }
    else if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_ctrl->recv_data)
        {
            len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);    //cast
            if (CELLULAR_DNS_LENGTH >= len)
            {
                sprintf(p_ctrl->recv_data, "%s", &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
            }
            else
            {
                CELLULAR_LOG_ERROR(("DNS Result Buffer Size Error\n"));
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }
    else
    {
        /* Do Nothing */
        R_BSP_NOP();
    }

    return;
#endif /* CELLULAR_TARGET_BG96 */
}
/**********************************************************************************************************************
 * End of function cellular_dns_result
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_ap_connect_status
 * Description    @details       Process connection status notification to the access point.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_ap_connect_status(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 sscanf_ret         = 0;
    int32_t                 status             = 0;
    e_atc_list_t            active_atc;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        active_atc = cellular_get_at_command(p_ctrl);

        if (ATC_CONNECT_CHECK == active_atc)
        {
            sscanf_ret = sscanf((char *) //(uint8_t *)->(char *)
                            &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                                " %ld" , &status);
            if ((1 == sscanf_ret) && (1 == status) && (CELLULAR_SYSTEM_CLOSE != p_ctrl->system_state))
            {
                p_ctrl->system_state = CELLULAR_SYSTEM_CONNECT;
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_ap_connect_status
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_ap_connect_config
 * Description    @details       Processes connection setup notifications to access points.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_ap_connect_config(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint8_t                 pdp_type[7]        = {0};
    uint8_t                 apn[6]             = {0};
    uint8_t *               p_flg[1][2]        = {0};
    int32_t                 cid                = 0;
    int32_t                 sscanf_ret         = 0;
    sci_err_t               sci_ret;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf_ret = sscanf((char *) //(uint8_t *)->(char *)
                        &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            " %ld,\"%6[0-9A-Z]\",\"%5[a-zA-Z.]\"" , &cid, pdp_type, apn);
        if ((0 < sscanf_ret) && (NULL != p_ctrl->recv_data))
        {
            p_flg[0][0]  = (uint8_t *)p_ctrl->recv_data + (7 *(cid - 1));       //(void *)->(uint8_t *)
            *p_flg[0][0] = 1;
            p_flg[0][1]  = (uint8_t *)p_ctrl->recv_data + 1 + (7 *(cid - 1));   //(void *)->(uint8_t *)
            sprintf((char *)p_flg[0][1], "%5s", apn);                           //(uint8_t *)->(char *)
        }

        cellular_cleardata(p_ctrl, p_cellular_receive);

        /* WAIT_LOOP */
        do
        {
            sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
            cellular_delay_task(1);
        } while (SCI_SUCCESS != sci_ret);

        p_ctrl->sci_ctrl.receive_buff[0] = p_cellular_receive->data;
        p_cellular_receive->recv_count++;
        if (CHAR_CHECK_1 == p_cellular_receive->data)
        {
            p_cellular_receive->job_no      = CELLULAR_GET_AP_CONNECT_CONFIG;
            p_cellular_receive->tmp_recvcnt = 9;
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_ap_connect_config
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_station_info
 * Description    @details       Notification of connected base station information.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_station_info(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 tec                = 0;
    int32_t                 stat               = 0;
    int32_t                 level              = 0;
    e_atc_list_t            ret                = ATC_LIST_MAX;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
    st_cellular_notice_t *  p_cellular_notice  = p_ctrl->recv_data;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        ret = cellular_get_at_command(p_ctrl);

        if ((ATC_GET_NOTICE_LEVEL == ret) && (NULL != p_cellular_notice))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[]->char*)
                    " %ld,%ld,\"%4s\",\"%8s\",%ld,,,\"%8s\",\"%8s\"",
                    &level,
                    &stat,
                    (char *)p_cellular_notice->ta_code,     //(&uint8_t[]->char*)
                    (char *)p_cellular_notice->cell_id,     //(&uint8_t[]->char*)
                    &tec,
                    (char *)p_cellular_notice->active_time, //(&uint8_t[]->char*)
                    (char *)p_cellular_notice->tau);        //(&uint8_t[]->char*)

            p_cellular_notice->level      = (e_cellular_network_result_t)level;//(int32_t->e_cellular_network_result_t)
            p_cellular_notice->stat       = (e_cellular_reg_stat_t)stat;       //(int32_t->e_cellular_reg_stat_t)
            p_cellular_notice->access_tec = (e_cellular_access_tec_t)tec;      //(int32_t->e_cellular_access_tec_t)
        }
        else
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[]->char*)
                                " %ld", &stat);
        }
        cellular_system_state_change(p_ctrl, stat);
        cellular_cleardata(p_ctrl, p_cellular_receive);
        memset(p_ctrl->sci_ctrl.receive_buff, 0, sizeof(p_ctrl->sci_ctrl.receive_buff));
        memset(p_cellular_receive, 0, sizeof(st_cellular_receive_t));
        p_cellular_receive->job_no = CELLULAR_RES_NONE;
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_station_info
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_control_level
 * Description    @details       Process module control level notifications.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_control_level(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 sscanf_ret         = 0;
    int32_t                 status             = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf_ret = sscanf((char *) //(uint8_t *)->(char *)
                        &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            " %ld", &status);

        if ((1 == sscanf_ret))
        {
            p_ctrl->module_status = (e_cellular_module_status_t)status; //cast
        }
        else
        {
            /* Do Nothing */
            CELLULAR_LOG_DEBUG(("Received unexpected string"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_control_level
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_cpin_status
 * Description    @details       Handle notification of sim card lock status.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_cpin_status(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_ctrl->recv_data)
        {
            len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);    //cast
            if (CELLULAR_CPIN_STATUS_LENGTH >= len)
            {
                sprintf(p_ctrl->recv_data, "%s", &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
            }
            else
            {
                CELLULAR_LOG_ERROR(("CPIN Status Buffer Size Error\n"));
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_cpin_status
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_time
 * Description    @details       Process the results of getting the date and time.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_time(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                  year               = 0;
    int32_t                  month              = 0;
    int32_t                  day                = 0;
    int32_t                  hour               = 0;
    int32_t                  min                = 0;
    int32_t                  sec                = 0;
    int32_t                  timezone           = 0;
    st_cellular_receive_t *  p_cellular_receive = cellular_receive;
    st_cellular_datetime_t * p_date_time        = p_ctrl->recv_data;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_date_time)
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[]->char*)
                    " \"%2d/%2d/%2d,%2d:%2d:%2d%3d\"\r\n",
                    &year, &month, &day, &hour, &min, &sec, &timezone);
            p_date_time->year     = (uint8_t)year;      // int32_t -> uint8_t
            p_date_time->month    = (uint8_t)month;     // int32_t -> uint8_t
            p_date_time->day      = (uint8_t)day;       // int32_t -> uint8_t
            p_date_time->hour     = (uint8_t)hour;      // int32_t -> uint8_t
            p_date_time->min      = (uint8_t)min;       // int32_t -> uint8_t
            p_date_time->sec      = (uint8_t)sec;       // int32_t -> uint8_t
            p_date_time->timezone = (int8_t)timezone;   // int32_t -> int8_t
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_time
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_imei
 * Description    @details       Process the results of getting the IMEI.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_imei(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_imei_t *    p_imei             = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);//cast
        if ((CELLULAR_MAX_IMEI_LENGTH >= (len - CELLULAR_IMEI_USELESS_CHAR)) && (NULL != p_imei))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[] -> char *)
                    "%15[0-9]", (char *)p_imei->imei);                                      //(&uint8_t[] -> char *)
        }
        else
        {
            CELLULAR_LOG_ERROR(("IMEI Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_imei
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_imsi
 * Description    @details       Process the results of getting the IMSI.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_imsi(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_imsi_t *    p_imsi             = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);    //cast
        if ((CELLULAR_MAX_IMSI_LENGTH >= (len - CELLULAR_IMSI_USELESS_CHAR)) && (NULL != p_imsi))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],     //(&uint8_t[] -> char *)
                    "%15[0-9]", (char *)p_imsi->imsi);                                          //(&uint8_t[] -> char *)
        }
        else
        {
            CELLULAR_LOG_ERROR(("IMSI Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_imsi
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_system_start
 * Description    @details       Module start-up notification.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_system_start(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (NULL != p_ctrl->recv_data)
    {
        *(uint8_t *)p_ctrl->recv_data = CELLULAR_FLG_START;    //(void *)->(uint8_t *)
    }

    cellular_cleardata(p_ctrl, p_cellular_receive);

    return;
}
/**********************************************************************************************************************
 * End of function cellular_system_start
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_disconnect_socket
 * Description    @details       Handling of Socket Disconnection Notification.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_disconnect_socket(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 sscanf_ret         = 0;
    long                    socket_no          = -1;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
#if defined(CELLULAR_TARGET_BG96)
        /* The BG96 dispatcher retains the whole '+QIURC: "closed",<connectID>'
         * slice; the RYZ014A slice below starts after '+SQNSH:'. */
        const char * p_id = strchr((const char *) //(uint8_t *)->(const char *)
                                    &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], ',');
        bool updated = false;

        if (NULL != p_id)
        {
            sscanf_ret = sscanf(p_id + 1, " %ld", &socket_no);
        }
#else
        sscanf_ret = sscanf((char *) //(uint8_t *)->(char *)
                        &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            " %ld" , &socket_no);
#endif /* CELLULAR_TARGET_BG96 */
        if ((1 == sscanf_ret) && (CELLULAR_START_SOCKET_NUMBER <= socket_no) &&
                (p_ctrl->creatable_socket >= socket_no))
        {
#if defined(CELLULAR_TARGET_BG96)
            /* Peer FIN does not release the modem's connectID or discard unread
             * data. Keep the connected lifecycle until explicit QICLOSE. */
            if (CELLULAR_SOCKET_STATUS_CLOSED !=
                    p_ctrl->p_socket_ctrl[socket_no - CELLULAR_START_SOCKET_NUMBER].socket_status)
            {
                p_ctrl->p_socket_ctrl[socket_no - CELLULAR_START_SOCKET_NUMBER].bg96_peer_closed = 1;
                updated = true;
#if BSP_CFG_RTOS_USED == (1)
                cellular_notify_socket_rx_waiter(p_ctrl, (uint8_t)(socket_no - CELLULAR_START_SOCKET_NUMBER));
#endif
            }
#else
            p_ctrl->p_socket_ctrl[socket_no - CELLULAR_START_SOCKET_NUMBER].socket_status
            = CELLULAR_SOCKET_STATUS_SOCKET;
#endif /* CELLULAR_TARGET_BG96 */
        }
#if defined(CELLULAR_TARGET_BG96)
        /* Keep the WARN-level close count without parsing the CID a second time.
         * updated is true only when an allocated socket's peer-close flag was set. */
        CELLULAR_LOG_WARN(("Socket %ld closed by the module (+QIURC: \"closed\"), updated=%d\n",
                            (1 == sscanf_ret) ? socket_no : -1L, updated ? 1 : 0));
#endif /* CELLULAR_TARGET_BG96 */

        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_disconnect_socket
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_timezone
 * Description    @details       Processing of notification of timezone information from modules.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_timezone(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_timezone
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_service_status
 * Description    @details       Get access technology and network operators.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_service_status(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 status_1           = 0;
    int32_t                 status_2           = 0;
    int32_t                 status_3           = 0;
    int32_t                 status_4           = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                " %ld,%ld,\"%ld\",%ld",
                &status_1, &status_2, &status_3, &status_4);
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_service_status
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_pdp_status
 * Description    @details       Get the state of the PDP context.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_pdp_status(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 status_1           = 0;
    int32_t                 status_2           = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                " %ld,%ld", &status_1, &status_2);
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_pdp_status
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_pdp_addr
 * Description    @details       Process for obtaining PDP addresses.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_pdp_addr(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_ctrl->recv_data)
        {
            len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);    //cast
            if (CELLULAR_PDP_ADDR_LENGTH >= len)
            {
                sprintf(p_ctrl->recv_data, "%s", &p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);
            }
            else
            {
                CELLULAR_LOG_ERROR(("Get PDP Addr Buffer Size Error\n"));
            }

        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_pdp_addr
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_psms
 * Description    @details       Get PSM configuration status.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_psms(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                    status             = 0;
    int32_t                    tau_cycle          = 0;
    int32_t                    tau_multiplier     = 0;
    int32_t                    active_cycle       = 0;
    int32_t                    active_multiplier  = 0;
    st_cellular_receive_t *    p_cellular_receive = cellular_receive;
    st_cellular_psm_config_t * p_psm_ret          = p_ctrl->recv_data;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_psm_ret)
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                    " %ld,,,\"%3d%5d\",\"%3d%5d\"",
                    &status, &tau_cycle, &tau_multiplier, &active_cycle, &active_multiplier);
            p_psm_ret->psm_mode          = (e_cellular_psm_mode_t)status;                                       //cast
            p_psm_ret->tau_cycle         = (e_cellular_tau_cycle_t)binary_conversion(tau_cycle);                //cast
            p_psm_ret->tau_multiplier    = (e_cellular_cycle_multiplier_t)binary_conversion(tau_multiplier);    //cast
            p_psm_ret->active_cycle      = (e_cellular_active_cycle_t)binary_conversion(active_cycle);          //cast
            p_psm_ret->active_multiplier = (e_cellular_cycle_multiplier_t)binary_conversion(active_multiplier); //cast
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_psms
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_edrx
 * Description    @details       Get edrx configuration status.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_edrx(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                     status             = 0;
    int32_t                     act_type           = 0;
    int32_t                     requested_edrx     = 0;
    int32_t                     provided_edrx      = 0;
    int32_t                     ptw                = 0;
    st_cellular_receive_t *     p_cellular_receive = cellular_receive;
    st_cellular_edrx_config_t * p_edrx_ret         = p_ctrl->recv_data;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if ((ATC_GET_EDRXS == p_ctrl->sci_ctrl.at_command) && (NULL != p_edrx_ret))
        {
#if defined(CELLULAR_TARGET_BG96)
            /* BG96 answers "+CEDRXS: <AcT-type>,<Requested_eDRX_value>" for each access
             * technology that uses eDRX, and "+CEDRXS: 0" when none does (AcT-type 0: not using
             * eDRX, seen on hardware). The answer has neither <mode> nor the paging time window:
             * - "+CEDRXS: 0": edrx_mode = INVALID (disabled); edrx_cycle and ptw_cycle are 0.
             * - the LTE Cat M1 line (AcT-type 4, the one atc_sqnedrx() sets): edrx_mode = ACTIVE,
             *   edrx_cycle from the value, ptw_cycle 0 (BG96 does not report it).
             * Other access technologies are ignored. The value is a string type and is read with or
             * without quotes. A value that is not in BG96_EDRX_CYCLE_VALUES has no
             * e_cellular_edrx_cycle_t and leaves the output as it was. */
            static const uint8_t s_edrx_value[] = BG96_EDRX_CYCLE_VALUES;
            const char *         p_line         =
                (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];
            uint8_t              cnt            = 0;

            if ((1 == sscanf(p_line, " %ld", &act_type)) && (0 == act_type))
            {
                p_edrx_ret->edrx_mode  = CELLULAR_EDRX_MODE_INVALID;
                p_edrx_ret->edrx_cycle = CELLULAR_EDRX_CYCLE_5_SEC;
                p_edrx_ret->ptw_cycle  = CELLULAR_PTW_CYCLE_1_SEC;
            }
            else if (((2 == sscanf(p_line, " %ld,\"%ld", &act_type, &requested_edrx)) ||
                      (2 == sscanf(p_line, " %ld,%ld", &act_type, &requested_edrx))) &&
                     (4 == act_type))
            {
                requested_edrx = binary_conversion(requested_edrx);

                /* WAIT_LOOP */
                for (cnt = 0; cnt < sizeof(s_edrx_value); cnt++)
                {
                    if ((int32_t)s_edrx_value[cnt] == requested_edrx)
                    {
                        p_edrx_ret->edrx_mode  = CELLULAR_EDRX_MODE_ACTIVE;
                        p_edrx_ret->edrx_cycle = (e_cellular_edrx_cycle_t)cnt;  //cast
                        p_edrx_ret->ptw_cycle  = CELLULAR_PTW_CYCLE_1_SEC;
                        break;
                    }
                }
            }
            else
            {
                /* another access technology, or not a value */
            }
#else
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                    " %ld,%ld,\"%ld\",\"%ld\"",
                    &status, &act_type, &provided_edrx, &ptw);
            p_edrx_ret->edrx_mode  = (e_cellular_edrx_mode_t)status;                            //cast
            p_edrx_ret->edrx_cycle = (e_cellular_edrx_cycle_t)binary_conversion(provided_edrx); //cast
            p_edrx_ret->ptw_cycle  = (e_cellular_ptw_cycle_t)binary_conversion(ptw);            //cast
#endif /* CELLULAR_TARGET_BG96 */
        }
        else
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                    " %ld,\"%ld\",\"%ld\",\"%ld\"",
                    &status, &requested_edrx, &provided_edrx, &ptw);
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_edrx
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_signal
 * Description    @details       Get signal strength levels.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_signal(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_rssi_t *    p_rssi             = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_rssi)
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *) -> (char *)
                    " %2s,%2s", (char *)p_rssi->rssi, (char *)p_rssi->ber);                 //(&uint8_t[]) -> (char *)
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_signal
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_res_command_send_sim
 * Description    @details       Get the number of the AT command being executed.
 * Arguments      @param[in]     p_ctrl -
 *                                  Pointer to managed structure.
 * Return Value   @retval        e_atc_list_t -
 *                                  AT command number being executed.
 **********************************************************************************************/
static void cellular_res_command_send_sim(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint8_t                 response[100+1]    = {0};
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                " %100s", &response);

        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_res_command_send_sim
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_timezone_info
 * Description    @details       Processing of notification of timezone information from modules.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_timezone_info(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_timezone_info
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_ind_info
 * Description    @details       Processing of notification of indicator information from modules.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_ind_info(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        p_cellular_receive = cellular_receive;
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_ind_info
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_svn
 * Description    @details       Get Software Version Number.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_svn(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_svn_t *     p_svn              = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
        if ((CELLULAR_MAX_SVN_LENGTH >= (len - CELLULAR_SVN_USELESS_CHAR)) && (NULL != p_svn))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[] -> char *)
                    " \"%2[a-zA-Z0-9]", (char *)p_svn->svn);                                //(&uint8_t[] -> char *)
        }
        else
        {
            CELLULAR_LOG_ERROR(("SVN Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_svn
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_revision
 * Description    @details       Get Revision.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_revision(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_svn_t *     p_svn              = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
        if ((CELLULAR_MAX_REVISION_LENGTH >= (len - CELLULAR_REVISION_USELESS_CHAR)) && (NULL != p_svn))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(&uint8_t[] -> char *)
                    "%9[a-zA-Z0-9.]", (char *)p_svn->revision);                             //(&uint8_t[] -> char *)
        }
        else
        {
            CELLULAR_LOG_ERROR(("Revision Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_revision
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_lrsvn
 * Description    @details       Get UE and LR software versions.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_lrsvn(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    uint8_t                 ue[]               = "UE";
    uint8_t                 lr[]               = "LR";
    st_cellular_svn_t *     p_svn              = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != strstr((char *)p_ctrl->sci_ctrl.receive_buff, (char *)ue))  //(uint8_t *)->(char *)
        {
            len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
            if ((CELLULAR_MAX_REVISION_LENGTH >= (len - CELLULAR_REVISION_USELESS_CHAR)) && (NULL != p_svn))
            {
                sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                        "%9[a-zA-Z0-9.]", (char *)p_svn->revision);                             //(uint8_t *)->(char *)
            }
            else
            {
                CELLULAR_LOG_ERROR(("Revision Buffer Size Error\n"));
            }
            cellular_cleardata(p_ctrl, p_cellular_receive);
            p_cellular_receive->job_no = CELLULAR_RES_CHECK;
        }
        if (NULL != strstr((char *)p_ctrl->sci_ctrl.receive_buff, (char *)lr))  //(uint8_t *)->(char *)
        {
            len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
            if ((CELLULAR_MAX_LR_SVN_LENGTH >= (len - CELLULAR_LR_SVN_USELESS_CHAR)) && (NULL != p_svn))
            {
                sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *)->(char *)
                        "%15[a-zA-Z0-9-.]", (char *)p_svn->lr_svn);                             //(uint8_t *)->(char *)
            }
            else
            {
                CELLULAR_LOG_ERROR(("Revision Buffer Size Error\n"));
            }
            cellular_cleardata(p_ctrl, p_cellular_receive);
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_lrsvn
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_phone_number
 * Description    @details       Get phone number.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_phone_number(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
#if defined(CELLULAR_TARGET_BG96)
    const char *             p_field            = NULL;
    size_t                   num_len            = 0;
    st_cellular_receive_t *  p_cellular_receive = cellular_receive;
    st_cellular_phonenum_t * p_phonenum         = p_ctrl->recv_data;

    /* BG96 answers '+CNUM: [<alpha>],"<number>",<type>' and leaves <alpha> empty
     * when the SIM has no name for the number ('+CNUM: ,"<number>",129'). The
     * RYZ014A parsing below needs at least one character before the first ',',
     * so it stores nothing for that line. Skip <alpha> (a quoted <alpha> may
     * contain ','), then store the digits of the quoted <number>. A leading '+'
     * (international format) is skipped so that phonenum holds digits only.
     * Only the empty-<alpha> form has been seen on BG96; the quoted-<alpha> and
     * '+' forms follow 3GPP TS 27.007 and are unconfirmed on BG96. */
    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_phonenum)
        {
            p_field = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]; //cast
            p_field = &p_field[strspn(p_field, " ")];
            if ('"' == *p_field)
            {
                p_field = strchr(&p_field[1], '"');     /* closing quote of <alpha> */
            }
            if (NULL != p_field)
            {
                p_field = strchr(p_field, ',');         /* end of <alpha> */
            }
            if ((NULL != p_field) && ('"' == p_field[1]))
            {
                p_field = &p_field[2];
                if ('+' == *p_field)
                {
                    p_field++;
                }
                num_len = strspn(p_field, "0123456789");
                if ((0 < num_len) && (CELLULAR_MAX_PHONENUM_LENGTH >= num_len) && ('"' == p_field[num_len]))
                {
                    memcpy(p_phonenum->phonenum, p_field, num_len);
                    p_phonenum->phonenum[num_len] = '\0';
                }
                else
                {
                    CELLULAR_LOG_ERROR(("Phone Number Format Error\n"));
                }
            }
            else
            {
                CELLULAR_LOG_ERROR(("Phone Number Format Error\n"));
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
#else
    uint32_t                 len                = 0;
    st_cellular_receive_t *  p_cellular_receive = cellular_receive;
    st_cellular_phonenum_t   phonenum           = {0};
    st_cellular_phonenum_t * p_phonenum         = p_ctrl->recv_data;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
        if ((CELLULAR_MAX_PHONENUM_LENGTH >= (len - CELLULAR_PHONENUM_USELESS_CHAR)) && (NULL != p_phonenum))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],     //cast
                    " %15[^,],\"%15[0-9]", (char *)&phonenum, (char *)p_phonenum->phonenum);    //cast
        }
        else
        {
            CELLULAR_LOG_ERROR(("Revision Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
#endif /* CELLULAR_TARGET_BG96 */
}
/**********************************************************************************************************************
 * End of function cellular_get_phone_number
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_iccid
 * Description    @details       Get ICCID.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_iccid(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_iccid_t *   p_iccid            = p_ctrl->recv_data;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
        if ((CELLULAR_MAX_ICCID_LENGTH >= (len - CELLULAR_ICCID_USELESS_CHAR)) && (NULL != p_iccid))
        {
#if defined(CELLULAR_TARGET_BG96)
            /* BG96 AT+QCCID answers "+QCCID: <iccid>" without quotes. As on RYZ014A only the
             * leading digits are stored; whether BG96 appends a non-digit filler such as 'F' to
             * a short ICCID is not confirmed, and such a character would not be copied. */
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t * -> char *)
                    " %22[0-9]", (char *)p_iccid->iccid);                                   //(&uint8_t[] -> char *)
#else
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t * -> char *)
                    " \"%22[0-9]", (char *)p_iccid->iccid);                                 //(&uint8_t[] -> char *)
#endif /* CELLULAR_TARGET_BG96 */
        }
        else
        {
            CELLULAR_LOG_ERROR(("ICCID Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_iccid
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_ping
 * Description    @details       PING results.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_ping(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    sci_err_t               sci_ret;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
#if defined(CELLULAR_TARGET_BG96)
        /* R_CELLULAR_Ping() waits for the result while AT+QPING is the last command sent. */
        if ((ATC_PING == p_ctrl->sci_ctrl.at_command) && (NULL != p_ctrl->recv_data))
        {
            cellular_bg96_ping_line((st_cellular_bg96_ping_t *)p_ctrl->recv_data,   //(void *)->(st_cellular_bg96_ping_t *)
                    (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //(uint8_t *)->(char *)
        }
#endif /* CELLULAR_TARGET_BG96 */
        cellular_cleardata(p_ctrl, p_cellular_receive);

        /* WAIT_LOOP */
        do
        {
            sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
            cellular_delay_task(1);
        } while (SCI_SUCCESS != sci_ret);

        p_ctrl->sci_ctrl.receive_buff[0] = p_cellular_receive->data;
        p_cellular_receive->recv_count++;
        if (CHAR_CHECK_1 == p_cellular_receive->data)
        {
            p_cellular_receive->job_no      = CELLULAR_PING;
#if defined(CELLULAR_TARGET_BG96)
            p_cellular_receive->tmp_recvcnt = 7;    /* "+QPING:" */
#else
            p_cellular_receive->tmp_recvcnt = 6;
#endif /* CELLULAR_TARGET_BG96 */
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_ping
 *********************************************************************************************************************/

#if defined(CELLULAR_TARGET_BG96)
/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_ping_line
 * Description    @details       Read one "+QPING:" line (the text after the colon) into the result that
 *                               R_CELLULAR_Ping() waits for (st_cellular_bg96_ping_t in bg96_private.h).
 *                               A reply (with a quoted address) and a request that timed out
 *                               (BG96_PING_REQUEST_TIMEOUT alone) do not end the wait; the end line does:
 *                               seven numbers, or one error code alone. Which error codes BG96 gives for one
 *                               request and which for the whole ping is not described in the manual beyond
 *                               "refer to chapter 4"; a single code other than the timeout ends the wait.
 **********************************************************************************************/
static void cellular_bg96_ping_line(st_cellular_bg96_ping_t * const p_ping, const char * const p_line)
{
    int32_t f[7] = {0};
    int     n;

    if (NULL != strchr(p_line, '"'))
    {
        return;     /* one reply: +QPING: 0,"<IP_address>",<bytes>,<time>,<ttl> */
    }

    n = sscanf(p_line, " %ld,%ld,%ld,%ld,%ld,%ld,%ld", &f[0], &f[1], &f[2], &f[3], &f[4], &f[5], &f[6]);
    if (7 == n)
    {
        p_ping->result = f[0];
        p_ping->sent   = f[1];
        p_ping->rcvd   = f[2];
        p_ping->done   = 1U;
    }
    else if ((1 == n) && (0 != f[0]) && (BG96_PING_REQUEST_TIMEOUT != f[0]))
    {
        p_ping->result = f[0];
        p_ping->done   = 1U;
    }
    else
    {
        R_BSP_NOP();    /* a request without a reply: the end line follows */
    }
}
/**********************************************************************************************************************
 * End of function cellular_bg96_ping_line
 *********************************************************************************************************************/
#endif /* CELLULAR_TARGET_BG96 */

/***********************************************************************************************
 * Function Name  @fn            cellular_get_cellinfo
 * Description    @details       Notification of cell information.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_cellinfo(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    sci_err_t               sci_ret;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);

        /* WAIT_LOOP */
        do
        {
            sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
            cellular_delay_task(1);
        } while (SCI_SUCCESS != sci_ret);

        p_ctrl->sci_ctrl.receive_buff[0] = p_cellular_receive->data;
        p_cellular_receive->recv_count++;
        if (CHAR_CHECK_1 == p_cellular_receive->data)
        {
            p_cellular_receive->job_no      = CELLULAR_GET_CELLINFO;
            p_cellular_receive->tmp_recvcnt = 9;
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_cellinfo
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_autoconnect
 * Description    @details       Get ICCID.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_autoconnect(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 type               = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_ctrl->recv_data)
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],     //(uint8_t * -> char *)
                    " %ld", &type);
            *(e_cellular_auto_connect_t *)p_ctrl->recv_data = (e_cellular_auto_connect_t)type;  //cast
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_autoconnect
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_ctm
 * Description    @details       Get Conformance Test Mode.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_ctm(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]);  //cast
        if ((CELLULAR_MAX_CTM_LENGTH >= (len - CELLULAR_CTM_USELESS_CHAR)) && (NULL != p_ctrl->recv_data))
        {
            sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], //(uint8_t *) -> (char *)
                    " %20[a-zA-Z0-9-]", (char *)p_ctrl->recv_data);                         //(void *) -> (char *)
        }
        else
        {
            CELLULAR_LOG_ERROR(("CTM Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_ctm
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_set_smcwrx
 * Description    @details       Starts a downlink continuous wave service.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_set_smcwrx(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);
        p_cellular_receive->job_no = CELLULAR_RES_CHECK;
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_set_smcwrx
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_set_smcwtx
 * Description    @details       Starts an uplink continuous wave service.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_set_smcwtx(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);
        p_cellular_receive->job_no = CELLULAR_RES_CHECK;
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_set_smcwtx
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_shutdown_info
 * Description    @details       Shutdown notification from module.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_shutdown_info(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (NULL != p_ctrl->recv_data)
    {
        *(uint8_t *)p_ctrl->recv_data = CELLULAR_FLG_SHUTDOWN;   //(void *)->(uint8_t *)
    }

    cellular_cleardata(p_ctrl, p_cellular_receive);

    return;
}
/**********************************************************************************************************************
 * End of function cellular_shutdown_info
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_firmupgrade_info
 * Description    @details       Firm Upgrade Status Notification.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_firmupgrade_info(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint32_t                len                = 0;
    sci_err_t               sci_ret;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        if (NULL != p_ctrl->recv_data)
        {
            if (NULL != strstr((char *)p_ctrl->recv_data, CELLULAR_GET_UPDATE_STATE))   //cast
            {
                len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[2]);      //cast
                if (CELLULAR_UPDATE_STATE_LENGTH >= len)
                {
                    sprintf(p_ctrl->recv_data, "%s", &p_ctrl->sci_ctrl.receive_buff[2]);
                }
                else
                {
                    CELLULAR_LOG_ERROR(("Firm Upgrade info Buffer Size Error\n"));
                }
            }
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);

        /* WAIT_LOOP */
        while (1)
        {
            /* WAIT_LOOP */
            do
            {
                sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
                cellular_delay_task(1);
            } while (SCI_SUCCESS != sci_ret);

            p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->recv_count] = p_cellular_receive->data;
            p_cellular_receive->recv_count++;

            if (CHAR_CHECK_4 == p_cellular_receive->data)
            {
                /* WAIT_LOOP */
                do
                {
                    sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
                    cellular_delay_task(1);
                } while (SCI_SUCCESS != sci_ret);

                cellular_charcheck(p_ctrl, p_cellular_receive);

                break;
            }
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_firmupgrade_info
 *********************************************************************************************************************/


/***********************************************************************************************
 * Function Name  @fn            cellular_get_certificate
 * Description    @details       Retrieve the written certificate.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_get_certificate(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    uint8_t *               p_recv             = p_ctrl->recv_data;
    uint32_t                len                = 0;
    sci_err_t               sci_ret;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        len = (uint32_t)strlen((char *)&p_ctrl->sci_ctrl.receive_buff[2]);    //cast
        if ((CELLULAR_ATC_RESPONSE_BUFF_SIZE >= len) && (NULL != p_ctrl->recv_data))
        {
            sprintf(p_ctrl->recv_data, "%s", &p_ctrl->sci_ctrl.receive_buff[2]);
        }
        else
        {
            CELLULAR_LOG_ERROR(("Get certificate Buffer Size Error\n"));
        }
        cellular_cleardata(p_ctrl, p_cellular_receive);

        /* WAIT_LOOP */
        while (1)
        {
            /* WAIT_LOOP */
            do
            {
                sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
                cellular_delay_task(1);
            } while (SCI_SUCCESS != sci_ret);

            if ('\r' != p_cellular_receive->data)
            {
                if (CELLULAR_ATC_RESPONSE_BUFF_SIZE > len)
                {
                    p_recv[len] = p_cellular_receive->data;
                    len++;
                }

                /* WAIT_LOOP */
                do
                {
                    sci_ret = cellular_sci_receive(p_ctrl, &p_cellular_receive->data, 1);
                    cellular_delay_task(1);
                    if (SCI_SUCCESS == sci_ret)
                    {
                        if (CELLULAR_ATC_RESPONSE_BUFF_SIZE > len)
                        {
                            p_recv[len] = p_cellular_receive->data;
                            len++;
                        }
                    }
                } while ((SCI_SUCCESS != sci_ret) || (CHAR_CHECK_4 != p_cellular_receive->data));
            }
            else
            {
                if (CELLULAR_ATC_RESPONSE_BUFF_SIZE > p_cellular_receive->recv_count)
                {
                    p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->recv_count] = p_cellular_receive->data;
                    p_cellular_receive->recv_count++;
                }
                else
                {
                    CELLULAR_LOG_ERROR(("Get Certificate Buffer Size Error\n"));
                }
                break;
            }
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_get_certificate
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_pdp_deact
 * Description    @details       Log that the network deactivated a PDP context.
 *                               BG96 sends '+QIURC: "pdpdeact",<contextID>'. The line is
 *                               logged at WARN so that it can be counted without the DEBUG
 *                               log (r_cellular #21). The driver state is left as it is.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_pdp_deact(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;
    int32_t                 context_id         = -1;

    if (CHAR_CHECK_4 == p_cellular_receive->data) /* '\n' */
    {
        const char * p_line = (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt]; //cast
        const char * p_id   = strstr(p_line, "\",");

        if ((NULL == p_id) || (1 != sscanf(p_id + 2, "%ld", &context_id)))  /* 2 = strlen("\",") */
        {
            context_id = -1;
        }
        CELLULAR_LOG_WARN(("PDP context %ld deactivated by the network (+QIURC: \"pdpdeact\")\n", context_id));
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_pdp_deact
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_response_skip
 * Description    @details       Processing of notification of time information from modules.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
#if defined(CELLULAR_TARGET_BG96)
/* Called on a complete line while an AT response is pending.  Keep verbose
 * CME errors as errors, but never mistake their text for a numeric code. */
static bool cellular_bg96_cme_error(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    const char *p = (const char *)&p_ctrl->sci_ctrl.receive_buff[cellular_receive->tmp_recvcnt];
    int32_t value = 0;
    bool digits = false;
    if ((CELLULAR_ATC_RESPONSE_UNCONFIRMED != p_ctrl->sci_ctrl.atc_flg) ||
        (0 != strncmp(p, "+CME ERROR:", 11)))
    {
        return false;
    }
    p += 11;
    while (' ' == *p) { p++; }
    while ((*p >= '0') && (*p <= '9'))
    {
        digits = true;
        if (value > (INT32_MAX - (*p - '0')) / 10) { digits = false; break; }
        value = value * 10 + (*p - '0');
        p++;
    }
    if (digits && (('\r' == *p) || ('\n' == *p)))
    {
        p_ctrl->sci_ctrl.cme_error = value;
    }
    cellular_set_atc_response(p_ctrl, ATC_RETURN_ERROR);
    cellular_memclear(p_ctrl, cellular_receive);
    return true;
}
#endif

static void cellular_response_skip(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
#if defined(CELLULAR_TARGET_BG96)
        const char * slice =
            (const char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt];

        cellular_qiopen_result(p_ctrl, p_cellular_receive);
        /* Every URC and response of BG96 has a ':' after its name, and the +QIURC types that this driver causes
         * are in the response table. A line without the ':' or an unmatched +QIURC / "recv" lost characters. */
        if ((NULL == strchr(slice, CHAR_CHECK_3)) || (0 == strncmp(slice, "+QIURC", 6)) ||
            (NULL != strstr(slice, "recv\"")))
        {
            cellular_bg96_malformed_urc(p_ctrl, p_cellular_receive);
        }
#endif /* CELLULAR_TARGET_BG96 */
        CELLULAR_LOG_DEBUG(("SKIP URC\n"));
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_response_skip
 *********************************************************************************************************************/

#if defined(CELLULAR_TARGET_BG96)
/***********************************************************************************************
 * Function Name  @fn            cellular_qiopen_result
 * Description    @details       Process BG96 socket connect completion URC.
 **********************************************************************************************/
static void cellular_qiopen_result(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int32_t                 socket_no          = 0;
    int32_t                 result             = -1;
    int32_t                 sscanf_ret         = 0;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (NULL != strstr((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt], "+QIOPEN:"))
    {
        sscanf_ret = sscanf((char *)&p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->tmp_recvcnt],
                            "+QIOPEN: %ld,%ld",
                            &socket_no,
                            &result);
        if (2 == sscanf_ret)
        {
            uint8_t sidx = (uint8_t)socket_no - CELLULAR_START_SOCKET_NUMBER;
            if (sidx < p_ctrl->creatable_socket)
            {
                p_ctrl->sci_ctrl.active_connect_socket = sidx;
                p_ctrl->sci_ctrl.active_connect_result = (int16_t)result;
                p_ctrl->sci_ctrl.active_connect_flg    = 1;
            }
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_qiopen_result
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_bg96_malformed_urc
 * Description    @details       Log a URC line that lost characters, with the number of SCI receive errors.
 **********************************************************************************************/
static void cellular_bg96_malformed_urc(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    char            line[BG96_MALFORMED_URC_LOG_MAX + 1U] = {0};
    uint32_t        cnt                                   = 0;
    const uint8_t * p_line = &p_ctrl->sci_ctrl.receive_buff[cellular_receive->tmp_recvcnt];

    /* The position in a reply to a GNSS location request is not logged. */
    if ((ATC_GNSS_LOCATION != p_ctrl->sci_ctrl.at_command) ||
        (CELLULAR_ATC_RESPONSE_UNCONFIRMED != p_ctrl->sci_ctrl.atc_flg))
    {
        /* WAIT_LOOP */
        while ((cnt < BG96_MALFORMED_URC_LOG_MAX) && (0x20 <= p_line[cnt]) && (0x7e >= p_line[cnt]))
        {
            line[cnt] = (char)p_line[cnt];  //(uint8_t)->(char)
            cnt++;
        }
        CELLULAR_LOG_WARN(("Malformed URC %s, SCI receive errors=%lu, last=%d\n",
                            line,
                            (unsigned long)p_ctrl->sci_ctrl.sci_err_count,
                            (int)p_ctrl->sci_ctrl.sci_err_flg));
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_bg96_malformed_urc
 *********************************************************************************************************************/
#endif /* CELLULAR_TARGET_BG96 */

/***************************************************************************************************
 * Function Name  @fn            cellular_exit
 * Description    @details       Detecting Exit.
 *                               After this error detection, the module is automatically restarted.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **************************************************************************************************/
static void cellular_exit(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_4 == p_cellular_receive->data)
    {
        cellular_cleardata(p_ctrl, p_cellular_receive);
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_exit
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_memclear
 * Description    @details       Clear memory.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_memclear(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

#if defined(CELLULAR_TARGET_BG96)
    if ((ATC_GNSS_LOCATION != p_ctrl->sci_ctrl.at_command) ||
        (CELLULAR_ATC_RESPONSE_UNCONFIRMED != p_ctrl->sci_ctrl.atc_flg))
#endif
    {
        CELLULAR_LOG_DEBUG(("clear buff = %s\n", p_ctrl->sci_ctrl.receive_buff));
    }

    memset(p_ctrl->sci_ctrl.receive_buff, 0, sizeof(p_ctrl->sci_ctrl.receive_buff));
    memset(p_cellular_receive, 0, sizeof(st_cellular_receive_t));
    p_cellular_receive->job_no = CELLULAR_RES_NONE;

    return;
}
/**********************************************************************************************************************
 * End of function cellular_memclear
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_system_state_change
 * Description    @details       Update system_state.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in]     stat -
 *                                  Updated system_state.
 **********************************************************************************************/
static void cellular_system_state_change(st_cellular_ctrl_t * p_ctrl, int32_t stat)
{
    const e_cellular_system_status_t before = p_ctrl->system_state;

    if (CELLULAR_SYSTEM_CLOSE != p_ctrl->system_state)
    {
        if ((1 == stat) || (5 == stat))
        {
            p_ctrl->system_state = CELLULAR_SYSTEM_CONNECT;
        }
        else if ((0 == stat) || (4 == stat) || (80 == stat))
        {
            p_ctrl->system_state = CELLULAR_SYSTEM_OPEN;
        }
        else
        {
            p_ctrl->system_state = CELLULAR_SYSTEM_OPEN;
        }
    }

    /* A change of the network registration is logged so that it can be counted without
     * the DEBUG log (r_cellular #21): WARN when the module leaves CONNECT, INFO otherwise.
     * 0 = CLOSE, 1 = OPEN, 2 = CONNECT (e_cellular_system_status_t). */
    if (before != p_ctrl->system_state)
    {
        if (CELLULAR_SYSTEM_CONNECT == before)
        {
            CELLULAR_LOG_WARN(("Network registration lost: stat=%ld, system state %d -> %d\n",
                                stat, (int)before, (int)p_ctrl->system_state));   //cast
        }
        else
        {
            CELLULAR_LOG_INFO(("Network registration changed: stat=%ld, system state %d -> %d\n",
                                stat, (int)before, (int)p_ctrl->system_state));   //cast
        }
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_system_state_change
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_get_at_command
 * Description    @details       Get the number of the AT command being executed.
 * Arguments      @param[in]     p_ctrl -
 *                                  Pointer to managed structure.
 * Return Value   @retval        e_atc_list_t -
 *                                  AT command number being executed.
 **********************************************************************************************/
static e_atc_list_t cellular_get_at_command(st_cellular_ctrl_t * const p_ctrl)
{
    return p_ctrl->sci_ctrl.at_command;
}
/**********************************************************************************************************************
 * End of function cellular_get_at_command
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_set_atc_response
 * Description    @details       Stores responses to AT commands.
 * Arguments      @param[in/out] p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in]     result -
 *                                  Response from module.
 **********************************************************************************************/
static void cellular_set_atc_response(st_cellular_ctrl_t * const p_ctrl, const e_cellular_atc_return_t result)
{
    if (CELLULAR_ATC_RESPONSE_UNCONFIRMED == p_ctrl->sci_ctrl.atc_flg)
    {
        p_ctrl->sci_ctrl.atc_res = result;
        p_ctrl->sci_ctrl.atc_flg = CELLULAR_ATC_RESPONSE_CONFIRMED;
#if BSP_CFG_RTOS_USED == (1)
        if (NULL != p_ctrl->sci_ctrl.atc_wait_taskhandle)
        {
            (void)xTaskNotifyGiveIndexed((TaskHandle_t)p_ctrl->sci_ctrl.atc_wait_taskhandle,
                                            CELLULAR_TASK_NOTIFY_INDEX);
        }
#endif
#if defined(CELLULAR_TARGET_BG96)
        if (ATC_GNSS_LOCATION != p_ctrl->sci_ctrl.at_command)
#endif
        {
            CELLULAR_LOG_DEBUG(("received AT command response: %s", p_ctrl->sci_ctrl.receive_buff));
        }
    }
    return;
}
/**********************************************************************************************************************
 * End of function cellular_set_atc_response
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_notify_socket_rx_waiter
 * Description    @details       Wake the task blocked in R_CELLULAR_ReceiveSocket when a socket
 *                               receive URC makes data available.
 **********************************************************************************************/
static void cellular_notify_socket_rx_waiter(st_cellular_ctrl_t * const p_ctrl, const uint8_t socket_idx)
{
#if BSP_CFG_RTOS_USED == (1)
    if ((socket_idx < p_ctrl->creatable_socket) &&
        (NULL != p_ctrl->p_socket_ctrl[socket_idx].rx_wait_taskhandle))
    {
        (void)xTaskNotifyGiveIndexed((TaskHandle_t)p_ctrl->p_socket_ctrl[socket_idx].rx_wait_taskhandle,
                                        CELLULAR_TASK_NOTIFY_INDEX);
    }
#else
    (void)p_ctrl;
    (void)socket_idx;
#endif
    return;
}
/**********************************************************************************************************************
 * End of function cellular_notify_socket_rx_waiter
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_cleardata
 * Description    @details       Clear memory.
 * Arguments      @param[in]     p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_cleardata(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    int16_t                 cnt;
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

#if CELLULAR_CFG_URC_CHARGET_ENABLED == 1
#if defined(CELLULAR_TARGET_BG96)
    if ((ATC_GNSS_LOCATION != p_ctrl->sci_ctrl.at_command) ||
        (CELLULAR_ATC_RESPONSE_UNCONFIRMED != p_ctrl->sci_ctrl.atc_flg))
#endif
    {
        CELLULAR_CFG_URC_CHARGET_FUNCTION(p_ctrl->sci_ctrl.receive_buff);
    }
#endif

    /* WAIT_LOOP */
    for (cnt = 0; cnt < CELLULAR_ATC_RESPONSE_BUFF_SIZE; cnt++)
    {
        if ((p_ctrl->sci_ctrl.receive_buff[cnt] < 0x20) || (p_ctrl->sci_ctrl.receive_buff[cnt] > 0x7e))
        {
            if ('\0' == p_ctrl->sci_ctrl.receive_buff[cnt])
            {
                cnt = CELLULAR_ATC_RESPONSE_BUFF_SIZE;
            }
            else if (('\n' != p_ctrl->sci_ctrl.receive_buff[cnt]) && ('\r' != p_ctrl->sci_ctrl.receive_buff[cnt]))
            {
                p_ctrl->sci_ctrl.receive_buff[cnt] = 0;
            }
            else
            {
                /* Do Nothing */
                R_BSP_NOP();
            }
        }
    }
    p_ctrl->sci_ctrl.receive_buff[CELLULAR_ATC_RESPONSE_BUFF_SIZE-1] = (uint8_t)CHAR_END;   //cast
#if defined(CELLULAR_TARGET_BG96)
    if ((ATC_GNSS_LOCATION != p_ctrl->sci_ctrl.at_command) ||
        (CELLULAR_ATC_RESPONSE_UNCONFIRMED != p_ctrl->sci_ctrl.atc_flg))
#endif
    {
        CELLULAR_LOG_DEBUG(("URC = %s\n", p_ctrl->sci_ctrl.receive_buff));
    }

    memset(p_ctrl->sci_ctrl.receive_buff, 0, sizeof(p_ctrl->sci_ctrl.receive_buff));
    memset(p_cellular_receive, 0, sizeof(st_cellular_receive_t));
    p_cellular_receive->job_no = CELLULAR_RES_NONE;

    return;
}
/**********************************************************************************************************************
 * End of function cellular_cleardata
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            cellular_charcheck
 * Description    @details       Character check.
 * Arguments      @param[in]     p_ctrl -
 *                                  Pointer to managed structure.
 *                @param[in/out] cellular_receive -
 *                                  Pointer to structure for analysis processing.
 **********************************************************************************************/
static void cellular_charcheck(st_cellular_ctrl_t * p_ctrl, st_cellular_receive_t * cellular_receive)
{
    st_cellular_receive_t * p_cellular_receive = cellular_receive;

    if (CHAR_CHECK_1 == p_cellular_receive->data)
    {
        p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->recv_count] = p_cellular_receive->data;
        p_cellular_receive->recv_count++;
        p_cellular_receive->job_status = JOB_STATUS_COLON_CHECK;
    }
    else if (CHAR_CHECK_2 == p_cellular_receive->data)
    {
        p_cellular_receive->job_no = CELLULAR_RES_GO_SEND;
    }
    else if (CHAR_CHECK_7 == p_cellular_receive->data)
    {
        p_cellular_receive->recv_count = 1;
    }
    else
    {
        p_ctrl->sci_ctrl.receive_buff[p_cellular_receive->recv_count] = p_cellular_receive->data;
        p_cellular_receive->recv_count++;
        p_cellular_receive->job_no = CELLULAR_RES_CHECK;
    }

    return;
}
/**********************************************************************************************************************
 * End of function cellular_charcheck
 *********************************************************************************************************************/

/***********************************************************************************************
 * Function Name  @fn            binary_conversion
 * Description    @details       Convert binary numbers to decimal numbers.
 **********************************************************************************************/
static int32_t binary_conversion(int32_t binary)
{
    int32_t decimal = 0;
    int32_t base    = 1;

    /* WAIT_LOOP */
    while (binary > 0)
    {
        decimal = decimal + ((binary % 10) * base);
        binary  = binary / 10;
        base    = base * 2;
    }

    return decimal;
}
/**********************************************************************************************************************
 * End of function binary_conversion
 *********************************************************************************************************************/
