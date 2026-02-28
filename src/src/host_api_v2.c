/* Public source maintenance note. */
/*******************************************************************************
 * @file               host_api_v2.c
 * @brief              当前源码车身/DECE/PDC宿主夹具及只读诊断；不进入MCU构建
 * @author             阙华庭（Ethan Quay）
 * @Version            V0.3
 * @date               2026-10-12 10:24:21
 * Public source adapter
*******************************************************************************/
#include <stdint.h>
#include <string.h>
#include <math.h>
#include "Pdc_Manage.h"
#include "PDC_Outsignal.h"
#include "CAN_IL.h"
#include "SnsRawData_Int.h"
#include "uss/interface/USS_Interface_vehicle.h"
#include "uss/interface/USS_Interface_Sensor.h"
#include "PDC_InputData_Int.h"
#include "DE_CE_Manage.h"
#include "DECE_EchoFilter.h"
#include "PDC_EchoFilterAndSigGroup_Int.h"
#include "PDC_DisFollow_Int.h"
#include "PDC_DisCaclulate_Type.h"
#include "SDW_int.h"
#include "mathlib/libmath_api.h"
#define CDDBSW_CODE
#include "Com_Interface_Can0.h"
#define EXPORT __declspec(dllexport)
_Static_assert(sizeof(uint32)==4,"MCU uint32");
_Static_assert(sizeof(MDC_VehStatus_Can0_MSGType)==48,"CAN301 length");
MDC_VehStatus_Can0_MSGType MDC_VehStatus_Can0_pool;
Time_SYNC_Can0_MSGType Time_SYNC_Can0_pool;
/* RawSns存储/读取/初始化由正式SnsRawData_Prg.c唯一提供；宿主只注入已录快照。 */
static uint32 s_time_ms;
static uint32 s_can_time_ms;
static int s_initialized,s_controlled,s_can_seen,s_odo_seen;
static ODO_OutputDataType s_odo;
/* 仅宿主回灌的公开输入快照，不作为真实301或底层CAN生产者。 */
static double s_vehicle_snapshot[11];
static uint32 s_snapshot_time_ms;
static int s_snapshot_seen,s_snapshot_active;
/****************************************************************************
 * 函数名称: g_adiGetVehPosOdo_bl
 * 功能描述: 明确宿主未实现底层ODO生产服务；不返回伪正常位姿。
 * 输入参数: out--公开ODO输出结构，可NULL；本桩不使用其内容。
 * 输出参数: 无；不写out。
 * 返回值: 恒FALSE表示此生产服务未实现。
 * 其它说明: 录制位姿由另一个已声明RTE写接口注入，不替换工程人员实现。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
Boolean g_adiGetVehPosOdo_bl(gType_VehPosOdo_st *out)
{(void)out;return FALSE;}
/****************************************************************************
 * 函数名称: g_libm_ReducePrecision_si32
 * 功能描述: 提供未执行ODO分支所需的隔离数学兼容桩。
 * 输入参数: value--有符号整数；bits--0~31，超界为保护路径。
 * 输出参数: 无
 * 返回值: 右移后的整数，bits>=32保护返回0。
 * 其它说明: 只用于宿主链接，不验收原数学库；ODO生产桩返回FALSE，该分支不运行。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
SInt32 g_libm_ReducePrecision_si32(SInt32 value,UInt8 bits)
{return bits<32?value>>bits:0;}
/****************************************************************************
 * 函数名称: g_libm_Sin_si16
 * 功能描述: 为隔离宿主提供Q12角度/Q14正弦兼容桩。
 * 输入参数: angle--SInt16弧度Q12。
 * 输出参数: 无
 * 返回值: SInt16正弦Q14，范围-16384~16384。
 * 其它说明: 浮点近似，仅用于未执行ODO分支，不报告原数学库验证。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
SInt16 g_libm_Sin_si16(SInt16 angle)
{return (SInt16)(sinf((float)angle/4096.0f)*16384.0f);}
/****************************************************************************
 * 函数名称: g_libm_Cos_si16
 * 功能描述: 为隔离宿主提供Q12角度/Q14余弦兼容桩。
 * 输入参数: angle--SInt16弧度Q12。
 * 输出参数: 无
 * 返回值: SInt16余弦Q14，范围-16384~16384。
 * 其它说明: 浮点近似，仅用于未执行ODO分支，不报告原数学库验证。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
SInt16 g_libm_Cos_si16(SInt16 angle)
{return (SInt16)(cosf((float)angle/4096.0f)*16384.0f);}
/****************************************************************************
 * 函数名称: Uss_GetMsTimer
 * 功能描述: 读取虚拟毫秒时钟，不依赖PC墙上时间驱动算法。
 * 输入参数: 无
 * 输出参数: 无
 * 返回值: uint32毫秒值，由HostV2_Tick推进。
 * 其它说明: 单线程，不修改状态，不证明MCU硬件定时器或真实调度。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
uint32 Uss_GetMsTimer(void){return s_time_ms;}
/****************************************************************************
 * 函数名称: HostV2_Init
 * 功能描述: 一次冷启动当前DECE/PDC；未知探头按故障/无效输入处理。
 * 输入参数: controlled--0严格缺失策略、1明确受控VMM/PAS假设，其它非法。
 * 输出参数: 无；初始化公开输入与当前算法。
 * 返回值: 0成功，-1重复初始化或profile非法。
 * 其它说明: 强制R宏0；同一DLL禁止重初始化，批处理必须新进程。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
EXPORT int HostV2_Init(int controlled)
{
 int g,c,k;if(s_initialized||controlled<0||controlled>1)return -1;s_controlled=controlled;
 memset(GstrSnsRawData,0,sizeof(GstrSnsRawData));
 Ult_Device_PowerOn_Init();
 /* 正式初始化默认NORMAL；离线未知/未到达探头仍明确FAILED，不能伪造有效输入。 */
 for(g=0;g<2;g++)for(c=0;c<6;c++){
  RawSnsRawDataType *raw=RawSnsReadSnsRawdata((RawSnsGroupType)g,(RawSnsChannelType)c);
  if(!raw)return -1;raw->enuPDCSnsWorkSts=RAW_SNS_STS_FAILED;
 }
 {
 RadarSta_enum_t fault=RADAR_INFO_FAULT;
 void(*writes[12])(RadarSta_enum_t*)={WriteCAN_AppSignal_Fls_Sta,WriteCAN_AppSignal_Fl_Sta,WriteCAN_AppSignal_Fml_Sta,WriteCAN_AppSignal_Fmr_Sta,WriteCAN_AppSignal_Fr_Sta,WriteCAN_AppSignal_Frs_Sta,WriteCAN_AppSignal_Rls_Sta,WriteCAN_AppSignal_Rl_Sta,WriteCAN_AppSignal_Rml_Sta,WriteCAN_AppSignal_Rmr_Sta,WriteCAN_AppSignal_Rr_Sta,WriteCAN_AppSignal_Rrs_Sta};
 for(k=0;k<12;k++)writes[k](&fault);
 }
 DE_CE_PowerOn_Init();PDC_PowerOn_Init();s_initialized=1;return 0;
}
/****************************************************************************
 * 函数名称: HostV2_SetCan
 * 功能描述: 把录制301/304字节注入真实CAN0类型池，当前getter与车身C代码负责解码。
 * 输入参数: id--0x301/0x304；data--非NULL；length--48/8；time_ms--uint32回灌接收毫秒。
 * 输出参数: 无；更新宿主拥有的CAN生产输入和最近时间。
 * 返回值: 0成功，-1指针/长度错误，-2未初始化，-4未声明ID。
 * 其它说明: 不运行实际CAN/COM、校验和或E2E接收栈；调用方按时间顺序注入。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
EXPORT int HostV2_SetCan(uint32_t id,const uint8_t *data,int length,uint32_t time_ms)
{
 if(!s_initialized)return -2;if(!data)return -1;
 if(id==0x301){if(length!=48)return -1;memcpy(MDC_VehStatus_Can0_pool.byte,data,48);s_can_seen=1;s_can_time_ms=time_ms;return 0;}
 if(id==0x304){if(length!=8)return -1;memcpy(Time_SYNC_Can0_pool.byte,data,8);return 0;}
 return -4;
}
/****************************************************************************
 * 函数名称: HostV2_SetOdo
 * 功能描述: 通过已记录6F3位姿补充宿主输入，不运行底层ODO。
 * 输入参数: data--非NULL的3个finite float，X/Y单位mm、航向rad；count必须3。
 * 输出参数: 无；缓存录制位姿供公开RTE写接口使用。
 * 返回值: 0成功，-1参数/非有限数错误，-2未初始化。
 * 其它说明: 来源仅为同期已录快照，不从未来帧回填，不声称ODO生产者通过。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 * 2026-10-12 10:24:21     V0.3         阙华庭       车辆ODO及RawSns统一毫米，取消缩放
 ****************************************************************************/
EXPORT int HostV2_SetOdo(const float *data,int count)
{
 if(!s_initialized)return -2;if(!data||count!=3)return -1;
 if(!isfinite(data[0])||!isfinite(data[1])||!isfinite(data[2]))return -1;
 s_odo.fX=data[0];s_odo.fY=data[1];s_odo.fAngle=data[2];s_odo.fSinAngle=sinf(data[2]);s_odo.fCosAngle=cosf(data[2]);s_odo_seen=1;return 0;
}
/****************************************************************************
 * 函数名称: HostV2_SetRaw
 * 功能描述: 更新公开RawSns生产边界和已声明探头状态，不改算法私有缓存。
 * 输入参数: group/channel--0~1/0~5；v--非NULL的42个uint32，见Python raw_values契约；count=42；time_ms为记录到达毫秒。
 * 输出参数: 无；更新指定通道的录制字段、原生计数及公开状态。
 * 返回值: 0成功，-1参数/回波数量/状态范围错误，-2未初始化。
 * 其它说明: 四回波上限；宿主、车辆RTE与canonical坐标均为mm，直接复制，航向rad不缩放；
 *           宽度/置信度/上升沿缺失在报告标明；到达时间不是实测发波时间。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 * 2026-10-12 10:24:21     V0.3         阙华庭       车辆ODO及RawSns统一毫米，取消缩放
 ****************************************************************************/
/* 宿主专用：仅接收已录且有效的阈值模式0..3；调用正式RTE并读回核验。
 * 输入mode为阈值枚举而非工作模式枚举，time_ms为当前回灌毫秒。
 * 返回0成功，-1非法，-2未初始化，-3时间倒退，-5正式写入未接受。
 * 不推断缺失输入，不进入MCU构建，不修改阈值标定策略。 */
EXPORT int HostV2_SetWaveMode(int mode,uint32_t time_ms)
{
 SensorWaveMode_enum_t observed;
 if(!s_initialized)return -2;
 if(mode<0||mode>3)return -1;
 if(time_ms<s_time_ms)return -3;
 Rte_Write_ppSR_APP_WaveMode((SensorWaveMode_enum_t)mode);
 Rte_Read_rpSR_APP_WaveMode(&observed);
 return (int)observed==mode?0:-5;
}
/* 宿主只读：输出RTE与PDC当帧输入，count=2；失败不填写伪造值。 */
EXPORT int HostV2_ReadWaveMode(int *out,int count)
{
 SensorWaveMode_enum_t mode;
 if(!s_initialized)return -2;
 if(!out||count!=2)return -1;
 Rte_Read_rpSR_APP_WaveMode(&mode);
 out[0]=(int)mode;out[1]=(int)GsPDC_CAN_Infor.enuWaveMode;return 0;
}

EXPORT int HostV2_SetRaw(int group,int channel,const uint32_t *v,int count,uint32_t time_ms)
{
 int k;RawSnsRawDataType *r;RadarSta_enum_t status;
 void(*writes[12])(RadarSta_enum_t*)={WriteCAN_AppSignal_Fls_Sta,WriteCAN_AppSignal_Fl_Sta,WriteCAN_AppSignal_Fml_Sta,WriteCAN_AppSignal_Fmr_Sta,WriteCAN_AppSignal_Fr_Sta,WriteCAN_AppSignal_Frs_Sta,WriteCAN_AppSignal_Rls_Sta,WriteCAN_AppSignal_Rl_Sta,WriteCAN_AppSignal_Rml_Sta,WriteCAN_AppSignal_Rmr_Sta,WriteCAN_AppSignal_Rr_Sta,WriteCAN_AppSignal_Rrs_Sta};
 if(!s_initialized)return -2;if(!v||count!=42||group<0||group>=2||channel<0||channel>=6)return -1;
 if(v[4]>4||v[5]>4||v[6]>4||v[41]>2)return -1;
 r=RawSnsReadSnsRawdata((RawSnsGroupType)group,(RawSnsChannelType)channel);if(!r)return -1;
 r->enuPDCSnsMeasType=(RawSnsMeasTypeType)v[0];r->enuPDCSnsWorkSts=(RawSnsWorkStsType)v[1];r->u8UpdateFlg=(uint8)v[2];r->u16RingTime=(uint16)v[3];
 r->u8MasterEchoCnt=(uint8)v[4];r->u8LeftListenEchoCnt=(uint8)v[5];r->u8RightListenEchoCnt=(uint8)v[6];r->u8Update_Cnt=(uint8)v[7];
 for(k=0;k<4;k++){r->MasterData.u16Dis[k]=(uint16)v[8+k];r->MasterData.u16Height[k]=(uint16)v[12+k];r->LeftData.u16Dis[k]=(uint16)v[16+k];r->LeftData.u16Height[k]=(uint16)v[20+k];r->RightData.u16Dis[k]=(uint16)v[24+k];r->RightData.u16Height[k]=(uint16)v[28+k];}
 r->u16NfdThlStart=(uint16)v[32];r->u16NFD1_Delta_Echo2=(uint16)v[33];r->u16NFD1_Delta_Echo3=(uint16)v[34];r->u16NFD2_Result=(uint16)v[35];r->u32NoiseSum=v[36];r->RFreq=(uint16)v[37];r->u8errtype=(SnsFaultType_e)v[38];r->u8NFD_Flag=(uint8)v[39];r->u16NFD_Dis=(uint16)v[40];
 r->u64DataSynTime=time_ms;r->u64DataUpdateTime=time_ms;r->odo_x=s_odo.fX;r->odo_y=s_odo.fY;r->odo_angle=s_odo.fAngle;
 status=(RadarSta_enum_t)v[41];writes[group*6+channel](&status);return 0;
}

/****************************************************************************
 * 函数名称: HostV2_SetVehicleSnapshot
 * 功能描述: 保存6F3已录公共车身字段，受控回灌时通过公开CAN信号接口注入，
 *           不合成301报文，不改写算法私有状态。真实301始终优先。
 * 输入参数: data--11列：公共挡位(-1/0P/1R/2N/3D)、车速0.1km/h、转角deg、
 *           横摆deg/s、RL/RR轮向(0停/1前/2后/3无效)、RL/RR脉冲、
 *           RL/RR轮速0.01km/h、温度degC；time_ms--录制到达毫秒。
 * 输出参数: 无；校验失败不覆盖上一份快照。
 * 返回值: 0成功，-1空/长度/非有限/范围非法，-2未初始化。
 * 其它说明: 缺失CAN有效位仅controlled模式假设；快照200ms超时不再使用。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-12 16:00:00     V2.3.3       阙华庭（Ethan Quay） 增加公开快照回灌
 ****************************************************************************/
EXPORT int HostV2_SetVehicleSnapshot(const double *data,int count,uint32_t time_ms)
{
 int i;
 static const double lower[11]={-1,0,-32768,-300,0,0,0,0,0,0,-128};
 static const double upper[11]={3,65535,32767,300,3,3,65535,65535,65535,65535,127};
 if(!s_initialized)return -2;
 if(!data||count!=11)return -1;
 for(i=0;i<11;i++){
  if(!isfinite(data[i])||data[i]<lower[i]||data[i]>upper[i])return -1;
  if(i!=3&&data[i]!=floor(data[i]))return -1;
 }
 memcpy(s_vehicle_snapshot,data,sizeof(s_vehicle_snapshot));
 s_snapshot_time_ms=time_ms;s_snapshot_seen=1;return 0;
}

/****************************************************************************
 * 函数名称: HostV2_ApplyVehicleSnapshot
 * 功能描述: 将已校验6F3快照映射到正式公共输入接口，恢复运动方向和速度；
 *           strict、真实301存在或快照过期时不使用受控有效性假设。
 * 输入参数: 无；数据来自HostV2_SetVehicleSnapshot，单位同其接口契约。
 * 输出参数: 无；更新公开CAN应用信号及来源状态。
 * 返回值: 无。
 * 其它说明: 每20ms在车身接口更新之后、DECE/PDC之前调用；不写301池。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-12 16:00:00     V2.3.3       阙华庭（Ethan Quay） 恢复快照输入
 ****************************************************************************/
static void HostV2_ApplyVehicleSnapshot(void)
{
 Car_GearType gear;Car_SpeedType speed,pdc;Car_SpeedType_Phy physical;
 Car_StrAngleType steer;Car_Yaw_RateType yaw;uint64 stamp;uint8 qf,lost;
 Car_WheelPulseType wheel;Wheel_SpeedType wheel_speed;Car_AmbientTempType temperature;
 s_snapshot_active=s_controlled&&!s_can_seen&&s_snapshot_seen&&
   s_time_ms>=s_snapshot_time_ms&&(s_time_ms-s_snapshot_time_ms)<=200U;
 if(!s_snapshot_active)return;
 gear=(Car_GearType)s_vehicle_snapshot[0];
 speed=s_vehicle_snapshot[1]<=6553?(Car_SpeedType)s_vehicle_snapshot[1]:0;
 pdc=(Car_SpeedType)(speed*10U);physical=(float)speed/10.0f;
 qf=(uint8)(s_vehicle_snapshot[1]<=6553);lost=(uint8)!qf;
 WriteCAN_AppSignal_Car_Gear(&gear);WriteCAN_AppSignal_Car_Speed(&speed);
 WriteCAN_AppSignal_Car_PDC_Speed(&pdc);WriteSysSignal_Car_Speed_phy(&physical);
 WriteCAN_AppSignal_Car_Veh_Speed_QF(&qf);WriteCAN_AppSignal_Car_Veh_Speed_Lost(&lost);
 lost=(uint8)(gear==CAN_CAR_GEAR_NONE);WriteCAN_AppSignal_Car_Gear_Lost(&lost);
 steer=(Car_StrAngleType)s_vehicle_snapshot[2];WriteCAN_AppSignal_Car_StrAngle(&steer);
 yaw=(Car_Yaw_RateType)s_vehicle_snapshot[3];stamp=(uint64)s_snapshot_time_ms;
 WriteCAN_AppSignal_Car_Yaw_Rate(&yaw,&stamp);
 wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)s_vehicle_snapshot[4];
 wheel.u16Car_WheelPulseCnt=(uint16)s_vehicle_snapshot[6];
 WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RL_WHEEL);
 wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)s_vehicle_snapshot[5];
 wheel.u16Car_WheelPulseCnt=(uint16)s_vehicle_snapshot[7];
 WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RR_WHEEL);
 wheel_speed=(Wheel_SpeedType)s_vehicle_snapshot[8];WriteCAN_AppSignal_Wheel_Speed(&wheel_speed,CAR_RL_WHEEL);
 wheel_speed=(Wheel_SpeedType)s_vehicle_snapshot[9];WriteCAN_AppSignal_Wheel_Speed(&wheel_speed,CAR_RR_WHEEL);
 temperature=(Car_AmbientTempType)s_vehicle_snapshot[10];WriteCAN_AppSignal_Car_AmbientTempType(&temperature);
}

/****************************************************************************
 * 函数名称: HostV2_Tick
 * 功能描述: 按当前entry.c顺序调用车身、DECE、PDC，之后一次性清生产更新标志。
 * 输入参数: time_ms--uint32单调毫秒；pools--非NULL可写201字节；length必须201。
 * 输出参数: pools--依次0x300/0x200/0x201，每池头3+Payload64。
 * 返回值: 0成功，-1缓冲区参数错误，-2未初始化，-3时间倒退。
 * 其它说明: 20ms单线程确定性调度；缺失VMM/PAS按profile写明；不是AUTOSAR多核/硬件性能验收。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
EXPORT int HostV2_Tick(uint32_t time_ms,uint8_t *pools,int length)
{
 int g,c;PAS_WorkSta_enum_t pas;VmmCarModeSts_enum_t car;VmmUsgModeSts_enum_t usage;uint8 qf,lost;
 if(!s_initialized)return -2;if(!pools||length!=201)return -1;if(time_ms<s_time_ms)return -3;s_time_ms=time_ms;
 USS_Interface_Vehicle_Update();
 HostV2_ApplyVehicleSnapshot();
 if(s_odo_seen)Rte_Write_ODO_CarCurPionData(&s_odo);
 car=(VmmCarModeSts_enum_t)(s_controlled?0:6);usage=(VmmUsgModeSts_enum_t)(s_controlled?13:14);pas=(PAS_WorkSta_enum_t)(s_controlled?0:2);
 WriteCAN_AppSignal_VMM_Car_Mod_Sig(&car);WriteCAN_AppSignal_VMM_Usg_Mod_Sig(&usage);WriteCAN_AppSignal_PAS_Work_Stas(&pas);
 lost=(uint8)(s_controlled?0:1);WriteCAN_AppSignal_Car_VMM_Lost_Sig(&lost);WriteCAN_AppSignal_Car_VMM_Usg_Lost_Sig(&lost);
 if(!s_can_seen&&!s_snapshot_active){qf=0;lost=1;WriteCAN_AppSignal_Car_Veh_Speed_QF(&qf);WriteCAN_AppSignal_Car_Gear_Lost(&lost);WriteCAN_AppSignal_Car_Veh_Speed_Lost(&lost);}
 DE_CE_10ms_Task();PDC_20ms_Task();
 memcpy(pools,&PDC_App_Sig_300_ecu0_0_pool,67);memcpy(pools+67,&DC_CE_Front_200_ecu0_0_pool,67);memcpy(pools+134,&DC_CE_Rear_201_ecu0_0_pool,67);
 for(g=0;g<2;g++)for(c=0;c<6;c++)GstrSnsRawData[g][c].u8UpdateFlg=0;return 0;
}
/****************************************************************************
 * 函数名称: HostV2_ReadVehicle
 * 功能描述: 只读当前真实301接口转换结果与PDC状态，供Excel逐字段核对。
 * 输入参数: out--非NULL可写14个double；count必须14。
 * 输出参数: out--14项顺序见VEHICLE_HEADERS，单位逐项注明；无301时年龄-1。
 * 返回值: 0成功，-1参数错误，-2未初始化。
 * 其它说明: 读取不改状态；不把无效平台值0当正常，QF/模式与数值一起输出。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
EXPORT int HostV2_ReadVehicle(double *out,int count)
{
 Car_GearType gear;Car_SpeedType speed,pdc;Car_StrAngleType steer;Car_Yaw_RateType yaw;uint64 stamp;uint8 qf;
 if(!s_initialized)return -2;if(!out||count!=14)return -1;
 ReadCAN_AppSignal_Car_Gear(&gear);ReadCAN_AppSignal_Car_Speed(&speed);ReadCAN_AppSignal_Car_PDC_Speed(&pdc);ReadCAN_AppSignal_Car_StrAngle(&steer);ReadCAN_AppSignal_Car_Yaw_Rate(&yaw,&stamp);ReadCAN_AppSignal_Car_Veh_Speed_QF(&qf);
 out[0]=s_time_ms;out[1]=interface_CanGear_ui8;out[2]=gear;out[3]=interface_SPEED;out[4]=speed;out[5]=pdc;out[6]=interface_SWA;out[7]=steer;out[8]=interface_YawRate;out[9]=yaw;out[10]=qf;out[11]=s_can_seen?(double)(s_time_ms-s_can_time_ms):-1.0;out[12]=GsPDC_OutPutSig.PrkgDstCtrlSts;out[13]=s_controlled;
 if(s_snapshot_active){out[1]=s_vehicle_snapshot[0];out[3]=s_vehicle_snapshot[1]/10.0;out[6]=s_vehicle_snapshot[2];out[8]=s_vehicle_snapshot[3];}
 return 0;
}
/****************************************************************************
 * 函数名称: HostV2_ReadSchema
 * 功能描述: 只读当前已声明结构，旧字段无等价来源时返回NaN，不填造正常值。
 * 输入参数: category/count--1/24信号组、2/48跟踪、3/11SDW、4/17旧坐标、5/18旧DECE组合、6/8当前最近点；group/channel为0~1/0~5；out非NULL。
 * 输出参数: out--double原生标量；缺失NaN由Python转空并记录原因，单位未确认不得当物理值。
 * 返回值: 0成功，-1参数错误，-2未初始化，-5缓存索引非法，-8类别未覆盖；失败不写缓冲区。
 * 其它说明: 原DECE18表混合旧独立DE/CE距离与PDC缓存；当前DECE200/201另行导出，不能混作等价字段。
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-08 14:30:00     V0.2         阙华庭       核对输入/返回/缺失与来源边界
 ****************************************************************************/
EXPORT int HostV2_ReadSchema(int category,int group,int channel,double *out,int count)
{
 int i,ix;PDC_SnsSigGroupDataCacheType *cache;PDC_SnsSigGroupDisFollowType *follow;PDC_SysDisInfoType *sys;
 if(!s_initialized)return -2;if(!out||group<0||group>=2||channel<0||channel>=6||count<1)return -1;
 if((category==1&&count!=24)||(category==2&&count!=48)||(category==3&&count!=11)||(category==4&&count!=17)||(category==5&&count!=18)||(category==6&&count!=8))return -1; if(category<1||category>6)return -8; for(i=0;i<count;i++)out[i]=NAN;
 cache=&GsaPDC_SnsSigGroupDataCache[group][channel];follow=&GsaPDC_SnsSigGroupDisFollow[group][channel];sys=&GsaPDC_SysDisInfo[group][channel];ix=cache->u8CurIndex;
 if(ix>=PDC_SNS_CYCLE_NUM)return -5;
 if(category==1){
  if(count!=24)return -1;out[0]=s_time_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;out[3]=cache->SysDataBuf[ix].f32Car_X_Coor;out[4]=cache->SysDataBuf[ix].f32Car_Y_Coor;
  out[5]=cache->MasterBuf[ix].u16ActualDis[0];out[14]=cache->LeftBuf[ix].u16ActualDis[0];out[19]=cache->RightBuf[ix].u16ActualDis[0];
  for(i=0;i<2;i++){out[6+i*4]=cache->MasterBuf[ix].u16FirstEchoDis[i];out[7+i*4]=cache->MasterBuf[ix].u16FirstEchoHeight[i];out[8+i*4]=cache->MasterBuf[ix].u16SecondEchoDis[i];out[9+i*4]=cache->MasterBuf[ix].u16SecondEchoHeight[i];}
  out[15]=cache->LeftBuf[ix].u16FirstEchoDis[0];out[16]=cache->LeftBuf[ix].u16FirstEchoHeight[0];out[17]=cache->LeftBuf[ix].u16SecondEchoDis[0];out[18]=cache->LeftBuf[ix].u16SecondEchoHeight[0];out[20]=cache->RightBuf[ix].u16FirstEchoDis[0];out[21]=cache->RightBuf[ix].u16FirstEchoHeight[0];out[22]=cache->RightBuf[ix].u16SecondEchoDis[0];out[23]=cache->RightBuf[ix].u16SecondEchoHeight[0];return 0;
 }
 if(category==2){
  if(count!=48)return -1;out[0]=s_time_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;
  /* 原SysDistance0/1、StableDis及High_Valid无等价当前字段，保留NaN，不冒充完整映射。 */
  for(i=0;i<2;i++){
   out[7+i*8]=follow->MasDisData.u16aFollowDis[i];out[9+i*8]=follow->MasDisData.u16aEchoHeight[i];out[10+i*8]=follow->MasDisData.u16aObj_Height[i];out[11+i*8]=follow->MasDisData.enuaObjShapeType[i];out[12+i*8]=follow->MasDisData.enuaFollowType[i];out[13+i*8]=follow->MasDisData.enuaFollowObjType[i];
   out[24+i*2]=cache->MasterBuf[ix].u16ActualDis[i];out[25+i*2]=cache->MasterBuf[ix].u16MaxHeight[i];
   out[28+i*3]=follow->LeftLisDisData.u16aFollowDis[i];out[29+i*3]=follow->LeftLisDisData.u16aEchoHeight[i];out[30+i*3]=follow->LeftLisDisData.u16aObj_Height[i];out[34+i*2]=cache->LeftBuf[ix].u16ActualDis[i];out[35+i*2]=cache->LeftBuf[ix].u16MaxHeight[i];
   out[38+i*3]=follow->RightLisDisData.u16aFollowDis[i];out[39+i*3]=follow->RightLisDisData.u16aEchoHeight[i];out[40+i*3]=follow->RightLisDisData.u16aObj_Height[i];out[44+i*2]=cache->RightBuf[ix].u16ActualDis[i];out[45+i*2]=cache->RightBuf[ix].u16MaxHeight[i];
  }
  out[22]=follow->MasDisData.u8ParallelWallFlag;out[23]=follow->MasDisData.u8ParallelWallCnt;return 0;
 }
 if(category==3){if(count!=11)return -1;out[0]=s_time_ms/1000.0;for(i=0;i<8;i++)out[i+3]=Gu16SDW_VirtualDis[group][i];return 0;}
 if(category==4){out[0]=s_time_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;/* 当前最近点不等于旧信号组定位对象，独立category6导出。 */return 0;}
 if(category==5){
  out[0]=s_time_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;
  for(i=0;i<2;i++){
   out[4+i*2]=cache->MasterBuf[ix].u16ActualDis[i];out[5+i*2]=cache->MasterBuf[ix].u16MaxHeight[i];
   out[9+i*2]=cache->LeftBuf[ix].u16ActualDis[i];out[10+i*2]=cache->LeftBuf[ix].u16MaxHeight[i];
   out[14+i*2]=cache->RightBuf[ix].u16ActualDis[i];out[15+i*2]=cache->RightBuf[ix].u16MaxHeight[i];
  }
  /* 原独立u16DE_Dis/u16Left_CE_Dis/u16Right_CE_Dis无已确认等价接口，保留NaN。 */
  return 0;
 }
 if(category==6){
  out[0]=s_time_ms/1000.0;out[1]=group;out[2]=channel;out[3]=sys->u16SysDistance;out[4]=sys->sObjCarCoord.f32ObjX;out[5]=sys->sObjCarCoord.f32ObjY;out[6]=sys->sObjODO_Coord.f32ObjX;out[7]=sys->sObjODO_Coord.f32ObjY;return 0;
 }
 return -8;
}

/* UCL无输入边界唯一实现在compat/rawsns_ucl_unavailable.c，正式UCL生产者未模拟。 */

/****************************************************************************
 * 函数名称: HostV2_ReadTracking
 * 功能描述: 使用PDC公开只读接口导出实际运动量、盲区/Follow/强跟踪布尔与计数。
 * 输入参数: group/channel--0~1/0~5；out--非NULL可写22个double；count=22。
 * 输出参数: out--时间秒、方向、移动mm、目标数、系统距离/计数、盲区/失效计数、
 *           两槽位的有效/有效计数/无效计数/强跟踪/强计数/距离mm，最后X/Y毫米。
 * 返回值: 0成功，-1参数无效，-2未初始化，-3公开诊断读取失败。
 * 其它说明: 在同线程20ms任务结束后调用，无私有状态写入、不用于实时跨核一致性验收。
 * 修改日期                版本号       修改人                  修改内容
 * 2026-10-09 10:24:33     V0.1         阙华庭（Ethan Quay）    真实跟踪只读诊断
 ****************************************************************************/
EXPORT int HostV2_ReadTracking(int group,int channel,double *out,int count)
{
 PDC_TrackingDiagType data;int i;
 if(!s_initialized)return -2;
 if(!out||count!=22||group<0||group>=2||channel<0||channel>=6)return -1;
 if(!PDC_ReadTrackingDiag((PDC_SnsGroup_enum_t)group,(PDC_SnsCh_enum_t)channel,&data))return -3;
 out[0]=s_time_ms/1000.0;out[1]=data.enuCarDirection;out[2]=data.f32SignedCarMoveMm;
 out[3]=data.u8FollowCount;out[4]=data.u16SystemDistanceMm;out[5]=data.u8SystemDistanceValidCount;
 out[6]=data.u8BlindFollowFlag;out[7]=data.u8BlindFollowInvalidCount;
 for(i=0;i<2;i++){
  out[8+i*6]=data.u8FollowValid[i];out[9+i*6]=data.u8FollowValidCount[i];
  out[10+i*6]=data.u8FollowInvalidCount[i];out[11+i*6]=data.u8ForceFollow[i];
  out[12+i*6]=data.u8ForceFollowCount[i];out[13+i*6]=data.u16FollowDistanceMm[i];
 }
 out[20]=data.f32MeasurementOdoXmm;out[21]=data.f32MeasurementOdoYmm;return 0;
}
