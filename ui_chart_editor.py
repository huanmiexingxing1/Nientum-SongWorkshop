# -*- coding: utf-8 -*-
"""谱面编辑器：官方全音符类型、卡点波形/起音/节拍网格、拖拽定位、缺口自动补齐、试听、保存"""
import os, json, copy, time, math, tempfile, threading, subprocess
import tkinter as tk
from tkinter import ttk, messagebox
from core import chart as CH, paths as P, library as LIB, pipeline as PL
from ui_common import C, font, F_H2, F_SMALL, F_TINY, center_window

try:
    import winsound
except Exception:
    winsound = None

ROW_TOP = 96; ROW_H = 112
LANE_ROWS = {7: (ROW_TOP, ROW_TOP + ROW_H), 8: (ROW_TOP + ROW_H + 6, ROW_TOP + 2 * ROW_H + 6)}
COIN_Y0 = ROW_TOP + 2 * ROW_H + 18; COIN_H = 44
ROAD_Y0 = COIN_Y0 + COIN_H + 26; ROAD_H = 96; ROAD_MID = ROAD_Y0 + ROAD_H // 2
CANVAS_H = ROAD_Y0 + ROAD_H + 22
LEFT_PAD = 64
SLOPE_ANGLE_DEG = {1: 5.5, 2: 11.0}

PALETTE = [
    ('crystal', 8, '地面单击', C['accent2']),
    ('crystal', 7, '空中单击(跳跃)', C['accent']),
    ('orb', 8, '地面长按', '#2aa7b5'),
    ('orb', 7, '跳跃长按', '#e2507d'),
    ('doublehold', 8, '双长按(上+下)', '#c2185b'),
    ('chord', 8, '双押(上+下)', '#8b5cf6'),
    ('coin', 8, '黄星 Coin', C['gold']),
    ('multihit', 8, '连打 MultiHit', '#6d5bd0'),
]


def kind_of(it):
    return str(it.get('__class__', '')).split('.')[-1]


def skeleton_gaps(doc, duration):
    gs = sorted([(float(it['fTimePlay']), int(it.get('eFFGroundPreset', {}).get('value__', 0)))
                 for it in doc.skeleton if kind_of(it) == 'CRAFormatDataFFChangeGroundPreset'])
    out = []
    for i, (t, v) in enumerate(gs):
        if v == 2:
            t2 = gs[i + 1][0] if i + 1 < len(gs) else duration + 1.0
            if t2 - t > 0.08:
                out.append((t, t2))
    return out


def gap_covered(notes, gaps):
    """缺口覆盖：任意轨长按（跳跃长按/地面长按）整段跨过，或缺口内跳跃单击/双押均算通过。"""
    ok = 0; bad = []
    for g0, g1 in gaps:
        c = False
        for n in notes:
            if n['kind'] == 'orb' and n['t'] <= g0 + 0.06 and n['t'] + n['dur'] >= g1 - 0.06:
                c = True; break
            if n['kind'] == 'crystal' and (not n.get('chord') or n['lane'] == 7) and g0 - 1e-6 <= n['t'] < g1 - 1e-6 and (n.get('chord') or n['lane'] == 7):
                c = True; break
        if c: ok += 1
        else: bad.append((round(g0, 2), round(g1, 2)))
    return ok, len(gaps), bad


def road_elevation_fn(road, end_t):
    """按跑道坡道（原生 angle 1/2=上坡 mild/steep，5/6=下坡）计算编辑器里的轨道高度曲线（像素）：
    上坡向右上方斜升、下坡向右下方斜降，平地保持前一段高度；整体限制在 ±36px 内。"""
    slopes = []
    for s in (road or {}).get('slopes', []):
        if isinstance(s, dict):
            slopes.append((float(s.get('t0', 0)), float(s.get('t1', 0)), 1 if int(s.get('dir', 1)) >= 0 else -1, 2 if int(s.get('level', 1)) >= 2 else 1))
    slopes.sort()
    # 原始累计高度（以坡度角速度积分）：dr/dt = dir * tan(angle_deg)
    pts = [(0.0, 0.0)]
    h = 0.0; cur = 0.0
    for (t0, t1, d, lv) in slopes:
        if t0 > cur:
            pts.append((t0, h)); cur = t0
        ang = math.radians(SLOPE_ANGLE_DEG.get(lv, 5.5))
        h += d * math.tan(ang) * max(0.0, t1 - t0)
        pts.append((t1, h)); cur = max(cur, t1)
    pts.append((max(cur, end_t), h))
    # 归一化到 ±34px
    mx = max([abs(v) for _, v in pts] + [1e-6])
    scale = 34.0 / mx

    def elev(t):
        prev_t, prev_h = pts[0]
        if t <= prev_t:
            return 0.0
        for (tt, hh) in pts[1:]:
            if t <= tt:
                if tt - prev_t < 1e-9:
                    return -hh * scale
                return -(prev_h + (hh - prev_h) * (t - prev_t) / (tt - prev_t)) * scale
            prev_t, prev_h = tt, hh
        return -prev_h * scale
    return elev, slopes


class ChartEditor(tk.Toplevel):
    def __init__(self, parent, song_id, difficulty='hard', on_saved=None):
        super().__init__(parent)
        self.song_id = song_id
        self.difficulty = difficulty
        self.on_saved = on_saved
        self.meta = LIB.load_meta(song_id) or {}
        self.sdir = LIB.song_dir(song_id)
        self.chart_path = os.path.join(self.sdir, 'chart_%s.bytes' % difficulty)
        self.audio_path = os.path.join(self.sdir, 'audio.wav')
        self.duration = float(self.meta.get('duration') or 0) or 180.0
        self.bpm = float(self.meta.get('bpm') or 120.0)
        self.doc = CH.ChartDoc(self.chart_path)
        self.orig_snapshot = copy.deepcopy(self.doc.notes)
        self.undo_stack = []
        self.dirty = False
        self.palette = PALETTE[1]
        self.selected = None
        self.hitboxes = []
        self.pps = 110.0
        self.wave = self._load_wave()
        self.playing = False
        self.play_start_mono = 0.0; self.play_offset = 0.0; self.play_playhead = None; self._play_tmp = None
        self.play_end = 0.0
        self._drag = None
        self.road_elev, self.road_slopes = road_elevation_fn(self.doc.road, self.duration + 2.0)
        self.gaps = [(float(g['t0']), float(g['t1'])) for g in self.doc.road.get('gaps', [])]
        self.target_var = tk.StringVar(value=str(self.doc.road.get('target_level', 5 if difficulty == 'normal' else 11)))
        self._build_ui()
        self._redraw()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _refresh_road(self):
        """跑道（缺口/坡道）改动后同步刷新：重算高度曲线、缺口列表、自动补齐缺口、重绘。"""
        self.road_elev, self.road_slopes = road_elevation_fn(self.doc.road, self.duration + 2.0)
        self.gaps = [(float(g['t0']), float(g['t1'])) for g in self.doc.road.get('gaps', [])]
        ok, total, bad = gap_covered(self.doc.notes, self.gaps)
        if bad:
            self._auto_fix_gaps(silent=True)
        self.dirty = True
        self._redraw(); self._update_info()

    def _load_wave(self):
        p = os.path.join(self.sdir, 'wave.json')
        if os.path.exists(p):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                pass
        return {'fps': 40.0, 'duration': self.duration, 'peaks': [], 'onsets': []}

    # ---------------- UI ----------------
    def _build_ui(self):
        self.title('谱面工坊 · %s — %s' % (self.meta.get('title', ''), self.difficulty.upper()))
        self.configure(bg=C['bg'])
        center_window(self, 1340, 800, self)

        top = tk.Frame(self, bg=C['bg']); top.pack(fill='x', padx=12, pady=(8, 4))
        tk.Label(top, text='🎼 谱面工坊', font=(font(16)[0], 16, 'bold'), bg=C['bg'], fg=C['text']).pack(side='left')
        self.diff_var = tk.StringVar(value=self.difficulty)
        for d, lbl in [('normal', 'Normal 舒适'), ('hard', 'Hard 挑战')]:
            ttk.Radiobutton(top, text=lbl, value=d, variable=self.diff_var, command=self._switch_diff).pack(side='left', padx=(10, 0))
        tk.Label(top, text='  %s — %s' % (self.meta.get('title', ''), self.meta.get('artist', '')), font=font(10), bg=C['bg'], fg=C['sub']).pack(side='left', padx=8)
        ttk.Button(top, text='💾 保存谱面', style='Accent.TButton', command=self._save).pack(side='right')
        ttk.Button(top, text='关闭', command=self._on_close).pack(side='right', padx=6)
        ttk.Button(top, text='🚀 试听全曲', command=lambda: self._play(0.0, None)).pack(side='right', padx=3)
        ttk.Button(top, text='🛣 跑道编辑(缺口/坡道)', command=self._open_road_dialog).pack(side='right', padx=4)
        self.zoom_lbl = tk.Label(top, text='', font=F_SMALL, bg=C['bg'], fg=C['sub']); self.zoom_lbl.pack(side='right', padx=8)
        # 难度标注 & 目标等级（当前文件属于哪一档难度 + 编辑器标注等级）
        tk.Label(top, text='目标Lv', font=F_TINY, bg=C['bg'], fg=C['sub']).pack(side='right')
        _lo, _hi = (3, 8) if self.difficulty == 'normal' else (9, 15)
        self.target_spin = ttk.Spinbox(top, from_=_lo, to=_hi, width=3, textvariable=self.target_var, font=font(9),
                                       command=self._apply_target_level)
        self.target_spin.pack(side='right', padx=(2, 2))
        self.target_spin.bind('<Return>', lambda e: self._apply_target_level())
        self.target_spin.bind('<FocusOut>', lambda e: self._apply_target_level())
        self.level_lbl = tk.Label(top, text='', font=font(9, True), bg=C['bg'], fg=C['accent2']); self.level_lbl.pack(side='right', padx=4)

        # 工具栏第二行：调色板 + 参数 + 编辑
        bar = tk.Frame(self, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1); bar.pack(fill='x', padx=12, pady=4)
        tk.Label(bar, text='音符：', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left', padx=(8, 2), pady=6)
        self.pal_btns = []
        for i, (kind, lane, label, color) in enumerate(PALETTE):
            b = tk.Button(bar, text=label, font=font(9, True), relief='flat', bg='#f3eee4', fg=C['text'], padx=7, pady=3,
                          command=lambda i=i: self._set_palette(i))
            b.pack(side='left', padx=2, pady=6)
            self.pal_btns.append(b)
        tk.Label(bar, text='  长按时长', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left', padx=(6, 2))
        self.dur_var = tk.StringVar(value='0.80')
        ttk.Spinbox(bar, from_=0.15, to=8.0, increment=0.05, width=5, textvariable=self.dur_var, font=font(9)).pack(side='left')
        tk.Label(bar, text='s', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        ttk.Button(bar, text='↶ 撤销', width=7, command=self._undo).pack(side='left', padx=(10, 2))
        ttk.Button(bar, text='🗑 删除所选', width=10, command=self._del_selected).pack(side='left', padx=2)
        ttk.Button(bar, text='🛠 自动补齐缺口', command=self._auto_fix_gaps).pack(side='left', padx=2)
        ttk.Button(bar, text='🔍－', width=4, command=lambda: self._zoom(0.8)).pack(side='right', padx=2)
        ttk.Button(bar, text='🔍＋', width=4, command=lambda: self._zoom(1.25)).pack(side='right', padx=2)

        # 画布 + 滚动条
        cf = tk.Frame(self, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1); cf.pack(fill='both', expand=True, padx=12, pady=4)
        self.canvas = tk.Canvas(cf, bg='#fbf8f2', highlightthickness=0, height=CANVAS_H, bd=0)
        self.xsb = ttk.Scrollbar(cf, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=self.xsb.set)
        self.canvas.pack(fill='both', expand=True)
        self.xsb.pack(fill='x')
        self.canvas.bind('<Button-1>', self._on_click)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Button-3>', self._on_right_click)
        self.canvas.bind('<MouseWheel>', self._on_wheel)
        self.canvas.bind('<Shift-MouseWheel>', self._on_wheel)
        self.bind('<Delete>', lambda e: self._del_selected())
        self.bind('<BackSpace>', lambda e: self._del_selected())
        self.bind('<Control-z>', lambda e: self._undo())
        self.bind('<space>', lambda e: self._toggle_play())

        # 底部状态 + 选中编辑
        bottom = tk.Frame(self, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1); bottom.pack(fill='x', padx=12, pady=(4, 10))
        self.info_lbl = tk.Label(bottom, text='', font=F_SMALL, bg=C['panel'], fg=C['text'], anchor='w')
        self.info_lbl.pack(side='left', padx=10, pady=7)
        edit_box = tk.Frame(bottom, bg=C['panel']); edit_box.pack(side='right', padx=8)
        tk.Label(edit_box, text='选中[时间s]', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        self.sel_t_var = tk.StringVar(); ttk.Entry(edit_box, textvariable=self.sel_t_var, width=7, font=font(9)).pack(side='left', padx=2)
        tk.Label(edit_box, text='轨道', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        self.sel_lane_var = tk.StringVar(value='8')
        ttk.Combobox(edit_box, textvariable=self.sel_lane_var, values=['7 跳跃轨', '8 地面轨'], width=8, state='readonly', font=font(9)).pack(side='left', padx=2)
        tk.Label(edit_box, text='时长s', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        self.sel_dur_var = tk.StringVar(); ttk.Entry(edit_box, textvariable=self.sel_dur_var, width=5, font=font(9)).pack(side='left', padx=2)
        ttk.Button(edit_box, text='应用修改', width=8, command=self._apply_selected).pack(side='left', padx=4)
        ttk.Button(edit_box, text='◀ 本屏试听', width=10, command=self._play_from_view).pack(side='left', padx=2)
        ttk.Button(edit_box, text='■ 停止', width=6, command=self._stop).pack(side='left', padx=2)

        help_lbl = tk.Label(self, text='操作：选好音符类型后，在轨道上单击添加（自动吸附 1/16 拍）；点击已有音符选中（右键直接删除）；按住拖动可移动；Delete 删除；Ctrl+Z 撤销；滚轮横向滚动；空格播放/停止。'
                                     '下方「跑道」条与轨道同步倾斜：上坡↗/下坡↘/悬崖缺口；点顶部「🛣 跑道编辑」可自由添加/修改缺口（长度、位置）与坡道（走向、坡度）。',
                            font=F_TINY, bg=C['bg'], fg=C['sub'])
        help_lbl.pack(anchor='w', padx=14, pady=(0, 6))
        self._set_palette(1, silent=True)
        self._update_info()
        self.after(40, self._tick_playhead)

    def _set_palette(self, i, silent=False):
        self.palette = PALETTE[i]
        for j, b in enumerate(self.pal_btns):
            col = PALETTE[j][3]
            if j == i:
                b.configure(bg=col, fg='#ffffff')
            else:
                b.configure(bg='#f3eee4', fg=C['text'])

    def _apply_target_level(self):
        try:
            lv = int(float(self.target_var.get()))
        except Exception:
            return
        lo, hi = (3, 8) if self.difficulty == 'normal' else (9, 15)
        lv = max(lo, min(hi, lv))
        self.target_var.set(str(lv))
        self.doc.set_difficulty(self.difficulty, lv)
        self._update_info()

    def _zoom(self, k):
        self.pps = max(45.0, min(320.0, self.pps * k))
        self._redraw()

    def _on_wheel(self, e):
        if e.state & 0x0001:  # shift = zoom
            self._zoom(1.15 if e.delta > 0 else 0.87)
            return
        d = -1 if e.delta > 0 else 1
        self.canvas.xview_scroll(int(d * 3), 'units')

    def _switch_diff(self):
        nd = self.diff_var.get()
        if nd == self.difficulty:
            return
        if self.dirty and not messagebox.askyesno('切换难度', '当前谱面的修改尚未保存，切换将丢失修改，继续吗？', parent=self):
            self.diff_var.set(self.difficulty); return
        self._stop()
        self.difficulty = nd
        self.chart_path = os.path.join(self.sdir, 'chart_%s.bytes' % nd)
        self.doc = CH.ChartDoc(self.chart_path)
        self.orig_snapshot = copy.deepcopy(self.doc.notes)
        self.undo_stack = []; self.dirty = False; self.selected = None
        self.road_elev, self.road_slopes = road_elevation_fn(self.doc.road, self.duration + 2.0)
        self.gaps = [(float(g['t0']), float(g['t1'])) for g in self.doc.road.get('gaps', [])]
        dv = self.doc.road.get('difficulty')
        if dv in ('normal', 'hard') and dv != self.difficulty:
            self.doc.set_difficulty(self.difficulty)
        lo, hi = (3, 8) if self.difficulty == 'normal' else (9, 15)
        try:
            self.target_spin.configure(from_=lo, to=hi)
        except Exception:
            pass
        self.target_var.set(str(self.doc.road.get('target_level', 5 if self.difficulty == 'normal' else 11)))
        self.title('谱面工坊 · %s — %s' % (self.meta.get('title', ''), self.difficulty.upper()))
        self._redraw(); self._update_info()

    # ---------------- 绘制 ----------------
    def _redraw(self):
        cv = self.canvas
        cv.delete('all')
        self.hitboxes = []
        dur = max(self.duration, max([n['t'] + n.get('dur', 0) for n in self.doc.notes] + [0])) + 2.0
        W = LEFT_PAD + int(dur * self.pps) + 80
        cv.configure(scrollregion=(0, 0, W, CANVAS_H))
        # 轨道背景（跟随跑道坡道整体倾斜：上坡↗ / 下坡↘）
        elev = self.road_elev
        step_s = max(0.08, 5.0 / max(1.0, self.pps))
        def _profile_poly(y_a, y_b, fill, x_from=LEFT_PAD, x_to=W, t0=0.0):
            xs = [x_from]; tt = t0
            while tt < t0 + (x_to - x_from) / max(1.0, self.pps):
                tt += step_s
                xs.append(min(x_to, LEFT_PAD + tt * self.pps))
            xs.append(x_to)
            top = [(xx, y_a + elev((xx - LEFT_PAD) / max(1.0, self.pps))) for xx in xs]
            bot = [(xx, y_b + elev((xx - LEFT_PAD) / max(1.0, self.pps))) for xx in reversed(xs)]
            pts = []
            for xx, yy in top + bot:
                pts.extend([xx, yy])
            cv.create_polygon(pts, fill=fill, outline='')
        for lane, (y0, y1) in LANE_ROWS.items():
            col = '#fff4f7' if lane == 7 else '#eef8f7'
            _profile_poly(y0, y1, col)
            cv.create_rectangle(0, y0, LEFT_PAD, y1, fill=col, outline='')
            cv.create_text(10, (y0 + y1) // 2, text=('上轨 7\n跳跃/空中' if lane == 7 else '下轨 8\n地面/下劈'), anchor='w', font=font(9, True),
                           fill=C['accent'] if lane == 7 else C['accent2'])
        _profile_poly(COIN_Y0, COIN_Y0 + COIN_H, '#fff8e2')
        cv.create_rectangle(0, COIN_Y0, LEFT_PAD, COIN_Y0 + COIN_H, fill='#fff8e2', outline='')
        cv.create_text(10, COIN_Y0 + COIN_H // 2, text='黄星\nCoin', anchor='w', font=font(9, True), fill='#b8860b')
        # 轨道分隔线（跟随高度）
        for yy in (ROW_TOP - 6, ROW_TOP + ROW_H, COIN_Y0 - 6, COIN_Y0 + COIN_H):
            pts = []
            tt = 0.0
            while tt <= dur + 0.2:
                pts.extend([LEFT_PAD + tt * self.pps, yy + elev(tt)]); tt += step_s
            if len(pts) >= 4:
                cv.create_line(*pts, fill=C['line'])
        self._draw_road_band(cv, W, dur, elev)
        # 顶部标尺/波形/起音（不随坡道移动）
        cv.create_rectangle(LEFT_PAD, 0, W, ROW_TOP - 8, fill='#f6f1e8', outline='')
        cv.create_rectangle(0, 0, LEFT_PAD, ROW_TOP - 8, fill='#f6f1e8', outline='')
        cv.create_text(10, 42, text='波形\n卡点', anchor='w', font=font(9, True), fill=C['sub'])
        beat = 60.0 / max(1.0, self.bpm)
        # 节拍线（每拍，主拍加粗）
        nb = int(dur / beat) + 2
        for bi in range(nb):
            t = bi * beat
            x = LEFT_PAD + t * self.pps
            if x > W: break
            if bi % 4 == 0:
                cv.create_line(x, 18, x, COIN_Y0 + COIN_H, fill='#d9d0c2', width=1)
                cv.create_text(x + 2, 8, text='%d' % (bi // 4 + 1), anchor='w', font=F_TINY, fill='#a79c8c')
            elif self.pps >= 80:
                cv.create_line(x, 22, x, COIN_Y0 + COIN_H, fill='#eee7db')
        # 每小拍细分（1/4 beat）
        if self.pps >= 150:
            nb2 = nb * 4
            for k in range(nb2):
                x = LEFT_PAD + (k * beat / 4.0) * self.pps
                if x > W: break
                if k % 4 != 0:
                    cv.create_line(x, 28, x, ROW_TOP - 10, fill='#f0eadf')
        # 波形
        peaks = self.wave.get('peaks', []); fps = float(self.wave.get('fps', 40.0) or 40.0)
        if peaks:
            wf_mid = (30 + ROW_TOP - 12) / 2.0
            max_h = (ROW_TOP - 42) / 2.0
            step_px = max(1.0, self.pps / fps)
            pts_top = []; pts_bot = []
            n_peaks = len(peaks)
            x = LEFT_PAD
            # 逐像素列聚合
            wf_end = min(W, LEFT_PAD + int(dur * self.pps))
            px = LEFT_PAD
            while px < wf_end:
                i0 = int(((px - LEFT_PAD) / self.pps) * fps)
                i1 = max(i0 + 1, int(((px + 2 - LEFT_PAD) / self.pps) * fps))
                if i0 >= n_peaks: break
                v = max(peaks[i0:min(n_peaks, i1)]) if i1 > i0 else peaks[i0]
                h = max(1.0, v * max_h)
                pts_top.extend([px, wf_mid - h]); pts_bot.extend([px, wf_mid + h])
                px += 2
            if len(pts_top) >= 4:
                cv.create_line(*(pts_top + pts_bot[::-1]), fill='#bfd8d5', width=1)
                cv.create_line(*pts_top, fill='#8fbfb9', width=1)
        # 起音卡点刻度（黄色/橙色小竖线）
        onsets = self.wave.get('onsets', [])
        if onsets:
            strengths = sorted([o[1] for o in onsets]) or [1.0]
            thr = strengths[int(len(strengths) * 0.35)] if len(strengths) > 4 else 0
            for o in onsets:
                t = o[0]; s = o[1]
                if t < 0 or t > dur or s < thr: continue
                x = LEFT_PAD + t * self.pps
                hh = 6 + min(14, s * (2.0 if s < 2 else 12))
                col = '#f0a020' if s >= thr * 1.25 else '#f4cf7a'
                cv.create_line(x, 22, x, 22 + hh, fill=col, width=1)
        # 缺口区域（跟随跑道高度，浅红阴影 + 悬崖断口 + 长度标注）
        for g0, g1 in self.gaps:
            x0 = LEFT_PAD + g0 * self.pps; x1 = LEFT_PAD + g1 * self.pps
            e0 = elev(g0); e1 = elev(g1)
            pts = [x0, ROW_TOP - 6 + e0, x1, ROW_TOP - 6 + e1, x1, COIN_Y0 + COIN_H + e1, x0, COIN_Y0 + COIN_H + e0]
            cv.create_polygon(pts, fill='#ffdede', outline='#e08a8a', dash=(3, 2), stipple='gray25')
            # 断崖边缘锯齿
            for (xx, ee) in ((x0, e0), (x1, e1)):
                cv.create_line(xx, ROW_TOP - 6 + ee, xx, COIN_Y0 + COIN_H + ee, fill='#c05252', width=2, dash=(5, 3))
            cv.create_text((x0 + x1) / 2, ROW_TOP - 4 + (e0 + e1) / 2, text='⚠ 悬崖缺口 %.2fs' % (g1 - g0), anchor='n', font=font(9, True), fill='#b53939')
        # 坡道标注（上半透明方向标识）
        for s in self.doc.road.get('slopes', []):
            if not isinstance(s, dict):
                continue
            s0, s1 = float(s.get('t0', 0)), float(s.get('t1', 0))
            up = int(s.get('dir', 1)) >= 0
            xm = LEFT_PAD + (s0 + s1) / 2.0 * self.pps
            cv.create_text(xm, ROAD_Y0 - 12, text=('%s 坡度Lv%d' % ('↗上坡' if up else '↘下坡', int(s.get('level', 1)))),
                           font=F_TINY, fill=('#2e7d32' if up else '#d84315'))
        # 音符
        for idx, n in enumerate(self.doc.notes):
            self._draw_note(idx, n)
        # 选中信息
        if self.selected is not None and 0 <= self.selected < len(self.doc.notes):
            n = self.doc.notes[self.selected]
            x = LEFT_PAD + n['t'] * self.pps
            de = elev(n['t'])
            y0 = (LANE_ROWS.get(int(n['lane']), LANE_ROWS[8])[0] if n['kind'] != 'coin' else COIN_Y0) + de
            y1 = (LANE_ROWS.get(int(n['lane']), LANE_ROWS[8])[1] if n['kind'] != 'coin' else COIN_Y0 + COIN_H) + de
            xr = x + 14 + (n.get('dur', 0) * self.pps if n.get('dur') else 0)
            if n['kind'] == 'orb' and n.get('simul'):
                # 双长按：同时高亮上下两条
                for _ln, (ly0, ly1) in LANE_ROWS.items():
                    cv.create_rectangle(x - 12, ly0 + 6 + de, xr, ly1 - 6 + de, outline='#c2185b', width=2, dash=(4, 2))
            else:
                cv.create_rectangle(x - 12, y0 + 6, xr, y1 - 6, outline='#1f1a24', width=2, dash=(4, 2))
        self.zoom_lbl.configure(text='缩放 %.0f%% · 视窗 %.1fs' % (self.pps / 110.0 * 100, 1200.0 / self.pps))

    def _draw_road_band(self, cv, W, dur, elev):
        """底部跑道带：平台实体段/坡道段/悬崖缺口一目了然（与上方谱面轨道同高同步）。"""
        cv.create_rectangle(0, ROAD_Y0, W, ROAD_Y0 + ROAD_H, fill='#f2ece1', outline='')
        cv.create_line(0, ROAD_Y0, W, ROAD_Y0, fill=C['line'])
        cv.create_rectangle(0, ROAD_Y0, LEFT_PAD, ROAD_Y0 + ROAD_H, fill='#ede6d8', outline='')
        cv.create_text(10, ROAD_MID, text='跑道\n平台', anchor='w', font=font(9, True), fill='#6d5b4a')
        gaps = self.gaps
        slopes = self.doc.road.get('slopes', [])

        def in_gap(t):
            return any(g0 - 1e-6 <= t <= g1 + 1e-6 for g0, g1 in gaps)

        def style_at(t):
            for s in slopes:
                if isinstance(s, dict) and float(s.get('t0', 0)) <= t <= float(s.get('t1', 0)):
                    up = int(s.get('dir', 1)) >= 0
                    lv = int(s.get('level', 1))
                    return ('#7cb342' if up else '#ef8a62') if lv == 1 else ('#4c9a2a' if up else '#e64a19')
            return '#a1887f'

        thick = 11
        step_px = 4
        px = LEFT_PAD
        x_end = LEFT_PAD + int(dur * self.pps) + 20
        prev = None
        while px < x_end:
            t = (px - LEFT_PAD) / max(1.0, self.pps)
            ey = ROAD_MID + elev(t)
            if in_gap(t):
                # 悬崖缺口：断开平台，画虚线坑底 + 裂纹
                cv.create_line(px, ey, px + step_px, ey + elev(t + step_px / self.pps) - elev(t), fill='#d9b8b8', dash=(2, 3))
                prev = None
            else:
                col = style_at(t)
                ey2 = ROAD_MID + elev(t + step_px / max(1.0, self.pps))
                pts = [px, ey - thick, px + step_px, ey2 - thick, px + step_px, ey2 + thick, px, ey + thick]
                cv.create_polygon(pts, fill=col, outline=col)
                prev = (px, ey)
            px += step_px
        # 缺口两端的断崖竖壁 + 文字
        for g0, g1 in gaps:
            for tt, side in ((g0, 0), (g1, 1)):
                xx = LEFT_PAD + tt * self.pps
                yy = ROAD_MID + elev(tt)
                cv.create_line(xx, yy - 22, xx, yy + 22, fill='#b53939', width=2)
            xm = LEFT_PAD + (g0 + g1) / 2.0 * self.pps
            ym = ROAD_MID + elev((g0 + g1) / 2.0)
            cv.create_text(xm, ym + 20, text='缺口 %.2fs' % (g1 - g0), font=F_TINY, fill='#b53939')
        # 坡道方向箭头
        for s in slopes:
            if not isinstance(s, dict):
                continue
            s0, s1 = float(s.get('t0', 0)), float(s.get('t1', 0))
            up = int(s.get('dir', 1)) >= 0
            x0 = LEFT_PAD + s0 * self.pps; x1 = LEFT_PAD + s1 * self.pps
            y0 = ROAD_MID + elev(s0); y1 = ROAD_MID + elev(s1)
            cv.create_line(x0 + 4, y0 - 16, x1 - 4, y1 - 16, fill=('#2e7d32' if up else '#d84315'), width=2, arrow='last')
        cv.create_text(W - 8, ROAD_Y0 + 8, text='跑道视图：绿色↗上坡 / 橙红↘下坡 / 断口=悬崖缺口（可点顶部「跑道编辑」修改）',
                       anchor='ne', font=F_TINY, fill=C['sub'])

    def _draw_note(self, idx, n):
        cv = self.canvas
        t = n['t']; k = n['kind']; lane = int(n['lane'])
        x = LEFT_PAD + t * self.pps
        de = self.road_elev(t) if hasattr(self, 'road_elev') else 0.0
        sel = (self.selected == idx)
        if k == 'coin':
            y = COIN_Y0 + COIN_H / 2 + de
            col = C['gold']
            r1 = 10; r2 = 4.2
            pts = []
            for i in range(10):
                ang = -math.pi / 2 + i * math.pi / 5
                rad = r1 if i % 2 == 0 else r2
                pts.extend([x + rad * math.cos(ang), y + rad * math.sin(ang)])
            iid = cv.create_polygon(pts, fill=col, outline='#9b6a0a' if sel else '', width=2)
            self.hitboxes.append((idx, x - 11, x + 11, COIN_Y0 + de, COIN_Y0 + COIN_H + de))
            return
        y0, y1 = LANE_ROWS.get(lane, LANE_ROWS[8])
        y0 += de; y1 += de
        base_col = C['accent'] if lane == 7 else C['accent2']
        hh = y1 - y0
        if k == 'crystal':
            cx = x; cy = (y0 + y1) / 2
            w = 11; h = 22
            pts = [cx, cy - h, cx + w, cy - 4, cx + w, cy + 4, cx, cy + h, cx - w, cy + 4, cx - w, cy - 4]
            cv.create_polygon(pts, fill=base_col, outline='#1f1a24' if sel else '#ffffff', width=2 if sel else 1)
            if n.get('chord'):
                # 双押连线标记
                cv.create_line(cx, cy - h - 2, cx, cy - h - 8, fill='#8b5cf6', width=3)
            self.hitboxes.append((idx, x - 13, x + 13, y0 + 10, y1 - 10))
        elif k == 'orb':
            dur = max(0.05, float(n.get('dur', 0.5)))
            w = max(10.0, dur * self.pps)
            cv.create_rectangle(x, y0 + 28, x + w, y1 - 28, fill='#ffffff', outline=base_col, width=2)
            cv.create_rectangle(x, y0 + 32, x + w, y1 - 32, fill=base_col, outline='')
            cv.create_oval(x - 11, y0 + 22, x + 11, y1 - 22, fill=base_col, outline='#ffffff', width=2)
            cv.create_oval(x + w - 8, (y0 + y1) / 2 - 8, x + w + 8, (y0 + y1) / 2 + 8, fill='#ffffff', outline=base_col, width=2)
            if n.get('simul'):
                # 双长按标记：紫红描边 + 对侧轨虚影提示
                cv.create_rectangle(x - 4, y0 + 18, x + w + 4, y1 - 18, outline='#c2185b', width=2)
                opp_y0, opp_y1 = LANE_ROWS[8 if lane == 7 else 7]
                opp_y0 += de; opp_y1 += de
                cv.create_rectangle(x + 2, opp_y0 + 30, x + w - 2, opp_y1 - 30, outline='#c2185b', width=1, dash=(5, 3))
                cv.create_text(x + w / 2, opp_y0 + 14, text='双长按', font=F_TINY, fill='#c2185b')
            if sel:
                cv.create_rectangle(x - 13, y0 + 18, x + w + 4, y1 - 18, outline='#1f1a24', width=2, dash=(4, 2))
            self.hitboxes.append((idx, x - 12, x + w + 4, y0 + 16, y1 - 16))
        elif k == 'multihit':
            dur = max(0.2, float(n.get('dur', 0.6)))
            w = max(16.0, dur * self.pps)
            col = '#6d5bd0'
            cv.create_rectangle(x, y0 + 34, x + w, y1 - 34, fill=col, outline='#3d2f8a', width=2)
            step = 8
            xx = x + 4
            while xx < x + w - 2:
                cv.create_line(xx, y0 + 36, xx, y1 - 36, fill='#b3a8ff', width=1)
                xx += step
            cv.create_oval(x - 8, (y0 + y1) / 2 - 8, x + 8, (y0 + y1) / 2 + 8, fill='#ffffff', outline=col, width=2)
            self.hitboxes.append((idx, x - 10, x + w + 2, y0 + 26, y1 - 26))

    # ---------------- 信息 ----------------
    def _update_info(self):
        st = self.doc.stats()
        ok, total, bad = gap_covered(self.doc.notes, self.gaps)
        try:
            lv = CH.calc_level(dict(st, bpm=self.bpm, duration=self.duration), self.difficulty)
        except Exception:
            lv = 0
        lo, hi = (3, 8) if self.difficulty == 'normal' else (9, 15)
        try:
            self.level_lbl.configure(text='Lv.%d · %s(%d-%d)' % (lv, self.difficulty.capitalize(), lo, hi))
        except Exception:
            pass
        txt = 'Lv.%d · 音符 %d · 长按 %d(地%d/跳%d) · 双长按 %d · 双押 %d · 连打 %d · 黄星 %d · 缺口 %d/%d · 坡道 %d' % (
            lv, st['note_heads'], st['holds'], st.get('ground_holds', 0), st.get('jump_holds', 0), st.get('double_holds', 0),
            st['chords'], st.get('multihits', 0), st['coins'], ok, total, st.get('slopes', 0))
        if bad:
            txt += '  ⚠ 未覆盖缺口: %s' % bad
        if self.dirty:
            txt += '  ● 未保存'
        self.info_lbl.configure(text=txt, fg=(C['warn'] if bad else C['text']))

    def _sync_sel_entries(self):
        if self.selected is None or self.selected >= len(self.doc.notes):
            self.sel_t_var.set(''); self.sel_dur_var.set('')
            return
        n = self.doc.notes[self.selected]
        self.sel_t_var.set('%.3f' % n['t'])
        self.sel_lane_var.set('7 跳跃轨' if int(n['lane']) == 7 else '8 地面轨')
        self.sel_dur_var.set('%.3f' % n.get('dur', 0.0))

    # ---------------- 编辑操作 ----------------
    def _snapshot(self):
        self.undo_stack.append(copy.deepcopy(self.doc.notes))
        if len(self.undo_stack) > 50:
            self.undo_stack.pop(0)

    def _undo(self):
        if not self.undo_stack:
            return
        self.doc.notes = self.undo_stack.pop()
        self.dirty = True
        self.selected = None
        self._redraw(); self._update_info()

    def _snap_t(self, t):
        beat = 60.0 / max(1.0, self.bpm)
        step = beat / 4.0
        return max(0.0, round(t / step) * step)

    def _on_click(self, e):
        cx = self.canvas.canvasx(e.x); cy = self.canvas.canvasy(e.y)
        # 命中已有音符
        best = None
        for (idx, x0, x1, y0, y1) in reversed(self.hitboxes):
            if x0 - 3 <= cx <= x1 + 3 and y0 <= cy <= y1:
                best = idx; break
        if best is not None:
            # 双押同时选中（成对）
            self.selected = best
            group = [best]
            if self.doc.notes[best].get('chord'):
                t = self.doc.notes[best]['t']
                group = [j for j, n in enumerate(self.doc.notes) if n.get('chord') and abs(n['t'] - t) < 1e-4]
                if group:
                    self.selected = group[0]
            self._drag = {'group': group, 'x0': cx, 't0': self.doc.notes[group[0]]['t'], 'moved': False, 'cx': cx}
            self._redraw(); self._sync_sel_entries(); return
        # 空白处添加（按跑道高度换算后再判断落在哪条轨）
        if cx < LEFT_PAD:
            self.selected = None; self._redraw(); return
        t_est = max(0.0, (cx - LEFT_PAD) / self.pps)
        cy2 = cy - (self.road_elev(t_est) if hasattr(self, 'road_elev') else 0.0)
        if cy2 < ROW_TOP - 6 or cy2 > COIN_Y0 + COIN_H:
            self.selected = None; self._redraw(); return
        t = self._snap_t(t_est)
        kind, pal_lane, label, color = self.palette
        if cy2 >= COIN_Y0:
            lane = 8
            if kind != 'coin':
                return
        elif cy2 >= LANE_ROWS[8][0]:
            lane = 8
        else:
            lane = 7
        if kind in ('chord', 'doublehold'):
            lane = 8
        elif kind == 'orb' and pal_lane == 7 and lane == 8:
            lane = 8
        elif kind == 'coin':
            lane = 8
        dur = 0.0
        try:
            dur = float(self.dur_var.get())
        except Exception:
            dur = 0.8
        self._snapshot()
        n_before = len(self.doc.notes)
        self.doc.add_note(kind, t, lane, dur if kind in ('orb', 'multihit', 'doublehold') else 0.0)
        self.dirty = True
        self.selected = n_before
        self._redraw(); self._update_info(); self._sync_sel_entries()

    def _on_drag(self, e):
        d = self._drag
        if not d:
            return
        cx = self.canvas.canvasx(e.x)
        dx = cx - d['x0']
        if not d['moved'] and abs(dx) < 4:
            return
        if not d['moved']:
            self._snapshot()
            d['moved'] = True
        new_t = self._snap_t(d['t0'] + dx / self.pps)
        d['cx'] = cx
        for j in d['group']:
            if 0 <= j < len(self.doc.notes):
                self.doc.notes[j]['t'] = round(new_t, 4)
        self.dirty = True
        self._redraw()

    def _on_release(self, e):
        d = self._drag
        self._drag = None
        if d and d.get('moved'):
            self._update_info(); self._sync_sel_entries()

    def _on_right_click(self, e):
        cx = self.canvas.canvasx(e.x); cy = self.canvas.canvasy(e.y)
        for (idx, x0, x1, y0, y1) in reversed(self.hitboxes):
            if x0 - 3 <= cx <= x1 + 3 and y0 <= cy <= y1:
                self._delete_index(idx); return

    def _delete_index(self, idx):
        if idx is None or idx >= len(self.doc.notes): return
        self._snapshot()
        n = self.doc.notes[idx]
        if n.get('chord'):
            t = n['t']
            self.doc.notes = [m for m in self.doc.notes if not (m.get('chord') and abs(m['t'] - t) < 1e-4)]
        else:
            self.doc.notes.pop(idx)
        self.selected = None; self.dirty = True
        self._redraw(); self._update_info(); self._sync_sel_entries()

    def _del_selected(self):
        self._delete_index(self.selected)

    def _apply_selected(self):
        if self.selected is None or self.selected >= len(self.doc.notes):
            return
        n = self.doc.notes[self.selected]
        try:
            t = max(0.0, float(self.sel_t_var.get()))
            lane = 7 if self.sel_lane_var.get().startswith('7') else 8
            dur = max(0.0, float(self.sel_dur_var.get() or 0))
        except Exception:
            messagebox.showwarning('输入有误', '时间/时长请输入数字', parent=self); return
        self._snapshot()
        if n.get('chord'):
            old_t = n['t']
            for m in self.doc.notes:
                if m.get('chord') and abs(m['t'] - old_t) < 1e-4:
                    m['t'] = round(t, 4)
        else:
            n['t'] = round(t, 4)
            if n['kind'] in ('crystal', 'orb', 'coin', 'multihit'):
                n['lane'] = lane
            if n['kind'] in ('orb', 'multihit'):
                n['dur'] = round(max(0.15, dur), 4)
        self.dirty = True
        self._redraw(); self._update_info(); self._sync_sel_entries()

    def _auto_fix_gaps(self, silent=False):
        ok, total, bad = gap_covered(self.doc.notes, self.gaps)
        if not bad:
            if not silent:
                messagebox.showinfo('缺口检查', '所有 %d 个缺口都已有跳跃音符/跳跃长按/地面长按覆盖 ✓' % total, parent=self); return
            return
        self._snapshot()
        fixed = 0
        for g0, g1 in self.gaps:
            o, _, b = gap_covered(self.doc.notes, [(g0, g1)])
            if o:
                continue
            L = g1 - g0
            if L > 0.60:
                # 删除/改造会干扰的地面长按，确保跳跃长按覆盖整个缺口
                cand = [n for n in self.doc.notes if n['lane'] == 7 and abs(n['t'] - g0) <= 0.12]
                if cand:
                    n = cand[0]; n['kind'] = 'orb'; n['chord'] = False; n['t'] = round(g0, 4); n['dur'] = round(L + 0.12, 4)
                else:
                    self.doc.add_note('orb', g0, 7, L + 0.12)
                # 缺口内部紧贴起跳点的其它音符清掉避免冲突，其余保留（可做下方地面单击）
                self.doc.notes = [n for n in self.doc.notes if not (g0 - 0.01 <= n['t'] < g0 + 0.10 and n['lane'] == 7 and n['kind'] != 'orb')]
            else:
                mid = (g0 + g1) / 2.0
                inside = [n for n in self.doc.notes if g0 <= n['t'] < g1]
                cand = [n for n in inside if n['kind'] in ('crystal', 'orb')]
                if cand:
                    n = min(cand, key=lambda q: abs(q['t'] - mid))
                    if n['kind'] == 'orb':
                        n['kind'] = 'crystal'; n['dur'] = 0.0
                    n['lane'] = 7; n['chord'] = False
                else:
                    self.doc.add_note('crystal', mid, 7)
            fixed += 1
        self.dirty = True
        self._redraw(); self._update_info()
        ok2, total2, bad2 = gap_covered(self.doc.notes, self.gaps)
        if not silent:
            messagebox.showinfo('缺口补齐完成', '已修补 %d 个缺口，当前覆盖 %d/%d%s' % (fixed, ok2, total2, ('，剩余：%s' % bad2) if bad2 else ' ✓\n（长缺口用跳跃长按跨过；也可改放地面长按、双押或跳跃单击）'), parent=self)

    # ---------------- 跑道编辑（缺口/坡道与谱面轨道融合） ----------------
    def _open_road_dialog(self):
        win = tk.Toplevel(self)
        win.title('🛣 跑道编辑 · %s — %s' % (self.meta.get('title', ''), self.difficulty.upper()))
        win.configure(bg=C['panel']); center_window(win, 760, 680, self)
        win.transient(self); win.grab_set()
        tk.Label(win, text='🛣 跑道编辑（缺口 / 坡道）', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=14, pady=(10, 2))
        tk.Label(win, text='跑道与谱面已联动：改动会立即写入谱面骨架并重绘轨道。'
                           '缺口=原生悬崖（长按跳跃/地面长按整段跨过，或缺口内放跳跃单击/双押）；'
                           '坡道=原生角度预设（上坡↗谱面音符斜向上编排，下坡↘回落）。正常/困难难度规则：Normal 3~8 级、Hard 9~15 级。',
                 font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=720, justify='left').pack(anchor='w', padx=14, pady=(0, 4))
        body = tk.Frame(win, bg=C['panel']); body.pack(fill='both', expand=True, padx=14, pady=4)

        # ── 缺口 ──
        gf = tk.LabelFrame(body, text=' 悬崖缺口（地面断裂） ', font=font(10, True), bg=C['panel'], fg=C['text'], padx=8, pady=6)
        gf.pack(fill='x', pady=(0, 8))
        gl = tk.Listbox(gf, height=6, font=font(9), activestyle='none')
        gl.pack(side='left', fill='both', expand=True)
        gr = tk.Frame(gf, bg=C['panel']); gr.pack(side='left', fill='y', padx=(8, 0))
        tk.Label(gr, text='起点s', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=0, column=0, sticky='w')
        g0v = tk.StringVar(); g1v = tk.StringVar()
        ttk.Entry(gr, textvariable=g0v, width=8, font=font(9)).grid(row=0, column=1, pady=2)
        tk.Label(gr, text='终点s', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=1, column=0, sticky='w')
        ttk.Entry(gr, textvariable=g1v, width=8, font=font(9)).grid(row=1, column=1, pady=2)
        gbtns = tk.Frame(gr, bg=C['panel']); gbtns.grid(row=2, column=0, columnspan=2, pady=(4, 0))
        def _load_gap(ev=None):
            sel = gl.curselection()
            if not sel: return
            g = self.doc.road.get('gaps', [])[sel[0]]
            g0v.set('%.3f' % float(g['t0'])); g1v.set('%.3f' % float(g['t1']))
            self._bring_into_view(float(g['t0']))
        gl.bind('<<ListboxSelect>>', _load_gap)
        def add_gap():
            try:
                a = float(g0v.get()); b = float(g1v.get())
            except Exception:
                messagebox.showwarning('输入有误', '缺口起点/终点请输入秒数', parent=win); return
            if b <= a:
                messagebox.showwarning('输入有误', '缺口终点必须大于起点', parent=win); return
            if b - a > 1.6:
                if not messagebox.askyesno('缺口较长', '缺口 %.2f 秒偏长（最长建议 1.2 秒左右，长按需覆盖全程），仍要添加吗？' % (b - a), parent=win):
                    return
            self.doc.add_gap(a, b); self._refresh_road(); refresh_gaps()
        def upd_gap():
            sel = gl.curselection()
            if not sel:
                messagebox.showinfo('未选中', '请先在列表里选中要修改的缺口', parent=win); return
            try:
                a = float(g0v.get()); b = float(g1v.get())
            except Exception:
                messagebox.showwarning('输入有误', '请输入秒数', parent=win); return
            if b <= a + 0.1:
                messagebox.showwarning('输入有误', '终点必须大于起点', parent=win); return
            self.doc.update_gap(sel[0], a, b); self._refresh_road(); refresh_gaps()
        def del_gap():
            sel = gl.curselection()
            if not sel:
                messagebox.showinfo('未选中', '请先选中要删除的缺口', parent=win); return
            self.doc.remove_gap(sel[0]); self._refresh_road(); refresh_gaps()
        ttk.Button(gbtns, text='＋添加/放在当前视窗', command=add_gap).pack(side='top', fill='x', pady=1)
        ttk.Button(gbtns, text='✔ 修改选中', command=upd_gap).pack(side='top', fill='x', pady=1)
        ttk.Button(gbtns, text='🗑 删除选中', command=del_gap).pack(side='top', fill='x', pady=1)

        # ── 坡道 ──
        sf = tk.LabelFrame(body, text=' 坡道（上坡↗ / 下坡↘） ', font=font(10, True), bg=C['panel'], fg=C['text'], padx=8, pady=6)
        sf.pack(fill='x', pady=(0, 8))
        slb = tk.Listbox(sf, height=6, font=font(9), activestyle='none')
        slb.pack(side='left', fill='both', expand=True)
        sr = tk.Frame(sf, bg=C['panel']); sr.pack(side='left', fill='y', padx=(8, 0))
        tk.Label(sr, text='起点s', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=0, column=0, sticky='w')
        s0v = tk.StringVar(); s1v = tk.StringVar()
        ttk.Entry(sr, textvariable=s0v, width=8, font=font(9)).grid(row=0, column=1, pady=2)
        tk.Label(sr, text='终点s', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=1, column=0, sticky='w')
        ttk.Entry(sr, textvariable=s1v, width=8, font=font(9)).grid(row=1, column=1, pady=2)
        tk.Label(sr, text='方向', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=2, column=0, sticky='w')
        sdir = tk.StringVar(value='上坡 ↗')
        ttk.Combobox(sr, textvariable=sdir, values=['上坡 ↗', '下坡 ↘'], width=8, state='readonly', font=font(9)).grid(row=2, column=1, pady=2)
        tk.Label(sr, text='坡度', font=F_TINY, bg=C['panel'], fg=C['sub']).grid(row=3, column=0, sticky='w')
        slv = tk.StringVar(value='Lv1 缓坡')
        ttk.Combobox(sr, textvariable=slv, values=['Lv1 缓坡', 'Lv2 陡坡'], width=8, state='readonly', font=font(9)).grid(row=3, column=1, pady=2)
        sbtns = tk.Frame(sr, bg=C['panel']); sbtns.grid(row=4, column=0, columnspan=2, pady=(4, 0))
        def _load_slope(ev=None):
            sel = slb.curselection()
            if not sel: return
            s = self.doc.road.get('slopes', [])[sel[0]]
            s0v.set('%.3f' % float(s['t0'])); s1v.set('%.3f' % float(s['t1']))
            sdir.set('上坡 ↗' if int(s.get('dir', 1)) >= 0 else '下坡 ↘')
            slv.set('Lv1 缓坡' if int(s.get('level', 1)) <= 1 else 'Lv2 陡坡')
            self._bring_into_view(float(s['t0']))
        slb.bind('<<ListboxSelect>>', _load_slope)
        def add_slope():
            try:
                a = float(s0v.get()); b = float(s1v.get())
            except Exception:
                messagebox.showwarning('输入有误', '坡道起点/终点请输入秒数', parent=win); return
            if b - a < 1.0:
                messagebox.showwarning('输入有误', '坡道至少 1 秒', parent=win); return
            d = 1 if sdir.get().startswith('上坡') else -1
            lv = 2 if slv.get().startswith('Lv2') else 1
            self.doc.add_slope(a, b, d, lv); self._refresh_road(); refresh_slopes()
        def upd_slope():
            sel = slb.curselection()
            if not sel:
                messagebox.showinfo('未选中', '请先选中要修改的坡道', parent=win); return
            try:
                a = float(s0v.get()); b = float(s1v.get())
            except Exception:
                messagebox.showwarning('输入有误', '请输入秒数', parent=win); return
            if b - a < 1.0:
                messagebox.showwarning('输入有误', '坡道至少 1 秒', parent=win); return
            d = 1 if sdir.get().startswith('上坡') else -1
            lv = 2 if slv.get().startswith('Lv2') else 1
            self.doc.update_slope(sel[0], a, b, d, lv); self._refresh_road(); refresh_slopes()
        def del_slope():
            sel = slb.curselection()
            if not sel:
                messagebox.showinfo('未选中', '请先选中要删除的坡道', parent=win); return
            self.doc.remove_slope(sel[0]); self._refresh_road(); refresh_slopes()
        ttk.Button(sbtns, text='＋添加/放在当前视窗', command=add_slope).pack(side='top', fill='x', pady=1)
        ttk.Button(sbtns, text='✔ 修改选中', command=upd_slope).pack(side='top', fill='x', pady=1)
        ttk.Button(sbtns, text='🗑 删除选中', command=del_slope).pack(side='top', fill='x', pady=1)

        hint = tk.Label(win, text='提示：缺口内若还没有跳跃音符/长按覆盖，保存前编辑器会自动补齐；坡道段生成的音符天然按上行/下行编排，'
                                  '手动改谱时也可参考下方跑道倾斜方向编排。关闭此窗口后点主窗口「💾 保存谱面」生效。',
                        font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=720, justify='left')
        hint.pack(anchor='w', padx=14, pady=(0, 4))
        ttk.Button(win, text='✅ 完成', style='Accent.TButton', command=lambda: (self._redraw(), self._update_info(), win.destroy())).pack(pady=8)

        def refresh_gaps():
            gl.delete(0, 'end')
            for i, g in enumerate(self.doc.road.get('gaps', [])):
                gl.insert('end', '缺口 %d：%.3fs ~ %.3fs（长 %.2fs）' % (i + 1, float(g['t0']), float(g['t1']), float(g['t1']) - float(g['t0'])))
        def refresh_slopes():
            slb.delete(0, 'end')
            for i, s in enumerate(self.doc.road.get('slopes', [])):
                slb.insert('end', '坡道 %d：%s 坡度Lv%d  %.3fs ~ %.3fs（长 %.1fs）' % (
                    i + 1, '上坡↗' if int(s.get('dir', 1)) >= 0 else '下坡↘', int(s.get('level', 1)),
                    float(s['t0']), float(s['t1']), float(s['t1']) - float(s['t0'])))
        refresh_gaps(); refresh_slopes()
        # 预填：当前视窗中心时间
        try:
            cx0 = self.canvas.canvasx(0); cw = self.canvas.winfo_width()
            tc = max(1.0, ((cx0 + cw * 0.5) - LEFT_PAD) / max(1.0, self.pps))
            g0v.set('%.3f' % self._snap_t(tc)); g1v.set('%.3f' % (self._snap_t(tc) + 0.40))
            s0v.set('%.3f' % self._snap_t(tc)); s1v.set('%.3f' % (self._snap_t(tc) + 8.0))
        except Exception:
            pass

    # ---------------- 播放 ----------------
    def _stop(self):
        self.playing = False
        self.play_playhead = None
        if winsound:
            try: winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception: pass

    def _toggle_play(self):
        if self.playing: self._stop()
        else: self._play_from_view()

    def _play(self, t_start, max_dur=None):
        self._stop()
        if not winsound:
            messagebox.showinfo('提示', '当前系统不支持试听', parent=self); return
        if not os.path.exists(self.audio_path):
            messagebox.showwarning('缺少音频', '找不到 audio.wav，无法试听', parent=self); return
        try:
            if max_dur is None and t_start <= 0.01:
                winsound.PlaySound(self.audio_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                path_used = self.audio_path
            else:
                td = tempfile.gettempdir()
                tmp = os.path.join(td, 'nsw_edit_preview_%d.wav' % int(time.time() * 1000))
                cmd = [P.FFMPEG, '-y', '-loglevel', 'error', '-ss', '%.3f' % max(0.0, t_start), '-i', self.audio_path]
                if max_dur:
                    cmd += ['-t', '%.2f' % max_dur]
                cmd += ['-ac', '2', '-ar', '44100', tmp]
                subprocess.run(cmd, creationflags=0x08000000 if os.name == 'nt' else 0)
                winsound.PlaySound(tmp, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                self._play_tmp = tmp
                path_used = tmp
            self.playing = True
            self.play_offset = t_start if path_used != self.audio_path else 0.0
            self.play_end = (t_start + max_dur) if max_dur else self.duration
            self.play_start_mono = time.monotonic()
            self.play_playhead = self.canvas.create_line(0, 16, 0, COIN_Y0 + COIN_H, fill='#d94848', width=2, tags='playhead')
            self._bring_into_view(self.play_offset)
        except Exception as ex:
            messagebox.showerror('试听失败', str(ex), parent=self)

    def _play_from_view(self):
        x0 = self.canvas.canvasx(0)
        t_start = max(0.0, (x0 - LEFT_PAD) / self.pps)
        x1 = self.canvas.canvasx(self.canvas.winfo_width())
        dur = max(4.0, (x1 - x0) / self.pps)
        dur = min(dur, max(4.0, self.duration - t_start), 20.0)
        self._play(t_start, dur)

    def _bring_into_view(self, t):
        W = max(1, self.canvas.bbox('all')[2] if self.canvas.bbox('all') else 1)
        x = LEFT_PAD + t * self.pps
        vw = self.canvas.winfo_width()
        left = self.canvas.canvasx(0)
        if x < left + 80 or x > left + vw - 160:
            self.canvas.xview_moveto(max(0.0, (x - 160) / float(W)))

    def _tick_playhead(self):
        try:
            if self.playing:
                t = self.play_offset + (time.monotonic() - self.play_start_mono)
                if t > self.play_end + 0.4:
                    self._stop()
                else:
                    x = LEFT_PAD + t * self.pps
                    if self.play_playhead:
                        self.canvas.coords(self.play_playhead, x, 16, x, COIN_Y0 + COIN_H)
                    self._bring_into_view(t)
            self.after(40, self._tick_playhead)
        except Exception:
            pass

    # ---------------- 保存/关闭 ----------------
    def _save(self):
        self._stop()
        self.doc.notes.sort(key=lambda n: (n['t'], n['lane'], n['kind']))
        try:
            self.doc.set_difficulty(self.difficulty, int(self.target_var.get() or (5 if self.difficulty == 'normal' else 11)))
            self.doc.apply_road_to_skeleton()
            raw = self.doc.to_bytes()
        except Exception as e:
            messagebox.showerror('保存失败', '谱面序列化失败：%s' % e, parent=self); return
        ok, total, bad = gap_covered(self.doc.notes, self.gaps)
        if bad:
            if messagebox.askyesno('缺口还没补齐', '还有 %d 个缺口没有跳跃音符/跳跃长按/地面长按覆盖：%s\n\n是否先自动补齐再保存？' % (len(bad), bad), parent=self):
                self._auto_fix_gaps()
                ok, total, bad = gap_covered(self.doc.notes, self.gaps)
                if bad:
                    messagebox.showwarning('仍有缺口', '仍有缺口未覆盖，请手动添加跳跃音符。', parent=self); return
                try:
                    self.doc.apply_road_to_skeleton()
                    raw = self.doc.to_bytes()
                except Exception as e:
                    messagebox.showerror('保存失败', str(e), parent=self); return
        try:
            self.doc.save(self.chart_path)
        except Exception as e:
            messagebox.showerror('保存失败', '写入谱面/跑道文件失败：%s' % e, parent=self); return
        self.dirty = False
        self.orig_snapshot = copy.deepcopy(self.doc.notes)
        ins = CH.inspect_chart(self.chart_path)
        try:
            PL.refresh_song_stats(self.song_id)
        except Exception:
            pass
        self.meta = LIB.load_meta(self.song_id) or self.meta
        self._update_info()
        if self.on_saved:
            try: self.on_saved(self.meta)
            except Exception: pass
        try:
            lv_now = CH.calc_level(dict(self.doc.stats(), bpm=self.bpm, duration=self.duration), self.difficulty)
        except Exception:
            lv_now = 0
        messagebox.showinfo('已保存', '谱面与跑道已保存（chart_%s.bytes + 同名 .road.json，%d 字节）\n标注难度：%s · 当前 Lv.%d（目标 Lv.%s）\n'
                                     '音符头：%d · 长按：%d（地面 %d / 跳跃 %d）· 双长按：%d · 双押：%d · 连打：%d · 黄星：%d\n'
                                     '跑道：缺口 %d 个（覆盖 %d/%d）· 坡道 %d 段' % (
            self.difficulty, len(raw), self.difficulty.capitalize(), lv_now, self.target_var.get(),
            ins['note_heads'], ins['holds'], ins.get('ground_holds', 0), ins.get('jump_holds', 0), ins.get('double_holds', 0),
            ins['chords'], ins.get('multihits', 0), ins['coins'], ins['gaps'], ins['gaps_ok'], ins['gaps'], ins.get('slopes', 0)), parent=self)

    def _on_close(self):
        if self.dirty:
            r = messagebox.askyesnocancel('保存修改', '谱面有未保存的修改，是否保存后关闭？', parent=self)
            if r is None:
                return
            if r:
                self._save()
                if self.dirty:
                    return
        self._stop()
        self.destroy()