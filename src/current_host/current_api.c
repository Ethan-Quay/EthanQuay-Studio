/* Public source maintenance note. */
/* 当前工程Studio公开输入/输出边界；只进入宿主构建。
 * 复用项目算法，录制快照经公开信号接口输入。AI协作草稿，责任工程师待确认。 */
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include "Pdc_Manage.h"
#include "PDC_Outsignal.h"
#include "PDC_InputData_Int.h"
#include "PDC_EchoFilterAndSigGroup_Int.h"
#include "PDC_DisFollow_Int.h"
#include "PDC_DisCaclulate_Type.h"
#include "DE_CE_Manage.h"
#include "DECE_EchoFilter.h"
#include "CAN_IL.h"
#include "SnsRawData_Int.h"
#include "PublicPara_Config.h"
#include "PDC_SnsCarParaCfg.h"
#include "RTE_PDC_Config.h"
#include "Project_CAN_SigManage.h"
#include "NoiseDet_Rte.h"
#include "NoiseDet_ProcessTypes.h"
#include "NFDDet_ProcessTypes.h"
#include "ODO_Rte.h"
#include "VehicleToUss.h"
#include "SDW_int.h"
#include "PointCloud_Manage.h"
#include "PSL_Manage.h"
#include "MapSnsCarParaCfg.h"
#include "PSL_SnsParaCfg.h"
#include "PSL_Rte_Config.h"
#include "../compat/host_printf.h"
#define EXPORT __declspec(dllexport)
_Static_assert(sizeof(uint32) == 4, "uint32 must remain 32bit");
UssDriverFlexOut_IDT tUssInfo_Out;
static UssWaveInfo captured_wave;
static UssPointInfo captured_point;
static IDT_RSPAPDCSignal captured_rspa;
static UssObjInfo_DDS captured_objects;
static UssParkingSlot captured_slots;
static uint8 ecu_error=1;
static uint8 recorded_sensor_error[12]={1,1,1,1,1,1,1,1,1,1,1,1};
static uint32 diag_ms;
static int have_diag;
static int initialized, started, profile, have_vehicle, have_state, reconfigured;
static uint32_t now_ms, vehicle_ms, state_ms, tick10_count, tick20_count;
static double vehicle_values[11];
static ODO_OutputDataType recorded_odo;
static VehicleTypeType initialized_vehicle;

/****************************************************************************
 * 函数名称: Uss_GetMsTimer
 * 功能描述: 算法读取宿主虚拟毫秒，暂停时不会随墙钟变化。
 * 输入参数: 无。
 * 输出参数: 无。
 * 返回值: 当前记录时间，单位ms。
 * 其它说明: 单线程读取，无硬件副作用。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
uint32 Uss_GetMsTimer(void) { return now_ms; }

/****************************************************************************
 * 函数名称: McuLog_Printf
 * 功能描述: 将当前算法日志保存到宿主日志接收器。
 * 输入参数: 日志级别/模块/位置及原始格式参数，单位不适用。
 * 输出参数: 原日志文本。
 * 返回值: 无。
 * 其它说明: 不操作车载网络，保留日志内容和虚拟时间索引。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
void McuLog_Printf(uint32 level,uint32 module,uint32 error,uint32 route,uint32 line,const char *file,const char *format,...) {
    va_list args; (void)level;(void)module;(void)error;(void)route;(void)line;(void)file;
    if (!format) return;
    va_start(args,format); HostSim_VFPrintf(stdout,format,args); va_end(args);
}

/****************************************************************************
 * 函数名称: Rte_Write_CtCdd_UssDriver_UssWaveInfo_Element
 * 功能描述: 保存算法实际发布的DECE波信息快照。
 * 输入参数: data为当前公开输出结构，非空。
 * 输出参数: 宿主拥有的captured_wave。
 * 返回值: 0成功，1空指针。
 * 其它说明: 只复制输出，不回灌参考结果。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType Rte_Write_CtCdd_UssDriver_UssWaveInfo_Element(const UssWaveInfo *data) {
    if (!data) return 1; captured_wave=*data; return 0;
}

/****************************************************************************
 * 函数名称: Rte_Write_CtCdd_UssDriver_UssPointInfo_Element
 * 功能描述: 保存算法实际发布的探头点和有效状态。
 * 输入参数: data为公开输出结构，非空。
 * 输出参数: 宿主拥有的captured_point。
 * 返回值: 0成功，1空指针。
 * 其它说明: 不修改算法私有缓存。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType Rte_Write_CtCdd_UssDriver_UssPointInfo_Element(const UssPointInfo *data) {
    if (!data) return 1; captured_point=*data; return 0;
}

/****************************************************************************
 * 函数名称: Rte_Write_CtCdd_UssDriver_RSPAPDCSignal_RSPAPDCSignal
 * 功能描述: 保存当前PDC实际发布结果。
 * 输入参数: data为公开RSPA输出，非空。
 * 输出参数: captured_rspa快照。
 * 返回值: 0成功，1空指针。
 * 其它说明: 单线程输出接收，不向车辆写入。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType Rte_Write_CtCdd_UssDriver_RSPAPDCSignal_RSPAPDCSignal(const IDT_RSPAPDCSignal *data) {
    if (!data) return 1; captured_rspa=*data; return 0;
}

/****************************************************************************
 * 函数名称: HostV2_Init
 * 功能描述: 冷启动输入边界，算法参数等首份实际车型到达后初始化。
 * 输入参数: controlled为0严格或1诊断策略，不产生默认有效输入。
 * 输出参数: 清空宿主输入、初始化公开RawSns，未知探头标为失败。
 * 返回值: 0成功，-1参数或重复初始化。
 * 其它说明: 每条日志独立进程，不在运行中重用算法静态历史。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_Init(int controlled) {
    int g,c;
    if (initialized || controlled<0 || controlled>1) return -1;
    RadarSta_enum_t fault=RADAR_INFO_FAULT;
    void(*writes[12])(RadarSta_enum_t*)={WriteCAN_AppSignal_Fls_Sta,WriteCAN_AppSignal_Fl_Sta,WriteCAN_AppSignal_Fml_Sta,WriteCAN_AppSignal_Fmr_Sta,WriteCAN_AppSignal_Fr_Sta,WriteCAN_AppSignal_Frs_Sta,WriteCAN_AppSignal_Rls_Sta,WriteCAN_AppSignal_Rl_Sta,WriteCAN_AppSignal_Rml_Sta,WriteCAN_AppSignal_Rmr_Sta,WriteCAN_AppSignal_Rr_Sta,WriteCAN_AppSignal_Rrs_Sta};
    profile=controlled; Ult_Device_PowerOn_Init();
    for(g=0;g<2;g++) for(c=0;c<6;c++) {
        RawSnsReadSnsRawdata((RawSnsGroupType)g,(RawSnsChannelType)c)->enuPDCSnsWorkSts=RAW_SNS_STS_FAILED;
        writes[g*6+c](&fault);
    }
    initialized=1; return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_Set401
 * 功能描述: 通过公开输入函数应用已录401控制、有效性和车型配置。
 * 输入参数: v为21项已解码整数，顺序见current_host.py；time_ms为接收毫秒。
 * 输出参数: 公开CAN应用信号，保留无效值及原始配置编码。
 * 返回值: 0成功，-1参数，-2未初始化，-3倒退。
 * 其它说明: 不使用401的旧算法输出探头状态代替原始探头故障输入。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_Set401(const uint32_t *v,int count,uint32_t time_ms) {
    VmmCarModeSts_enum_t car; VmmUsgModeSts_enum_t usage; uint8 value;
    PAS_WorkSta_enum_t pas; VehMtnSts_enum_t motion; AVM_WorkSta_enum_t avm;
    SceneModSeld_enum_t scene; TankTurnModSts_enum_t tank;
    Trailer_enum_t trailer; SuspFailrSta_enum_t susp; CanApaSta_enum_t apa;
    VehicleTypeType configured=VEHTYPE_EXAMPLE_MODEL_A;
    if(!initialized)return -2;
    if(!v||count!=21)return -1;
    if(time_ms<now_ms)return -3;
    car=(VmmCarModeSts_enum_t)v[0];usage=(VmmUsgModeSts_enum_t)v[1];
    WriteCAN_AppSignal_VMM_Car_Mod_Sig(&car);WriteCAN_AppSignal_VMM_Usg_Mod_Sig(&usage);
    value=(uint8)v[2];WriteCAN_AppSignal_Car_Veh_Speed_QF(&value);WriteSysSignal_Car_SpeedVild(&value);
    value=(uint8)v[3];WriteCAN_AppSignal_Car_Gear_E2e(&value);
    value=(uint8)v[4];WriteCAN_AppSignal_Car_Veh_Speed_E2e(&value);
    pas=(PAS_WorkSta_enum_t)v[5];WriteCAN_AppSignal_PAS_Work_Stas(&pas);
    motion=(VehMtnSts_enum_t)v[6];WriteCAN_AppSignal_VehMtnSt(&motion);
    avm=(AVM_WorkSta_enum_t)v[7];WriteCAN_AppSignal_AVM_Work_Stas(&avm);
    scene=(SceneModSeld_enum_t)v[8];WriteCAN_AppSignal_Car_Scene_Mod_Seld(&scene);
    tank=(TankTurnModSts_enum_t)v[9];WriteCAN_AppSignal_Tank_Turn_Mod_Sts(&tank);
    trailer=(Trailer_enum_t)v[10];WriteCAN_AppSignal_Trirp_Sig(&trailer);
    trailer=(Trailer_enum_t)v[11];WriteCAN_AppSignal_Trailer_Mode_Sig(&trailer);
    trailer=(Trailer_enum_t)v[12];WriteCAN_AppSignal_FullElecTwbrPosn(&trailer);
    value=(uint8)v[13];WriteCAN_AppSignal_VMM_EgyLevel(&value);
    value=(uint8)v[14];WriteCAN_AppSignal_VMM_PowerLevel(&value);
    susp=(SuspFailrSta_enum_t)v[15];WriteCAN_AppSignal_SuspFailr(&susp);
    WriteCAN_AppSignal_CarConfigValid((uint8)v[16]);WriteCAN_AppSignal_VEHRollVal((uint8)v[17]);
    WriteCAN_AppSignal_TryeRollVal((uint8)v[18]);
    apa=(CanApaSta_enum_t)v[19];WriteCAN_AppSignal_APA_Work_Stas(&apa);
    value=(uint8)v[20];WriteCAN_AppSignal_RPA_Work_Stas(&value);
    if(v[16]==1) {
        switch(v[17]) {
            case 0xFA:configured=VEHTYPE_EXAMPLE_MODEL_A;break;case 0xF9:configured=VEHTYPE_EXAMPLE_MODEL_B;break;
            case 0xFC:configured=VEHTYPE_EXAMPLE_MODEL_D;break;case 0x8B:configured=VEHTYPE_EXAMPLE_MODEL_E;break;
            case 0xB8:configured=VEHTYPE_EXAMPLE_MODEL_C;break;case 0xC9:configured=VEHTYPE_EXAMPLE_MODEL;break;
            default:configured=VEHTYPE_EXAMPLE_MODEL_A;break;
        }
    }
    WriteCAN_AppSignal_VEH_Type(configured);
    state_ms=time_ms;have_state=1;return 0;
}

/****************************************************************************
 * 函数名称: HostV2_SetVehicleSnapshot
 * 功能描述: 将6F3的11项车身快照映射到当前公开接口。
 * 输入参数: 11项顺序同snapshot_values，速度0.01km/h、轮速0.01km/h、角度deg。
 * 输出参数: 公开挡位、速度、轮脉冲方向、温度和横摆率。
 * 返回值: 0成功，负值参数/未初始化/倒退。
 * 其它说明: 速度有效位来自401，缺失时不自动补有效。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_SetVehicleSnapshot(const double *v,int count,uint32_t time_ms) {
    int i;Car_GearType gear;Car_SpeedType speed;uint16 pdc;float phy;
    Car_StrAngleType steer;Car_Yaw_RateType yaw;uint64 stamp=time_ms;
    Car_WheelPulseType wheel;Wheel_SpeedType ws;Car_AmbientTempType temp;
    if(!initialized)return -2;if(!v||count!=11)return -1;if(time_ms<now_ms)return -3;
    for(i=0;i<11;i++)if(!isfinite(v[i]))return -1;
    if(v[0]<-1||v[0]>3||v[1]<0||v[1]>65535)return -1;
    memcpy(vehicle_values,v,sizeof(vehicle_values));
    gear=(Car_GearType)v[0];speed=(Car_SpeedType)v[1];pdc=(uint16)speed;phy=(float)speed/100;
    WriteCAN_AppSignal_Car_Gear(&gear);WriteCAN_AppSignal_Car_Speed(&speed);
    WriteCAN_AppSignal_Car_PDC_Speed(&pdc);WriteSysSignal_Car_Speed_phy(&phy);
    steer=(Car_StrAngleType)v[2];WriteCAN_AppSignal_Car_StrAngle(&steer);
    yaw=(Car_Yaw_RateType)v[3];WriteCAN_AppSignal_Car_Yaw_Rate(&yaw,&stamp);
    wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)v[4];wheel.u16Car_WheelPulseCnt=(uint16)v[6];
    WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RL_WHEEL);
    wheel.enuCar_WheelPulseDir=(Car_WheelPulseDirType)v[5];wheel.u16Car_WheelPulseCnt=(uint16)v[7];
    WriteCAN_AppSignal_Car_WheelPulseAndDir(&wheel,CAR_RR_WHEEL);
    ws=(Wheel_SpeedType)v[8];WriteCAN_AppSignal_Wheel_Speed(&ws,CAR_RL_WHEEL);
    ws=(Wheel_SpeedType)v[9];WriteCAN_AppSignal_Wheel_Speed(&ws,CAR_RR_WHEEL);
    temp=(Car_AmbientTempType)v[10];WriteCAN_AppSignal_Car_AmbientTempType(&temp);
    vehicle_ms=time_ms;have_vehicle=1;return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_SetModes
 * 功能描述: 分别恢复已录的公共车型、四种模式和悬架等级。
 * 输入参数: 公共车型枚举、APP/BSW阈值、APP/驱动波形、车高枚举，无单位。
 * 输出参数: 当前公开车型/模式/车高RTE。
 * 返回值: 0成功，-1枚举越界，-2未初始化。
 * 其它说明: 四种模式可合法不同，不强制相等，不使用旧V1标记。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_SetModes(int vehicle,int app_thres,int bsw_thres,int app_wave,int drv_wave,int height) {
    Vehicle_SusHeiLvlType h=(Vehicle_SusHeiLvlType)height;
    if(!initialized)return -2;
    if(vehicle<0||vehicle>255||app_thres<0||app_thres>2||bsw_thres<0||bsw_thres>2||app_wave<0||app_wave>3||drv_wave<0||drv_wave>3||height<0||height>5)return -1;
    if(!have_state)return -6;
    { VehicleTypeType configured;ReadCAN_AppSignal_VEH_Type(&configured);
      if((int)configured!=vehicle)return -7; }

    Rte_Write_ppSR_APP_SnsThresMode((SnsThresMode_enum_t)app_thres);
    Rte_Write_ppSR_BSW_SnsThresMode((SnsThresMode_enum_t)bsw_thres);
    Rte_Write_ppSR_APP_WaveMode((SnsSendWaveMode_enum_t)app_wave);
    Rte_Write_ppSR_SnsSendWaveMode((SnsSendWaveMode_enum_t)drv_wave);
    WriteCAN_AppSignal_Vehicle_SusHeiLvl(&h);return 0;
}

/****************************************************************************
 * 函数名称: HostV2_SetOdo
 * 功能描述: 写入已录ODO公开快照，支持运动补偿观测。
 * 输入参数: X/Y毫米、航向弧度，必须3个有限数。
 * 输出参数: 当前公开ODO输入。
 * 返回值: 0成功，负值非法输入。
 * 其它说明: 不声称运行了底层ODO生产者。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_SetOdo(const float *v,int count) {
    if(!initialized)return -2;if(!v||count!=3||!isfinite(v[0])||!isfinite(v[1])||!isfinite(v[2]))return -1;
    recorded_odo.fX=v[0];recorded_odo.fY=v[1];recorded_odo.fAngle=v[2];
    recorded_odo.fCosAngle=cosf(v[2]);recorded_odo.fSinAngle=sinf(v[2]);
    Rte_Write_ODO_CarCurPionData(recorded_odo,0);return 0;
}

/****************************************************************************
 * 函数名称: HostV2_SetRaw
 * 功能描述: 注入已录RawSns快照到公开生产边界，保留真实计数及故障。
 * 输入参数: group/channel为0..1/0..5，42项记录字段，时间为到达ms。
 * 输出参数: 指定通道快照和公开探头状态。
 * 返回值: 0成功，负值表示参数、时序或初始化失败。
 * 其它说明: 未录宽度/置信度使用项目INVALID值；未录时戳不当作硬件同步。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_SetRaw(int g,int c,const uint32_t *v,int count,uint32_t time_ms) {
    int k;RawSnsRawDataType *r;RadarSta_enum_t status;
    void(*writes[12])(RadarSta_enum_t*)={WriteCAN_AppSignal_Fls_Sta,WriteCAN_AppSignal_Fl_Sta,WriteCAN_AppSignal_Fml_Sta,WriteCAN_AppSignal_Fmr_Sta,WriteCAN_AppSignal_Fr_Sta,WriteCAN_AppSignal_Frs_Sta,WriteCAN_AppSignal_Rls_Sta,WriteCAN_AppSignal_Rl_Sta,WriteCAN_AppSignal_Rml_Sta,WriteCAN_AppSignal_Rmr_Sta,WriteCAN_AppSignal_Rr_Sta,WriteCAN_AppSignal_Rrs_Sta};
    if(!initialized)return -2;if(!v||count!=42||g<0||g>1||c<0||c>5||v[4]>4||v[5]>4||v[6]>4||v[41]>2||v[1]>2||v[2]>1||(v[0]!=0&&v[0]!=1&&v[0]!=2&&v[0]!=5&&v[0]!=6))return -1;
    if(time_ms<now_ms)return -3;
    r=RawSnsReadSnsRawdata((RawSnsGroupType)g,(RawSnsChannelType)c);
    r->enuPDCSnsMeasType=(RawSnsMeasTypeType)v[0];r->enuPDCSnsWorkSts=(RawSnsWorkStsType)v[41];
    r->u8UpdateFlg=(uint8)v[2];r->u16RingTime=(uint16)v[3];r->u8MasterEchoCnt=(uint8)v[4];r->u8LeftListenEchoCnt=(uint8)v[5];r->u8RightListenEchoCnt=(uint8)v[6];r->u8Update_Cnt=(uint8)v[7];
    for(k=0;k<4;k++){
        r->MasterData.u16Dis[k]=(uint16)v[8+k];r->MasterData.u16Height[k]=(uint16)v[12+k];
        r->LeftData.u16Dis[k]=(uint16)v[16+k];r->LeftData.u16Height[k]=(uint16)v[20+k];
        r->RightData.u16Dis[k]=(uint16)v[24+k];r->RightData.u16Height[k]=(uint16)v[28+k];
        r->MasterData.u16Width[k]=SNS_INVALID_WIDTH;r->LeftData.u16Width[k]=SNS_INVALID_WIDTH;r->RightData.u16Width[k]=SNS_INVALID_WIDTH;
        r->MasterData.u8Confidence[k]=SNS_INVALID_CONFIDENCE;r->LeftData.u8Confidence[k]=SNS_INVALID_CONFIDENCE;r->RightData.u8Confidence[k]=SNS_INVALID_CONFIDENCE;
        r->MasterData.u16RisingedgetocrestTime[k]=SNS_INVALID_WIDTH;r->LeftData.u16RisingedgetocrestTime[k]=SNS_INVALID_WIDTH;r->RightData.u16RisingedgetocrestTime[k]=SNS_INVALID_WIDTH;
    }
    r->u16NfdThlStart=(uint16)v[32];r->u16NFD1_Delta_Echo2=65535;r->u16NFD1_Delta_Echo3=65535;
    r->u16NFD2_Result=(uint16)v[35];r->u32NoiseSum=v[36];r->RFreq=(uint16)v[37];
    r->u8errtype=(SnsFaultType_e)v[38];r->u8NFD_Flag=(uint8)v[39];r->u16NFD_Dis=v[40]==2047?65535:(uint16)v[40];
    r->u64DataSynTime=time_ms;r->odo_x=recorded_odo.fX;r->odo_y=recorded_odo.fY;r->odo_angle=recorded_odo.fAngle;
    status=(RadarSta_enum_t)v[41];writes[g*6+c](&status);return 0;
}

/****************************************************************************
 * 函数名称: HostV2_Tick
 * 功能描述: 每10ms执行当前DECE，每20ms执行当前PDC/SDW并接收真实输出。
 * 输入参数: 单调time_ms，pools可写201字节，length必须201。
 * 输出参数: 当前300/200/201三个真实算法输出池；输入未齐时返回未就绪。
 * 返回值: 0成功，-1参数，-2初始化，-3倒退，-6输入未齐/过期。
 * 其它说明: 使用已录诊断/模式和ODO边界，不运行硬件原始生产链；更新计数由各消费者自管。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_Tick(uint32_t time_ms,uint8_t *pools,int length) {
    VehicleTypeType vehicle;
    if(!initialized)return -2;if(!pools||length!=201)return -1;if(time_ms<now_ms)return -3;
    if(!have_vehicle||!have_state||time_ms<vehicle_ms||time_ms<state_ms||time_ms-vehicle_ms>200||time_ms-state_ms>200)return -6;
    now_ms=time_ms;ReadCAN_AppSignal_VEH_Type(&vehicle);
    if(!started){PublicPara_ConfigInit();DE_CE_PowerOn_Init();PDC_PowerOn_Init();PSL_PowerOn_Init();PointCloud_PowerOn_Init();initialized_vehicle=vehicle;started=1;}
    else if(!reconfigured&&vehicle!=initialized_vehicle){PublicPara_ConfigInit();DE_CE_EchoSnsThresConfigInit();PDC_ConfigPowerOnInit();MapConfigPowerOnInit();PSL_ConfigPowerOnInit();initialized_vehicle=vehicle;reconfigured=1;}
    Rte_Write_ODO_CarCurPionData(recorded_odo,0);
    DE_CE_10ms_Task();tick10_count++;
    if(time_ms%20==0){PDC_20ms_Task();PointCloud_20ms_Task();PSL_20ms_Task();tick20_count++;}
    memcpy(pools,&PDC_App_Sig_300_ecu0_0_pool,67);memcpy(pools+67,&DC_CE_Front_200_ecu0_0_pool,67);memcpy(pools+134,&DC_CE_Rear_201_ecu0_0_pool,67);
    return 0;
}

/****************************************************************************
 * 函数名称: HostV2_ReadVehicle
 * 功能描述: 导出14项公开车身及当前PDC诊断。
 * 输入参数: out为14个double，count必须14。
 * 输出参数: 与原Studio车身表契约一致的观测值。
 * 返回值: 0成功，负值表示参数或初始化失败。
 * 其它说明: 无录制输入时不伪造已运行状态。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_ReadVehicle(double *out,int count) {
    Car_GearType gear;Car_SpeedType speed;uint16 pdc;Car_StrAngleType steer;Car_Yaw_RateType yaw;uint64 stamp;uint8 qf;
    if(!initialized)return -2;if(!out||count!=14)return -1;
    ReadCAN_AppSignal_Car_Gear(&gear);ReadCAN_AppSignal_Car_Speed(&speed);ReadCAN_AppSignal_Car_PDC_Speed(&pdc);ReadCAN_AppSignal_Car_StrAngle(&steer);ReadCAN_AppSignal_Car_Yaw_Rate(&yaw,&stamp);ReadCAN_AppSignal_Car_Veh_Speed_QF(&qf);
    out[0]=now_ms;out[1]=vehicle_values[0];out[2]=gear;out[3]=vehicle_values[1]/100;out[4]=speed;out[5]=pdc;out[6]=vehicle_values[2];out[7]=steer;out[8]=vehicle_values[3];out[9]=yaw;out[10]=qf;out[11]=have_vehicle?(double)(now_ms-vehicle_ms):-1;out[12]=GsPDC_OutPutSig.PrkgDstCtrlSts;out[13]=profile;
    return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_ReadStatus
 * 功能描述: 返回运行车型、重配次数和实际10/20ms执行次数。
 * 输入参数: out为5个uint32，count必须5。
 * 输出参数: 当前车型/首次车型/重配标志/10ms次数/20ms次数。
 * 返回值: 0成功，-1参数错误。
 * 其它说明: 只读调度证据，不写算法变量。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_ReadStatus(uint32_t *out,int count) {
    VehicleTypeType vehicle;if(!out||count!=5)return -1;ReadCAN_AppSignal_VEH_Type(&vehicle);
    out[0]=vehicle;out[1]=initialized_vehicle;out[2]=reconfigured;out[3]=tick10_count;out[4]=tick20_count;return 0;
}

/* 只读表格映射复用来源host_api_v2.c；原作者：阙华庭（Ethan Quay）。 */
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
 if(!initialized)return -2;if(!out||group<0||group>=2||channel<0||channel>=6||count<1)return -1;
 if((category==1&&count!=24)||(category==2&&count!=48)||(category==3&&count!=11)||(category==4&&count!=17)||(category==5&&count!=18)||(category==6&&count!=8))return -1; if(category<1||category>6)return -8; for(i=0;i<count;i++)out[i]=NAN;
 cache=&GsaPDC_SnsSigGroupDataCache[group][channel];follow=&GsaPDC_SnsSigGroupDisFollow[group][channel];sys=&GsaPDC_SysDisInfo[group][channel];ix=cache->u8CurIndex;
 if(ix>=PDC_SNS_CYCLE_NUM)return -5;
 if(category==1){
  if(count!=24)return -1;out[0]=now_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;out[3]=cache->SysDataBuf[ix].f32Car_X_Coor;out[4]=cache->SysDataBuf[ix].f32Car_Y_Coor;
  out[5]=cache->MasterBuf[ix].u16ActualDis[0];out[14]=cache->LeftBuf[ix].u16ActualDis[0];out[19]=cache->RightBuf[ix].u16ActualDis[0];
  for(i=0;i<2;i++){out[6+i*4]=cache->MasterBuf[ix].u16FirstEchoDis[i];out[7+i*4]=cache->MasterBuf[ix].u16FirstEchoHeight[i];out[8+i*4]=cache->MasterBuf[ix].u16SecondEchoDis[i];out[9+i*4]=cache->MasterBuf[ix].u16SecondEchoHeight[i];}
  out[15]=cache->LeftBuf[ix].u16FirstEchoDis[0];out[16]=cache->LeftBuf[ix].u16FirstEchoHeight[0];out[17]=cache->LeftBuf[ix].u16SecondEchoDis[0];out[18]=cache->LeftBuf[ix].u16SecondEchoHeight[0];out[20]=cache->RightBuf[ix].u16FirstEchoDis[0];out[21]=cache->RightBuf[ix].u16FirstEchoHeight[0];out[22]=cache->RightBuf[ix].u16SecondEchoDis[0];out[23]=cache->RightBuf[ix].u16SecondEchoHeight[0];return 0;
 }
 if(category==2){
  if(count!=48)return -1;out[0]=now_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;
  /* 原SysDistance0/1、StableDis及High_Valid无等价当前字段，保留NaN，不冒充完整映射。 */
  for(i=0;i<2;i++){
   out[7+i*8]=follow->MasDisData.u16aFollowDis[i];out[9+i*8]=follow->MasDisData.u16aEchoHeight[i];out[10+i*8]=follow->MasDisData.u16aObj_Height[i];out[11+i*8]=follow->MasDisData.enuaObjShapeType[i];out[12+i*8]=follow->MasDisData.enuaFollowType[i];out[13+i*8]=follow->MasDisData.enuaFollowObjType[i];
   out[24+i*2]=cache->MasterBuf[ix].u16ActualDis[i];out[25+i*2]=cache->MasterBuf[ix].u16MaxHeight[i];
   out[28+i*3]=follow->LeftLisDisData.u16aFollowDis[i];out[29+i*3]=follow->LeftLisDisData.u16aEchoHeight[i];out[30+i*3]=follow->LeftLisDisData.u16aObj_Height[i];out[34+i*2]=cache->LeftBuf[ix].u16ActualDis[i];out[35+i*2]=cache->LeftBuf[ix].u16MaxHeight[i];
   out[38+i*3]=follow->RightLisDisData.u16aFollowDis[i];out[39+i*3]=follow->RightLisDisData.u16aEchoHeight[i];out[40+i*3]=follow->RightLisDisData.u16aObj_Height[i];out[44+i*2]=cache->RightBuf[ix].u16ActualDis[i];out[45+i*2]=cache->RightBuf[ix].u16MaxHeight[i];
  }
  out[22]=follow->MasDisData.u8ParallelWallFlag;out[23]=follow->MasDisData.u8ParallelWallCnt;return 0;
 }
 if(category==3){if(count!=11)return -1;out[0]=now_ms/1000.0;for(i=0;i<8;i++)out[i+3]=Gu16SDW_VirtualDis[group][i];return 0;}
 if(category==4){out[0]=now_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;/* 当前最近点不等于旧信号组定位对象，独立category6导出。 */return 0;}
 if(category==5){
  out[0]=now_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuMeasType;out[2]=cache->SysDataBuf[ix].enuCarDir;
  for(i=0;i<2;i++){
   out[4+i*2]=cache->MasterBuf[ix].u16ActualDis[i];out[5+i*2]=cache->MasterBuf[ix].u16MaxHeight[i];
   out[9+i*2]=cache->LeftBuf[ix].u16ActualDis[i];out[10+i*2]=cache->LeftBuf[ix].u16MaxHeight[i];
   out[14+i*2]=cache->RightBuf[ix].u16ActualDis[i];out[15+i*2]=cache->RightBuf[ix].u16MaxHeight[i];
  }
  /* 原独立u16DE_Dis/u16Left_CE_Dis/u16Right_CE_Dis无已确认等价接口，保留NaN。 */
  return 0;
 }
 if(category==6){
  out[0]=now_ms/1000.0;out[1]=group;out[2]=channel;out[3]=sys->u16SysDistance;out[4]=sys->sObjCarCoord.f32ObjX;out[5]=sys->sObjCarCoord.f32ObjY;out[6]=sys->sObjODO_Coord.f32ObjX;out[7]=sys->sObjODO_Coord.f32ObjY;return 0;
 }
 return -8;
}


/****************************************************************************
 * 函数名称: HostV2_ReadTracking
 * 功能描述: 只读当前实际PDC信号组/跟踪结构，支持原Studio轨迹导出。
 * 输入参数: g/c为0..1/0..5，out可写22个double，count必须22。
 * 输出参数: 时间、方向、实际移动、跟踪数/距离/计数、盲区及两个槽位状态。
 * 返回值: 0成功，负值参数或初始化错误。
 * 其它说明: 读取真实字段，不将跟踪枚举当有效布尔，不修改私有状态。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostV2_ReadTracking(int g,int c,double *out,int count) {
    int i,ix;PDC_SnsSigGroupDataCacheType *cache;PDC_SnsSigGroupDisFollowType *follow;PDC_SysDisInfoType *sys;
    if(!initialized)return -2;if(!out||count!=22||g<0||g>1||c<0||c>5)return -1;
    cache=&GsaPDC_SnsSigGroupDataCache[g][c];follow=&GsaPDC_SnsSigGroupDisFollow[g][c];sys=&GsaPDC_SysDisInfo[g][c];ix=cache->u8CurIndex;
    if(ix>=PDC_SNS_CYCLE_NUM)return -5;
    out[0]=now_ms/1000.0;out[1]=cache->SysDataBuf[ix].enuCarDir;out[2]=follow->f32CarMoveLastDetectToNow;
    out[3]=follow->u8FollowNum;out[4]=sys->u16SysDistance;out[5]=sys->u8DistanceValidCnt;out[6]=sys->u8ObjBlindFollowFlag;out[7]=sys->u8ObjBlindFollowInvalidCnt;
    for(i=0;i<2;i++){out[8+i*6]=follow->MasDisData.u8aDisFollowFlag[i];out[9+i*6]=follow->MasDisData.u8aDisFollowValidCnt[i];out[10+i*6]=follow->MasDisData.u8aDisFollowInvalidCnt[i];out[11+i*6]=follow->MasDisData.u8PDC_Force_Follow_Falg[i];out[12+i*6]=follow->MasDisData.u8PDC_Force_Follow_Cnt[i];out[13+i*6]=follow->MasDisData.u16aFollowDis[i];}
    out[20]=cache->SysDataBuf[ix].f32Car_X_Coor;out[21]=cache->SysDataBuf[ix].f32Car_Y_Coor;return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_SetNfd
 * 功能描述: 将每探头已录NFD标志和距离写入当前公开RTE。
 * 输入参数: index为前后12通道，flag为原记录枚举，distance为mm原始11bit值。
 * 输出参数: 真实NFD公开输入，2047截断歧义写正式无效距离65535。
 * 返回值: 0成功，-1参数非法。
 * 其它说明: 不恢复丢失高位，不运行缺原始字段的NFD生产算法。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_SetNfd(int index,int flag,int distance) {
    void(*flags[12])(NFDStatus_enum_t)={Rte_Write_ppSR_NFDDet_FLS_SnsNFDFlag,Rte_Write_ppSR_NFDDet_FL_SnsNFDFlag,Rte_Write_ppSR_NFDDet_FML_SnsNFDFlag,Rte_Write_ppSR_NFDDet_FMR_SnsNFDFlag,Rte_Write_ppSR_NFDDet_FR_SnsNFDFlag,Rte_Write_ppSR_NFDDet_FRS_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RLS_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RL_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RML_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RMR_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RR_SnsNFDFlag,Rte_Write_ppSR_NFDDet_RRS_SnsNFDFlag};
    void(*distances[12])(uint16)={Rte_Write_ppSR_NFDDet_FLS_SnsNFDDistant,Rte_Write_ppSR_NFDDet_FL_SnsNFDDistant,Rte_Write_ppSR_NFDDet_FML_SnsNFDDistant,Rte_Write_ppSR_NFDDet_FMR_SnsNFDDistant,Rte_Write_ppSR_NFDDet_FR_SnsNFDDistant,Rte_Write_ppSR_NFDDet_FRS_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RLS_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RL_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RML_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RMR_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RR_SnsNFDDistant,Rte_Write_ppSR_NFDDet_RRS_SnsNFDDistant};
    if(index<0||index>11||flag<0||flag>1||distance<0||distance>65535)return -1;
    flags[index]((NFDStatus_enum_t)flag);distances[index](distance==2047?65535:(uint16)distance);return 0;
}
/****************************************************************************
 * 函数名称: HostCurrent_SetNoise
 * 功能描述: 独立恢复12探头和8区域已录噪声标志。
 * 输入参数: index为0..19，value为原记录0/1。
 * 输出参数: 当前Noise公开RTE。
 * 返回值: 0成功，-1参数错误。
 * 其它说明: 只写日志有记录的标志，不用默认零替代未知硬件故障。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_SetNoise(int index,int value) {
    void(*writes[20])(NoiseStatus_enum_t)={Rte_Write_ppSR_NoiseDet_FLS_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_FL_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_FML_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_FMR_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_FR_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_FRS_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RLS_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RL_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RML_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RMR_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RR_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_RRS_SnsNoiseFlag,Rte_Write_ppSR_NoiseDet_enuFrontAreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuRearAreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuFrontPDC_AreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuRearPDC_AreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuFrontLeftSide_AreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuRearLeftSide_AreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuFrontRightSide_AreaNoiseFlag,Rte_Write_ppSR_NoiseDet_enuRearRightSide_AreaNoiseFlag};
    if(index<0||index>19||value<0||value>1)return -1;
    writes[index]((NoiseStatus_enum_t)value);return 0;
}
/****************************************************************************
 * 函数名称: HostCurrent_ReadModes
 * 功能描述: 读回四种真实模式RTE及当前PDC已消费模式。
 * 输入参数: out为6个int，count必须6。
 * 输出参数: APP/BSW阈值、APP/驱动波形、PDC阈值和波形。
 * 返回值: 0成功，-1参数错误。
 * 其它说明: 只读观测，PDC尚未执行时保留初始化消费值。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_ReadModes(int *out,int count) {
    SnsThresMode_enum_t a,b;SnsSendWaveMode_enum_t c,d;
    if(!out||count!=6)return -1;
    Rte_Read_rpSR_APP_SnsThresMode(&a);Rte_Read_rpSR_BSW_SnsThresMode(&b);
    Rte_Read_rpSR_APP_WaveMode(&c);Rte_Read_rpSR_SnsSendWaveMode(&d);
    out[0]=a;out[1]=b;out[2]=c;out[3]=d;out[4]=Gu8PDC_GravelDetInterface_Flag;out[5]=GsPDC_CAN_Infor.enuWaveMode;return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_SetDiag
 * 功能描述: 读取402记录中的主控故障和SPI状态，供实际PAS状态机消费。
 * 输入参数: v为2个Master故障、2个SPI超时及12探头故障，均0/1；time_ms到达时间。
 * 输出参数: 宿主拥有的硬件状态观测边界。
 * 返回值: 0成功，负值参数或时间错误。
 * 其它说明: 缺失或超过200ms由读取服务返回故障，不伪装正常硬件。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_SetDiag(const uint32_t *v,int count,uint32_t time_ms) {
    if(!initialized)return -2;if(!v||count!=16)return -1;if(time_ms<now_ms)return -3;
    int i;for(i=0;i<16;i++)if(v[i]>1)return -1;
    for(i=0;i<12;i++)recorded_sensor_error[i]=(uint8)v[4+i];
    ecu_error=(uint8)(v[0]||v[1]||v[2]||v[3]);diag_ms=time_ms;have_diag=1;return 0;
}
/****************************************************************************
 * 函数名称: DSI3_COM_GetECUInternalErrSts
 * 功能描述: 按已录402复现主控/SPI故障汇总，缺失保守失败。
 * 输入参数: 无，状态由HostCurrent_SetDiag更新。
 * 输出参数: 无。
 * 返回值: 1故障/未知/过期，0已录无故障。
 * 其它说明: 只作为已录输入边界，不执行真实驱动或隐去未知状态。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
uint8 DSI3_COM_GetECUInternalErrSts(void) {
    return !have_diag||now_ms<diag_ms||now_ms-diag_ms>200?1:ecu_error;
}
/****************************************************************************
 * 函数名称: SnsDiag_ReadFrontSnsGroupErrSts
 * 功能描述: 按已录402实际探头故障汇总前组故障。
 * 输入参数: 无。
 * 输出参数: 无。
 * 返回值: 存在失败或未知探头返回1，其余0；遮挡保持独立语义。
 * 其它说明: 汇总的是已录生产边界，不将401参考输出倒灌。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
boolean SnsDiag_ReadFrontSnsGroupErrSts(void) {
    int c;if(!have_diag||now_ms<diag_ms||now_ms-diag_ms>200)return 1;
    for(c=0;c<6;c++)if(recorded_sensor_error[c])return 1;return 0;
}
/****************************************************************************
 * 函数名称: SnsDiag_ReadRearSnsGroupErrSts
 * 功能描述: 按已录402实际探头故障汇总后组故障。
 * 输入参数: 无。
 * 输出参数: 无。
 * 返回值: 存在失败或未知探头返回1，其余0。
 * 其它说明: 仅已录输入汇总，无真实硬件调用。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
boolean SnsDiag_ReadRearSnsGroupErrSts(void) {
    int c;if(!have_diag||now_ms<diag_ms||now_ms-diag_ms>200)return 1;
    for(c=6;c<12;c++)if(recorded_sensor_error[c])return 1;return 0;
}
/****************************************************************************
 * 函数名称: SnsDiag_ReadSysSnsGroupErrSts
 * 功能描述: 按当前前后组输入汇总系统故障供PSL消费。
 * 输入参数: 无。
 * 输出参数: 无。
 * 返回值: 前组或后组故障为1。
 * 其它说明: 与原汇总OR逻辑一致，未知状态不当正常。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
boolean SnsDiag_ReadSysSnsGroupErrSts(void) {return SnsDiag_ReadFrontSnsGroupErrSts()||SnsDiag_ReadRearSnsGroupErrSts();}
/****************************************************************************
 * 函数名称: CpApTimeManager_NoVlan_Slave_GetCurrentTime
 * 功能描述: 提供确定性宿主时间，明确保持未同步状态。
 * 输入参数: stamp/data必须非空。
 * 输出参数: 秒/纳秒时间；timeBaseStatus=0表示没有实车同步证明。
 * 返回值: 0可读取虚拟时间，1空指针。
 * 其它说明: 只使用回放时间，不读取墙钟或宣称真实发波时间。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType CpApTimeManager_NoVlan_Slave_GetCurrentTime(StbM_TimeStampType *stamp,StbM_UserDataType *data) {
    if(!stamp||!data)return 1;memset(stamp,0,sizeof(*stamp));memset(data,0,sizeof(*data));
    stamp->seconds=now_ms/1000;stamp->nanoseconds=(now_ms%1000)*1000000;return 0;
}
/****************************************************************************
 * 函数名称: Rte_Write_CtCdd_UssDriver_UssObjInfo_UssObjInfo
 * 功能描述: 保存真实PointCloud算法公开输出。
 * 输入参数: data非空对象结构。
 * 输出参数: captured_objects快照。
 * 返回值: 0成功，1空指针。
 * 其它说明: 仅接收输出，不替代或伪造算法结果。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType Rte_Write_CtCdd_UssDriver_UssObjInfo_UssObjInfo(const UssObjInfo_DDS *data) {
    if(!data)return 1;captured_objects=*data;return 0;
}
/****************************************************************************
 * 函数名称: Rte_Write_CtCdd_UssDriver_UssParkingSlot_Element
 * 功能描述: 保存真实PSL算法公开车位输出。
 * 输入参数: data非空车位结构。
 * 输出参数: captured_slots快照。
 * 返回值: 0成功，1空指针。
 * 其它说明: 单线程结果接收，未连接车辆。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
Std_ReturnType Rte_Write_CtCdd_UssDriver_UssParkingSlot_Element(const UssParkingSlot *data) {
    if(!data)return 1;captured_slots=*data;return 0;
}

/****************************************************************************
 * 函数名称: HostCurrent_ReadDiagnostics
 * 功能描述: 只读查询实际诊断边界的前组、后组与主控故障。
 * 输入参数: out为3个int，count必须3。
 * 输出参数: 前组、后组、主控故障；1表示故障或未知/过期，0为已录正常。
 * 返回值: 0成功，-1参数错误，-2尚未初始化。
 * 其它说明: 调用与算法相同的读取接口，不修改诊断状态或执行调度。
 * 修改日期: 2026-11-09；AI协作草稿，责任工程师待确认。
 ****************************************************************************/
EXPORT int HostCurrent_ReadDiagnostics(int *out,int count) {
    if(!initialized)return -2;
    if(!out||count!=3)return -1;
    out[0]=SnsDiag_ReadFrontSnsGroupErrSts();
    out[1]=SnsDiag_ReadRearSnsGroupErrSts();
    out[2]=DSI3_COM_GetECUInternalErrSts();
    return 0;
}
