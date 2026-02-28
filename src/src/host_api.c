/* Public source maintenance note. */
/*******************************************************************************
 * @file               host_api.c
 * @brief              当前PDC/SDW公开输入边界的离线ASC测试夹具与DLL接口
 * @author             阙华庭（Ethan Quay）
 * @Version            V0.2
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
#include "DE_CE_Manage.h"
#define EXPORT __declspec(dllexport)
_Static_assert(sizeof(uint32)==4, "MCU uint32 contract");
_Static_assert(sizeof(PDC_App_Sig_300_ecu0_0_pool)==67, "0x300 pool contract");
/* 仅占位满足完整CAN_IL目标文件的非PDC引用，绝不调度或导出DECE功能。 */
UssWaveInfo GstrUssUssWaveInfo;
uint8 Gu8PC_NoDisplayFlag[2][6];
Zerk_SnsDetMode_enum_t GenuSnsDetMode[2][6];
static RawSnsRawDataType s_host_raw[2][6];
static ODO_OutputDataType s_host_odo;
static uint32 s_host_time_ms;
static int s_initialized;
static const void* s_compiler_contract = &PDC_App_Sig_300_ecu0_0_pool;
/****************************************************************************
 * 函数名称: RawSnsReadSnsRawdata
 * 功能描述: 提供ASC测试夹具的RawSns快照；不是NSUC/PVDF生产链，算法不修改。
 * 输入参数: group--前0后1；channel--左到右0~5，非本范围无效
 * 输出参数: 无
 * 返回值: 夹具快照指针，越界返回NULL
 * 其它说明: 单线程；数据、更新计数和状态由ASC明示注入，未输入通道保持故障/无效距离
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增宿主测试夹具
 ****************************************************************************/
RawSnsRawDataType* RawSnsReadSnsRawdata(RawSnsGroupType group,RawSnsChannelType channel)
{ if(group<0 || group>=2 || channel<0 || channel>=6)return NULL; return &s_host_raw[group][channel]; }
/****************************************************************************
 * 函数名称: Rte_Read_ODO_CarCurPionData
 * 功能描述: 读取实车ASC已记录的ODO快照，不运行或替代工程人员ODO算法。
 * 输入参数: out--非空输出缓冲区，空指针不操作
 * 输出参数: out--X/Y单位mm、航向rad，来源0x6F3，正余弦按该航向计算
 * 返回值: 无
 * 其它说明: 仅本DLL宿主边界；不证明ODO算法或0x301解析正确
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增录制ODO输入
 * 2026-10-12 10:24:21     V0.2         阙华庭       宿主ODO输入与正式RTE统一mm
 ****************************************************************************/
void Rte_Read_ODO_CarCurPionData(ODO_OutputDataType *out)
{ if(out) *out=s_host_odo; }
/****************************************************************************
 * 函数名称: Uss_GetMsTimer
 * 功能描述: 用回灌20ms虚拟时钟满足当前PDC报警状态机时间接口。
 * 输入参数: 无
 * 输出参数: 无
 * 返回值: 当前虚拟毫秒数，uint32环绕
 * 其它说明: 不使用PC墙上时钟；由Host_Tick明确推进，单线程
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增虚拟时钟
 ****************************************************************************/
uint32 Uss_GetMsTimer(void) { return s_host_time_ms; }
/****************************************************************************
 * 函数名称: Host_Init
 * 功能描述: 初始化当前PDC/SDW任务及无输入夹具，拒绝同一DLL实例二次初始化。
 * 输入参数: 无
 * 输出参数: 无
 * 返回值: 0成功；-1已初始化（重跑必须新建进程，避免算法静态历史残留）
 * 其它说明: 原始通道起始无更新、故障、距离0xFFFF；所有雷达状态未知按故障处理
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增冷启动接口
 ****************************************************************************/
EXPORT int Host_Init(void)
{
 int g,c,k;RadarSta_enum_t fault=RADAR_INFO_FAULT;
 if(s_initialized)return -1;
 memset(s_host_raw,0,sizeof(s_host_raw));
 for(g=0;g<2;g++)for(c=0;c<6;c++){
   RawSnsRawDataType *r=&s_host_raw[g][c];r->enuPDCSnsWorkSts=RAW_SNS_STS_FAILED;r->u16NFD_Dis=0xFFFF;
   for(k=0;k<4;k++){r->MasterData.u16Dis[k]=0xFFFF;r->LeftData.u16Dis[k]=0xFFFF;r->RightData.u16Dis[k]=0xFFFF;}
 }
 WriteCAN_AppSignal_Fls_Sta(&fault);WriteCAN_AppSignal_Fl_Sta(&fault);WriteCAN_AppSignal_Fml_Sta(&fault);WriteCAN_AppSignal_Fmr_Sta(&fault);WriteCAN_AppSignal_Fr_Sta(&fault);WriteCAN_AppSignal_Frs_Sta(&fault);
 WriteCAN_AppSignal_Rls_Sta(&fault);WriteCAN_AppSignal_Rl_Sta(&fault);WriteCAN_AppSignal_Rml_Sta(&fault);WriteCAN_AppSignal_Rmr_Sta(&fault);WriteCAN_AppSignal_Rr_Sta(&fault);WriteCAN_AppSignal_Rrs_Sta(&fault);
 s_host_time_ms=0; PDC_PowerOn_Init();s_initialized=1;return 0;
}
/****************************************************************************
 * 函数名称: Host_SetVehicle
 * 功能描述: 在公开CAN缓存写接口注入回灌车身输入，保持档位公共缓存真实值。
 * 输入参数: v--22个int32标量，契约详见README；odo--X/Y(mm)/航向(rad)，空指针非法
 * 输出参数: 无
 * 返回值: 0成功；-1指针或长度错误；-2未初始化
 * 其它说明: 公共车速0.1km/h、PDC车速0.01km/h分别传入；缺失主域信号是显式测试假设
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增公开CAN输入夹具
 * 2026-10-12 10:24:21     V0.2         阙华庭       宿主ODO输入与正式RTE统一mm
 ****************************************************************************/
EXPORT int Host_SetVehicle(const int32_t *v,int n,const float *odo)
{
 Car_GearType gear;Car_SpeedType speed;Car_StrAngleType steer;Car_WheelPulseType wheel;
 PAS_WorkSta_enum_t pas;VmmCarModeSts_enum_t car;VmmUsgModeSts_enum_t usage;AVM_WorkSta_enum_t avm;SceneModSeld_enum_t scene;PDC_MuteBtnReq_enum_t mute;TankTurnModSts_enum_t tank;
 uint8 qf,lost,apa;uint16 pdc_speed,delay;
 if(!v||!odo||n!=22)return -1;if(!s_initialized)return -2;
 gear=(Car_GearType)v[0];speed=(Car_SpeedType)v[1];pdc_speed=(uint16)v[2];steer=(Car_StrAngleType)v[3];
 WriteCAN_AppSignal_Car_Gear(&gear);WriteCAN_AppSignal_Car_Speed(&speed);WriteCAN_AppSignal_Car_PDC_Speed(&pdc_speed);WriteCAN_AppSignal_Car_StrAngle(&steer);
 wheel.u16Car_WheelPulseCnt=(uint16)v[20];wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)v[4];WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RL_WHEEL);
 wheel.u16Car_WheelPulseCnt=(uint16)v[21];wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)v[5];WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RR_WHEEL);
 wheel.u16Car_WheelPulseCnt=0;wheel.enuCar_WheelPulseDir=CAR_WHEEL_DIR_INVALID;WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_FL_WHEEL);WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_FR_WHEEL);
 pas=(PAS_WorkSta_enum_t)v[6];WriteCAN_AppSignal_PAS_Work_Stas(&pas);apa=(uint8)v[7];WriteCAN_AppSignal_APA_Work_Stas(&apa);
 qf=(uint8)v[8];WriteCAN_AppSignal_Car_Veh_Speed_QF(&qf);lost=(uint8)v[9];WriteCAN_AppSignal_Car_Gear_Lost(&lost);lost=(uint8)v[10];WriteCAN_AppSignal_Car_Veh_Speed_Lost(&lost);
 car=(VmmCarModeSts_enum_t)v[11];usage=(VmmUsgModeSts_enum_t)v[12];WriteCAN_AppSignal_VMM_Car_Mod_Sig(&car);WriteCAN_AppSignal_VMM_Usg_Mod_Sig(&usage);
 avm=(AVM_WorkSta_enum_t)v[13];scene=(SceneModSeld_enum_t)v[14];mute=(PDC_MuteBtnReq_enum_t)v[15];tank=(TankTurnModSts_enum_t)v[16];
 WriteCAN_AppSignal_AVM_Work_Stas(&avm);WriteCAN_AppSignal_Car_Scene_Mod_Seld(&scene);WriteCAN_AppSignal_PDC_Mute_Btn_Req(&mute);WriteCAN_AppSignal_Tank_Turn_Mod_Sts(&tank);
 lost=(uint8)v[17];WriteCAN_AppSignal_Car_VMM_Lost_Sig(&lost);lost=(uint8)v[18];WriteCAN_AppSignal_Car_VMM_Usg_Lost_Sig(&lost);delay=(uint16)v[19];WriteCAN_AppSignal_Car_VMM_Delay_Sig(&delay);
 s_host_odo.fX=odo[0];s_host_odo.fY=odo[1];s_host_odo.fAngle=odo[2];s_host_odo.fSinAngle=sinf(odo[2]);s_host_odo.fCosAngle=cosf(odo[2]);return 0;
}
/****************************************************************************
 * 函数名称: Host_SetRaw
 * 功能描述: 把单个ASC探头帧解码后的RawSns字段注入宿主生产边界，不重写算法缓存。
 * 输入参数: group/channel--前后组0/1、左到右0~5；v--42个uint32，raw单位/无效值保持DBC；time_ms--帧毫秒
 * 输出参数: 无
 * 返回值: 0成功；-1参数错误；-2未初始化
 * 其它说明: 未录制宽度/置信度/上升时间保持0（不可重建）；来源与局限写入结果清单
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增原始回波夹具
 ****************************************************************************/
EXPORT int Host_SetRaw(int group,int channel,const uint32_t *v,int n,uint32_t time_ms)
{
 int k;RawSnsRawDataType *r;RadarSta_enum_t status;void(*writes[12])(RadarSta_enum_t*)={WriteCAN_AppSignal_Fls_Sta,WriteCAN_AppSignal_Fl_Sta,WriteCAN_AppSignal_Fml_Sta,WriteCAN_AppSignal_Fmr_Sta,WriteCAN_AppSignal_Fr_Sta,WriteCAN_AppSignal_Frs_Sta,WriteCAN_AppSignal_Rls_Sta,WriteCAN_AppSignal_Rl_Sta,WriteCAN_AppSignal_Rml_Sta,WriteCAN_AppSignal_Rmr_Sta,WriteCAN_AppSignal_Rr_Sta,WriteCAN_AppSignal_Rrs_Sta};
 if(!v||n!=42||group<0||group>1||channel<0||channel>5)return -1;if(!s_initialized)return -2;r=&s_host_raw[group][channel];
 r->enuPDCSnsMeasType=(RawSnsMeasTypeType)v[0];r->enuPDCSnsWorkSts=(RawSnsWorkStsType)v[1];r->u8UpdateFlg=(uint8)v[2];r->u16RingTime=(uint16)v[3];
 r->u8MasterEchoCnt=(uint8)v[4];r->u8LeftListenEchoCnt=(uint8)v[5];r->u8RightListenEchoCnt=(uint8)v[6];r->u8Update_Cnt=(uint8)v[7];
 for(k=0;k<4;k++){r->MasterData.u16Dis[k]=(uint16)v[8+k];r->MasterData.u16Height[k]=(uint16)v[12+k];r->LeftData.u16Dis[k]=(uint16)v[16+k];r->LeftData.u16Height[k]=(uint16)v[20+k];r->RightData.u16Dis[k]=(uint16)v[24+k];r->RightData.u16Height[k]=(uint16)v[28+k];}
 r->u16NfdThlStart=(uint16)v[32];r->u16NFD1_Delta_Echo2=(uint16)v[33];r->u16NFD1_Delta_Echo3=(uint16)v[34];r->u16NFD2_Result=(uint16)v[35];r->u32NoiseSum=(uint32)v[36];r->RFreq=(uint16)v[37];r->u8errtype=(SnsFaultType_e)v[38];r->u8NFD_Flag=(uint8)v[39];r->u16NFD_Dis=(uint16)v[40];
 r->u64DataSynTime=time_ms;r->u64DataUpdateTime=time_ms;r->odo_x=s_host_odo.fX;r->odo_y=s_host_odo.fY;r->odo_angle=s_host_odo.fAngle;
 status=(RadarSta_enum_t)v[41];writes[group*6+channel](&status);return 0;
}
/****************************************************************************
 * 函数名称: Host_Tick
 * 功能描述: 原样调用当前20ms任务并取得其真正生成的0x300发送池。
 * 输入参数: time_ms--毫秒单调时钟；pool--至少67字节；info--至少6个int32
 * 输出参数: pool--完整头3+Payload64；info--管理输入档位/公共档位/当前状态/前后最小距离/强制R配置
 * 返回值: 0成功；-1参数错误；-2未初始化；-3时间倒退
 * 其它说明: 单线程；调用链PDC_Detect→SDW→PDC_Manage→当前CAN_IL，禁止二次覆盖输出
 * 修改日期                版本号       修改人       修改内容
 * 2026-10-07 15:00:00     V0.1         阙华庭       新增确定性调度
 ****************************************************************************/
EXPORT int Host_Tick(uint32_t time_ms,uint8_t *pool,int n,int32_t *info,int ni)
{
 int g,c;Car_GearType gear;
 if(!pool||n!=67||!info||ni!=6)return -1;if(!s_initialized)return -2;if(time_ms<s_host_time_ms)return -3;
 s_host_time_ms=time_ms;PDC_20ms_Task();memcpy(pool,s_compiler_contract,67);
 ReadCAN_AppSignal_Car_Gear(&gear);info[0]=GsPDC_InfoFromCan.enuCarGear;info[1]=gear;info[2]=GsPDC_OutPutSig.PrkgDstCtrlSts;info[3]=GsPDC_OutPutSig.sFrntSys.MinDist;info[4]=GsPDC_OutPutSig.sReSys.MinDist;info[5]=PDC_DEMO_FORCE_R_GEAR_ENABLE;
 for(g=0;g<2;g++)for(c=0;c<6;c++)s_host_raw[g][c].u8UpdateFlg=0;return 0;
}
