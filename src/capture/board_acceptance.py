"""Host-native embedded workspace acceptance, executable in source and frozen releases."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: capture/board_acceptance.py
from pathlib import Path
from types import SimpleNamespace
import argparse, json, os, tempfile, time
from unittest.mock import patch
import tkinter as tk
from board_console import BoardConsole
from board_replay import BoardRecording

def wait_until(root, condition, timeout=8):
    result=[]
    def inspect():
        try:
            if condition(): result.append(True);root.quit();return
            if time.monotonic()>=end: root.quit();return
            root.after(15,inspect)
        except BaseException as error: result.append(error);root.quit()
    end=time.monotonic()+timeout
    root.after(0,inspect)
    root.mainloop()
    if result and isinstance(result[0],BaseException):raise result[0]
    if not result:raise AssertionError('GUI状态等待超时')

def make_console(root, dbc, output, a2l=''):
    studio=SimpleNamespace(process=None,_save=lambda:None,
        _prepare_board_vehicle_replay=lambda:None,_check_board_capture_contract=lambda:None)
    return BoardConsole(root,studio=studio,a2l_var=tk.StringVar(root,str(a2l)),
        dbc_var=tk.StringVar(root,str(dbc)),log_dir_var=tk.StringVar(root,str(output)))

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--asc',required=True,type=Path)
    parser.add_argument('--dbc',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args(argv)
    args.output.mkdir(parents=True,exist_ok=False)
    from sim_app import Workbench
    root=Workbench(smoke=True)
    root.geometry('1440x920')
    root.deiconify();root.update_idletasks()
    panel=root.board_console
    panel.dbc_var.set(str(args.dbc))
    panel.log_dir_var.set(str(args.output/'captures'))
    root.debug_notebook.select(panel.master)
    report={'passed':False,'scope':'real embedded UI, ASC recorded values; no ECU connection'}
    try:
        with patch('socket.socket') as socket, patch('subprocess.Popen') as spawn:
            panel.load_recording(args.asc)
            wait_until(root,lambda:panel.recording is not None,30)
            tabs=[panel.notebook.tab(t,'text') for t in panel.notebook.tabs()]
            assert tabs==['PDC总览','DECE监控','原始探头','状态与标志位','录制与回灌']
            assert panel.winfo_toplevel() is root
            for tab in panel.notebook.tabs():
                panel.notebook.select(tab)
                root.update_idletasks()
                assert panel.record_button.winfo_ismapped(), 'record button hidden on a live page'
                assert panel.record_output_entry.winfo_ismapped(), 'Output hidden on a live page'
            panel.notebook.select(0)

            first,last=panel.recording.bounds(panel.channel_var.get())
            panel.show_time((first+last)/2)
            rows=panel.recording.at(panel.channel_var.get(),panel.replay_time)
            if 0x300 in rows and not rows[0x300]['error']:
                decoded=rows[0x300]['decoded']
                assert all(panel.final_canvas.values[k]==decoded.get(k) for k in panel.final_canvas.values)
                assert all(panel.algorithm_canvas.values[k]==decoded.get(k) for k in panel.algorithm_canvas.values)
            before=panel.replay_time;panel.step();assert panel.replay_time>=before
            panel.show_time(first);panel.speed_var.set('0.5x');panel.play()
            wait_until(root,lambda:panel.replay_time>first,3)
            panel.pause();stopped=panel.replay_time
            root.update();time.sleep(0.06);root.update();assert panel.replay_time==stopped
            panel.show_time(last);panel.step();assert panel.replay_time==last
            socket.assert_not_called();spawn.assert_not_called()
            root.update()
            report.update(passed=True,tabs=tabs,frames=len(panel.recording.frames),channels=panel.recording.channels,
                bounds=[first,last],single_root=True,no_socket=True,no_child_gui=True,
                playback_pause_step_seek=True,capture_controls_on_all_tabs=True,
                final_sensor_count=len(panel.final_canvas.values),
                algorithm_sector_count=len(panel.algorithm_canvas.values),
                geometry={'width':panel.winfo_width(),'height':panel.winfo_height(),
                'final_canvas':[panel.final_canvas.winfo_width(),panel.final_canvas.winfo_height()],
                'algorithm_canvas':[panel.algorithm_canvas.winfo_width(),panel.algorithm_canvas.winfo_height()]})
    finally:
        panel.shutdown(timeout=3);root.destroy()
        (args.output/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('BOARD_EMBEDDED_ACCEPTANCE_OK',args.output/'acceptance.json')
    return 0
if __name__=='__main__':raise SystemExit(main())
