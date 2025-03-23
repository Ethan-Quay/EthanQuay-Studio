/* Public source maintenance note. */
/* 当前工程宿主日志和虚拟时钟；AI协作草稿，责任工程师待确认。 */
#include "host_platform.h"
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
static uint64 qht_virtual_clock_milliseconds;
/* 函数名称: QHT_SetVirtualClock
 * 功能描述: 接受回放已排序时间，单位毫秒；只改变宿主时钟，不访问真实硬件。 */
void QHT_SetVirtualClock(uint64 milliseconds){qht_virtual_clock_milliseconds=milliseconds;}
/* 函数名称: CpApTimeManager_NoVlan_Slave_GetCurrentTime
 * 功能描述: 向算法提供虚拟时间；同步有效位保持0，不能冒充实车同步时间。 */
Std_ReturnType CpApTimeManager_NoVlan_Slave_GetCurrentTime(StbM_TimeStampType *stamp,StbM_UserDataType *data){
 if(!stamp||!data)return 1;memset(stamp,0,sizeof(*stamp));memset(data,0,sizeof(*data));
 stamp->seconds=(uint32)(qht_virtual_clock_milliseconds/1000);stamp->secondsHi=(uint16)(qht_virtual_clock_milliseconds/1000>>32);
 stamp->nanoseconds=(uint32)(qht_virtual_clock_milliseconds%1000)*1000000;return 0;
}
/* 函数名称: McuLog_Printf
 * 功能描述: 保留当前算法日志，输出到宿主stdout；不写固件或网络。 */
void McuLog_Printf(uint32 level,uint32 module,uint32 error,uint32 route,uint32 line,const char *file,const char *format,...){
 va_list args;(void)level;(void)module;(void)error;(void)route;(void)line;(void)file;
 if(!format)return;va_start(args,format);vfprintf(stdout,format,args);va_end(args);fflush(stdout);
}
/* 函数名称: McuLog_Printf_Init
 * 功能描述: 初始化阶段日志输出，接口参数不用于伪造业务状态。 */
void McuLog_Printf_Init(uint32 level,uint32 module,uint32 error,const char *format,...){
 va_list args;(void)level;(void)module;(void)error;if(!format)return;va_start(args,format);vfprintf(stdout,format,args);va_end(args);
}
