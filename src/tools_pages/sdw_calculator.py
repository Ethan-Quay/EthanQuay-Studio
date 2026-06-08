# -*- coding: utf-8 -*-
"""SDW geometry calculator embedded in Studio; preserves the original absolute-leg formula."""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: tools_pages/sdw_calculator.py
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from engineering_paths import export_dir, write_export
from ui_theme import PANEL, FG, MUTED, ACCENT

UNITS = ("mm", "cm", "m")


@dataclass(frozen=True)
class SDWResult:
    ax: float
    ay: float
    bx: float
    by: float
    dx: float
    dy: float
    distance: float
    cos_theta: float
    sin_theta: float
    unit: str


def calculate_sdw(ax, ay, bx, by, unit="mm") -> SDWResult:
    """Coordinates share a unit; absolute dx/dy match 快速计算SDW参数程序.py."""
    if unit not in UNITS:
        raise ValueError("请选择坐标单位：mm、cm 或 m。")
    try:
        ax, ay, bx, by = map(float, (ax, ay, bx, by))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("A、B 点的 X / Y 坐标必须填写有效数字。") from exc
    if not all(math.isfinite(v) for v in (ax, ay, bx, by)):
        raise ValueError("坐标必须是有限数字，不能填写 NaN 或无穷大。")
    dx, dy = abs(bx - ax), abs(by - ay)
    distance = math.hypot(dx, dy)
    if not math.isfinite(distance):
        raise ValueError("坐标差过大，请检查数值和单位。")
    if distance == 0:
        raise ValueError("A、B 两点重合，无法计算 sin / cos。")
    return SDWResult(ax, ay, bx, by, dx, dy, distance, dx / distance, dy / distance, unit)


def result_text(result: SDWResult) -> str:
    return ("SDW 参数计算\n"
        f"点 A = ({result.ax:g}, {result.ay:g}) {result.unit}\n"
        f"点 B = ({result.bx:g}, {result.by:g}) {result.unit}\n"
        f"水平距离 |ΔX|：{result.dx:.3f} {result.unit}\n"
        f"垂直距离 |ΔY|：{result.dy:.3f} {result.unit}\n"
        f"两点直线距离：{result.distance:.3f} {result.unit}\n"
        f"cosθ = |ΔX| / 距离：{result.cos_theta:.3f}\n"
        f"sinθ = |ΔY| / 距离：{result.sin_theta:.3f}\n"
        "沿用原脚本绝对边长公式；sin/cos 无量纲，不表示带方向的航向角。\n")


class SDWCalculator(ttk.Frame):
    def __init__(self, parent, *, protected_repo=None):
        super().__init__(parent, padding=18)
        self.protected_repo = protected_repo or (lambda: "")
        self.coordinates = {key: tk.StringVar(self) for key in ("ax", "ay", "bx", "by")}
        self.unit = tk.StringVar(self, value="mm")
        self.result = None
        self.status = tk.StringVar(self, value="填写两点坐标后点击计算。")
        self.values = {key: tk.StringVar(self, value="—") for key in ("dx", "dy", "distance", "cos_theta", "sin_theta")}
        self._build_ui()
        for variable in (*self.coordinates.values(), self.unit):
            variable.trace_add("write", self._invalidate)
        self.bind("<Return>", lambda event: self.calculate())

    def _build_ui(self):
        ttk.Label(self, text="SDW 参数计算", font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        ttk.Label(self, text="输入点 A、B 的坐标，计算直线距离和绝对边长对应的 sin / cos。").pack(anchor="w", pady=(4, 14))
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(1, weight=1)
        inputs = ttk.LabelFrame(body, text="两点坐标", padding=16, style="Card.TLabelframe")
        inputs.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        for col, label in enumerate(("坐标点", "X", "Y")):
            ttk.Label(inputs, text=label).grid(row=0, column=col, sticky="w", padx=6, pady=6)
        for row, point in enumerate(("a", "b"), start=1):
            ttk.Label(inputs, text=f"点 {point.upper()}").grid(row=row, column=0, padx=6, pady=8)
            for col, axis in enumerate(("x", "y"), start=1):
                entry = ttk.Entry(inputs, textvariable=self.coordinates[point+axis], width=14)
                entry.grid(row=row, column=col, sticky="ew", padx=6, pady=8)
                entry.bind("<Return>", lambda event: self.calculate())
        inputs.columnconfigure(1, weight=1)
        inputs.columnconfigure(2, weight=1)
        ttk.Label(inputs, text="坐标单位").grid(row=3, column=0, padx=6, pady=8)
        ttk.Combobox(inputs, textvariable=self.unit, values=UNITS, state="readonly", width=12).grid(row=3, column=1, sticky="w", padx=6)
        actions = ttk.Frame(inputs)
        actions.grid(row=4, column=0, columnspan=3, sticky="w", pady=10)
        ttk.Button(actions, text="计算参数", style="Primary.TButton", command=self.calculate).pack(side="left")
        ttk.Button(actions, text="3-4-5 示例", command=self.load_example).pack(side="left", padx=6)
        ttk.Button(actions, text="重置", command=self.reset).pack(side="left")
        results = ttk.LabelFrame(body, text="计算结果 · 显示三位小数", padding=16, style="Card.TLabelframe")
        results.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        labels = (("dx", "水平距离 |ΔX|"), ("dy", "垂直距离 |ΔY|"), ("distance", "两点直线距离"), ("cos_theta", "cosθ = |ΔX| / 距离"), ("sin_theta", "sinθ = |ΔY| / 距离"))
        for row, (key, label) in enumerate(labels):
            ttk.Label(results, text=label).grid(row=row, column=0, sticky="w", pady=8)
            ttk.Label(results, textvariable=self.values[key], font=("Consolas", 13, "bold")).grid(row=row, column=1, sticky="e", padx=(20, 0))
        results.columnconfigure(1, weight=1)
        self.diagram = tk.Canvas(body, background=PANEL, highlightthickness=0, height=180)
        self.diagram.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=16)
        self.diagram.bind("<Configure>", lambda event: self._draw())
        ttk.Label(self, text="四个坐标使用同一单位；切换单位只改变单位标记，不会换算已填数值。").pack(anchor="w")
        ttk.Label(self, text="沿用原脚本：ΔX、ΔY 取绝对值；本页不计算有方向的航向角。").pack(anchor="w", pady=4)
        footer = ttk.Frame(self)
        footer.pack(fill="x", pady=(10, 0))
        self.export_buttons = []
        for label, callback in (("复制结果", self.copy_result), ("保存 TXT", self.save_text), ("保存 JSON", self.save_json)):
            button = ttk.Button(footer, text=label, command=callback, state="disabled")
            button.pack(side="left", padx=(0, 8))
            self.export_buttons.append(button)
        ttk.Label(footer, textvariable=self.status, wraplength=450).pack(side="left", padx=8)

    def _invalidate(self, *_):
        self.result = None
        for value in self.values.values():
            value.set("—")
        for button in self.export_buttons:
            button.configure(state="disabled")
        self.status.set("输入已修改，请重新计算。")
        self._draw()

    def calculate(self):
        try:
            result = calculate_sdw(*(self.coordinates[k].get().strip() for k in ("ax", "ay", "bx", "by")), self.unit.get())
        except ValueError as exc:
            self._invalidate()
            self.status.set(str(exc))
            messagebox.showerror("无法计算 SDW 参数", str(exc), parent=self)
            return False
        self.result = result
        for key, variable in self.values.items():
            suffix = f" {result.unit}" if key in ("dx", "dy", "distance") else ""
            variable.set(f"{getattr(result, key):.3f}{suffix}")
        for button in self.export_buttons:
            button.configure(state="normal")
        self.status.set("计算完成；JSON 保存未舍入的数值。")
        self._draw()
        return True

    def load_example(self):
        for key, value in zip(("ax", "ay", "bx", "by"), (0, 0, 3, 4)):
            self.coordinates[key].set(str(value))
        self.unit.set("mm")
        self.calculate()

    def reset(self):
        for variable in self.coordinates.values():
            variable.set("")
        self.unit.set("mm")
        self.status.set("填写两点坐标后点击计算。")

    def _draw(self):
        canvas = self.diagram
        canvas.delete("all")
        width, height = max(canvas.winfo_width(), 200), max(canvas.winfo_height(), 150)
        if self.result is None:
            canvas.create_text(width/2, height/2, text="计算后显示绝对边长示意图", fill=MUTED)
            return
        r = self.result
        scale = min((width-140)/max(r.dx, 1e-100), (height-90)/max(r.dy, 1e-100))
        x, y = 70, height-45
        xx, yy = x + r.dx*scale, y - r.dy*scale
        canvas.create_line(x,y,xx,y,xx,yy, fill=MUTED, width=2)
        canvas.create_line(x,y,xx,yy, fill=ACCENT, width=3)
        for px, py in ((x,y), (xx,yy)):
            canvas.create_oval(px-4,py-4,px+4,py+4,fill=ACCENT,outline="")
        canvas.create_text(width/2, 18, text="边长示意（ΔX、ΔY 取绝对值）", fill=MUTED)
        canvas.create_text((x+xx)/2,y+18,text=f"|ΔX| = {r.dx:.3f}",fill=FG)
        canvas.create_text(xx+12,(y+yy)/2,anchor="w",text=f"|ΔY| = {r.dy:.3f}",fill=FG)
        canvas.create_text(x-12,y,anchor="e",text="A",fill=ACCENT)
        canvas.create_text(xx,yy-12,text="B",fill=ACCENT)

    def copy_result(self):
        if self.result is None:
            return
        self.clipboard_clear()
        self.clipboard_append(result_text(self.result))
        self.status.set("已复制计算结果。")

    def _save(self, suffix):
        if self.result is None:
            return
        output = filedialog.asksaveasfilename(parent=self, title="保存 SDW 计算结果", initialdir=str(export_dir()), initialfile=f"SDW_parameters{suffix}", defaultextension=suffix, filetypes=[("JSON" if suffix==".json" else "文本文件", "*"+suffix)])
        if not output:
            return
        text = result_text(self.result) if suffix==".txt" else json.dumps({**asdict(self.result), "formula": "dx=abs(bx-ax); dy=abs(by-ay); distance=hypot(dx,dy); cos=dx/distance; sin=dy/distance"}, ensure_ascii=False, indent=2)+"\n"
        try:
            write_export(output, text, self.protected_repo())
        except (OSError, ValueError) as exc:
            self.status.set(f"保存失败：{exc}")
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self.status.set(f"已保存：{Path(output).name}")

    def save_text(self):
        self._save(".txt")

    def save_json(self):
        self._save(".json")
