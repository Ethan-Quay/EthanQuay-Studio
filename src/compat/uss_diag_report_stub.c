/* Public source maintenance note. */
/**
 * @file uss_diag_report_stub.c
 * @brief Host-simulation compatibility for the sensor interface.
 *
 * The formal MCU build links Modules/uss/mp/diag_report/mp_report.c.  The
 * replay DLL intentionally does not pull in the complete FSV diagnostic
 * stack; raw sensor status is supplied by the replay input path instead.
 * Keep this symbol only at the host boundary so USS_Interface_Sensor.c can
 * be compiled with the same source as the MCU build.
 */
#include <uss/mp/diag_report/mp_report.h>

const gType_AllUssDtc_st *g_GetAllUssDtc_pst(void)
{
    static const gType_AllUssDtc_st s_HostAllUssDtc_st = {0};
    return &s_HostAllUssDtc_st;
}
