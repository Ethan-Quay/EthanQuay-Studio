"""板载采集的有界显示邮箱与A2L批读计划；不接触正式仓库、无目标写操作。"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/board_capture_runtime.py
from collections import deque
from dataclasses import dataclass
from queue import Empty
import threading

class CaptureEvents:
    """控制事件按序保留；每个ID只保留最新显示快照，录制由采集线程独立落盘。"""
    def __init__(self):
        self._lock=threading.Lock()
        self._control=deque()
        self._latest={}
    def put(self, item):
        kind, payload=item
        with self._lock:
            if kind=='snapshot':
                self._latest[payload['snapshot'].location.spec.frame_id]=payload
            else:
                if kind in ('pool_error','pool_skipped'):
                    self._latest.pop(payload[0],None)
                if kind=='stopped':
                    self._latest.clear()
                self._control.append(item)
    def get_nowait(self):
        with self._lock:
            if self._control: return self._control.popleft()
            if not self._latest: raise Empty()
            ident=0x300 if 0x300 in self._latest else next(iter(self._latest))
            return ('snapshot', self._latest.pop(ident))
    def qsize(self):
        with self._lock: return len(self._control)+len(self._latest)

@dataclass(frozen=True)
class ReadBatch:
    locations: tuple
    address: int
    size: int
    extension: int
    @property
    def ids(self):
        return tuple(x.spec.frame_id for x in self.locations)

def plan_batches(locations, max_bytes, enabled=True):
    """按A2L同扩展地址的相邻池合并读取；只跨最多3字节对齐填充，不跨业务内存间隙。
    max_bytes为ECU协商MAX_CTO减响应头；超过单包的池单独由client分块，不截短池。
    """
    batches=[]
    for item in sorted(locations,key=lambda x:(x.address_extension,x.address)):
        if item.address<0 or item.address+item.spec.pool_length>0x100000000:
            raise ValueError('A2L池地址越过32位空间')
        if batches and enabled:
            previous=batches[-1]
            gap=item.address-(previous.address+previous.size)
            size=item.address+item.spec.pool_length-previous.address
            if previous.extension==item.address_extension and 0<=gap<=3 and size<=max_bytes:
                batches[-1]=ReadBatch(previous.locations+(item,),previous.address,size,previous.extension)
                continue
        batches.append(ReadBatch((item,),item.address,item.spec.pool_length,item.address_extension))
    return batches

class PollScheduler:
    """按截止时间只读轮询；后台超期时与优先池交替，各类池内按上次服务时间公平选择。"""
    def __init__(self,batches,periods,now):
        self.batches=list(batches)
        self.periods=[min(periods.get(x.spec.frame_id,x.spec.expected_period_ms) for x in b.locations)/1000
                      for b in batches]
        self.due=[now]*len(batches)
        self.errors=[0]*len(batches)
        self.fast_streak=0
        self.last_served=[now-1000]*len(batches)
    def choose(self,now):
        """按到期时间选择只读池；超周期后台池等待一个快速池后优先，防止任何类别饿死。"""
        # In an overloaded 20ms network the requested pool periods cannot all be met.
        # Cap priority traffic, then serve the least-recently-read raw batch rather than
        # repeatedly sacrificing raw data to two always-overdue fast input pools.
        ready=[i for i,t in enumerate(self.due) if t<=now]
        if not ready:return min(range(len(self.due)),key=self.due.__getitem__)
        pdc=[i for i in ready if 0x300 in self.batches[i].ids]
        vehicle=[i for i in ready if any(x in (0x401,0x6F3) for x in self.batches[i].ids)]
        background=[i for i in ready if i not in pdc and i not in vehicle]
        # Limit consecutive fast-pool reads so overdue raw pools are served,
        # while preserving explicit minimum service intervals for PDC/vehicle.
        overdue=[i for i in background if now-self.last_served[i] >= self.periods[i]]
        if overdue and self.fast_streak >= 1:
            return min(overdue,key=lambda i:self.last_served[i])
        priority=[i for i in pdc if now-self.last_served[i]>=0.080]
        priority.extend(i for i in vehicle if now-self.last_served[i]>=0.120)
        if priority:return min(priority,key=lambda i:self.last_served[i])
        if overdue:return min(overdue,key=lambda i:self.last_served[i])
        if background:return min(background,key=lambda i:self.last_served[i])
        return min(ready,key=self.due.__getitem__)
    def finish(self,index,now,failed=False):
        """记录服务时间与连续次数；失败池指数退避，不扩大任何ECU读写权限。"""
        self.last_served[index]=now
        if 0x300 in self.batches[index].ids or any(x in (0x401,0x6F3) for x in self.batches[index].ids):
            self.fast_streak+=1
        else:
            self.fast_streak=0
        if failed:
            self.errors[index]+=1
            self.due[index]=now+min(2.0,0.1*2**min(self.errors[index]-1,4))
        else:
            self.errors[index]=0
            deadline=self.due[index]+self.periods[index]
            if deadline<=now:
                deadline+=int((now-deadline)//self.periods[index]+1)*self.periods[index]
            self.due[index]=deadline
