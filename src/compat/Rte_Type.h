/* Public source maintenance note. */
#ifndef HOST_RTE_TYPE_H
#define HOST_RTE_TYPE_H
#include "Std_Types.h"
/* 未在PDC任务使用，仅为当前公共DECE头文件提供StbM结构声明；不实现时间同步服务。 */
typedef struct { uint8 timeBaseStatus; uint32 nanoseconds; uint16 secondsHi; uint32 seconds; } StbM_TimeStampType;
#endif
