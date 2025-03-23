/* Public source maintenance note. */
/**
 * Host-only boundary for RawSns PVDF-to-wave-mode dependencies.
 * Ordinary 0x6F4..0x6FF ASC replay contains post-adapter RawSns snapshots,
 * not complete PVDF/UCL producer inputs. Never report fabricated UCL validity.
 * Keep the real SnsRawData_Prg.c and adapt_rawsns.c unmodified. A complete PVDF
 * fixture may call their converter, but the real RawSns invalid-UCL fallback
 * does NOT constitute a replay/validation of the upstream UCL algorithm.
 */
#include <data_io/dataOutput_adi.h>
#include <string.h>

void g_adiGetMsgUcl_vd(gType_UclOutputFrame_st *out)
{
    if (out == NULL) return;
    (void)memset(out, 0, sizeof(*out));
    out->StructLen_ui16 = (UInt16)sizeof(*out);
    out->Internal_st.Level_en = UclLevel_Unknown_enm;
    out->Internal_st.Reason_en = UclReason_OperatingProfileUnavailable_enm;
    out->External_st.Valid_bl = FALSE;
    out->External_st.Level_en = UclLevel_Unknown_enm;
    out->External_st.Reason_en = UclReason_OperatingProfileUnavailable_enm;
    out->External_st.DecisionSource_en = UclDecisionSource_Invalid_enm;
}
