# -*- coding: utf-8 -*-
"""实际输入契约回归；作者：阙华庭（Ethan Quay）。仅外部仿真工具。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tests/test_replay_inputs.py
import unittest
from replay_inputs import source_policy,snapshot_values,raw_values

class InputTests(unittest.TestCase):
    def test_real_can_always_wins(self):
        self.assertEqual(source_policy({0x301:1,0x6F3:10},'controlled'),'recorded_301')
        self.assertEqual(source_policy({0x6F3:10},'controlled'),'recorded_6F3_controlled')
        self.assertEqual(source_policy({0x6F3:10},'strict'),'missing_301_strict')
        self.assertEqual(source_policy({},'controlled'),'missing_vehicle_input')
    def test_snapshot_keeps_public_enum_and_units(self):
        d=dict(zip(['Car_Gear','Car_Spd','Car_Steering_Angle','Car_YawRate','Car_RL_Wheel_Dir','Car_RR_Wheel_Dir','Car_RL_Wheel_Pulse','Car_RR_Wheel_Pulse','Car_RL_Wheel_Spd','Car_RR_Wheel_Spd','Car_OutTemp'],[3,24,1,-0.06,1,1,31,2686,234,234,0]))
        self.assertEqual(snapshot_values(d),[3,24,1,-0.06,1,1,31,2686,234,234,0])
        d['Car_Gear']=7;d['Car_RL_Wheel_Dir']=3
        self.assertEqual(snapshot_values(d)[0],-1);self.assertEqual(snapshot_values(d)[4],3)
        d['Car_YawRate']=float('nan')
        with self.assertRaises(ValueError):snapshot_values(d)
    def test_raw_status_preserves_error_and_real_faults(self):
        d={key:0 for key in ['Master_Meas_Type','SnsWorkSts','UpdateFlg','Master_Rtm','MasterEchoCnt','LeftEchoCnt','RightEchoCnt','Update_Cnt','NFD1_Echo1','NFD2_Result','NoiseSum','RingFrequency','SnsErrorType','NFD_Cal_Dis']}
        for prefix in ['Master_Distance','Master_EchoHigh','LeftListen_Distance','LeftListen_EchoHigh','RightListen_Distance','RightListen_EchoHigh']:
            for i in range(4):d[f'{prefix}_{i}']=1960 if 'Distance' in prefix else 3000
        v={'FML_Covered_Flag':0,'FML_NFD_Flag':0};d['SnsErrorType']=5
        controlled,conflict=raw_values(d,v,'FML','controlled');strict,_=raw_values(d,v,'FML','strict')
        self.assertTrue(conflict);self.assertEqual(len(controlled),42);self.assertEqual(controlled[38],5)
        self.assertEqual(controlled[8],1960);self.assertEqual(controlled[41],0);self.assertEqual(strict[41],1)
        for error in (1,2,3,4,6):
            d['SnsErrorType']=error;self.assertEqual(raw_values(d,v,'FML','controlled')[0][41],1)
        d['SnsErrorType']=5;v['FML_Covered_Flag']=1
        self.assertEqual(raw_values(d,v,'FML','controlled')[0][41],2)
        v['FML_Covered_Flag']=0;d['SnsWorkSts']=1
        self.assertEqual(raw_values(d,v,'FML','controlled')[0][41],1)
        with self.assertRaises(ValueError):raw_values(d,None,'FML','controlled')
