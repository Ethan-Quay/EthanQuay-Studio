/* Public source maintenance note. */
/* 当前工程宿主的平台适配：只改变存储段与日志/虚拟时钟，不进入固件。
 * AI协作草稿，责任工程师待确认。 */
#ifndef QHT_CURRENT_HOST_PLATFORM_H
#define QHT_CURRENT_HOST_PLATFORM_H
#include "Std_Types.h"
#include "Rte_Type.h"
#undef __BSS_DLMU5
#undef __BSS_PSPR5
#undef __BSS_LMU_USS
#undef __DATA_DLMU5
#undef __DATA_PSPR5
#undef __DATA_LMU_USS
#undef __CONST_USS
#define __BSS_DLMU5
#define __BSS_PSPR5
#define __BSS_LMU_USS
#define __DATA_DLMU5
#define __DATA_PSPR5
#define __DATA_LMU_USS
#define __CONST_USS
void McuLog_Printf(uint32 level,uint32 module,uint32 error,uint32 route,uint32 line,const char *file,const char *format,...);
void McuLog_Printf_Init(uint32 level,uint32 module,uint32 error,const char *format,...);
Std_ReturnType CpApTimeManager_NoVlan_Slave_GetCurrentTime(StbM_TimeStampType *stamp,StbM_UserDataType *data);
void QHT_SetVirtualClock(uint64 milliseconds);
#endif
