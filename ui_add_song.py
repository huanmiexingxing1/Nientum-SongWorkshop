# -*- coding: utf-8 -*-
"""添加歌曲向导：信息/封面 → 裁剪（全曲或一段）→ 场景（官方/自动风格/自制）→ 生成双难度谱面并自动装入游戏"""
import os, sys, json, time, shutil, tempfile, subprocess, copy
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image
from core import pipeline as PL, audio_meta as AM, scene as SM, chart as CH, library as LIB, paths as P, deploy as DP
from ui_common import C, font, F_H2, F_SMALL, F_TINY, center_window, load_pix, photo_from_pil, clear_photo_cache, TaskRunner, scroll_frame
from ui_scene_builder import SceneBuilder

try:
    import winsound
except Exception:
    winsound = None

STEPS = ['① 歌曲信息', '② 裁剪长度', '③ 场景选择', '④ 生成并装入']


class AddSongWizard(tk.Toplevel):
    def __init__(self, parent, src_path, on_done=None):
        super().__init__(parent)
        self.parent = parent
        self.src_path = src_path
        self.on_done = on_done
        self.title('添加歌曲 · ' + os.path.basename(src_path))
        self.configure(bg=C['bg'])
        # 适配较小屏幕：高度不超过可用屏幕高度，保证底部按钮始终在屏幕内
        w = min(980, max(760, self.winfo_screenwidth() - 80))
        h = min(760, max(600, self.winfo_screenheight() - 110))
        center_window(self, w, h, parent)
        self.transient(parent); self.grab_set()
        self.info = None
        self.tmpdir = os.path.join(P.RUNTIME_DIR, '_wizard_tmp')
        if os.path.isdir(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        os.makedirs(self.tmpdir, exist_ok=True)
        self.crop_wav = os.path.join(self.tmpdir, 'full.wav')
        self.wave = None
        self.crop_mode = tk.StringVar(value='full')
        self.start_var = tk.DoubleVar(value=0.0); self.end_var = tk.DoubleVar(value=0.0)
        self.crop_ready = False
        self._crop_job = None
        self.playing_preview = False
        self._preview_tmp = None
        self.scene_mode = tk.StringVar(value='auto')
        self.auto_result = None
        self.auto_preset = None
        self.user_cfg = None
        self.selected_official = 1
        self.selected_preset = 'ocean_flower'
        self.cover_path = None
        self.step = 0
        self.busy = False
        self._build_shell()
        self._show_step(0)
        self.tr = TaskRunner(self)
        self.tr.on_error = self._preview_failed
        self.tr.on_done = self._preview_done
        self._start_preview()

    # ---------- 壳 ----------
    def _build_shell(self):
        top = tk.Frame(self, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        top.pack(fill='x')
        tk.Label(top, text='🎵 添加歌曲', font=(font(17)[0], 17, 'bold'), bg=C['panel'], fg=C['text']).pack(side='left', padx=16, pady=10)
        self.song_name_lbl = tk.Label(top, text=os.path.basename(self.src_path), font=F_SMALL, bg=C['panel'], fg=C['sub'])
        self.song_name_lbl.pack(side='left', padx=4)
        self.step_lbls = []
        sb = tk.Frame(top, bg=C['panel']); sb.pack(side='right', padx=12)
        for i, s in enumerate(STEPS):
            l = tk.Label(sb, text=s, font=font(9, True), bg=C['panel'], fg=C['sub'], padx=8, pady=4)
            l.pack(side='left', padx=2)
            self.step_lbls.append(l)
        # 关键：底部导航栏必须先于 body 以 side='bottom' 占位，否则 body 内容把窗口撑满时会把「开始生成」按钮挤出可视区域
        foot = tk.Frame(self, bg=C['bg']); foot.pack(side='bottom', fill='x', padx=16, pady=(6, 12))
        self.back_btn = ttk.Button(foot, text='← 上一步', command=self._prev)
        self.back_btn.pack(side='left')
        self.next_btn = ttk.Button(foot, text='下一步 →', style='Accent.TButton', command=self._next)
        self.next_btn.pack(side='right')
        self.status_lbl = tk.Label(foot, text='正在读取歌曲信息…', font=F_SMALL, bg=C['bg'], fg=C['sub'])
        self.status_lbl.pack(side='left', padx=16)
        self.body = tk.Frame(self, bg=C['bg'])
        self.body.pack(fill='both', expand=True, padx=16, pady=(8, 4))

    def _set_step_style(self):
        for i, l in enumerate(self.step_lbls):
            if i == self.step:
                l.configure(fg=C['accent'], bg=C['accent_soft'])
            else:
                l.configure(fg=C['sub'], bg=C['panel'])

    def _show_step(self, n):
        self.step = n
        for w in self.body.winfo_children():
            w.destroy()
        self._set_step_style()
        self.back_btn.configure(state=('normal' if n > 0 else 'disabled'))
        self.next_btn.configure(state='normal', style='Accent.TButton')
        if n == 0: self.next_btn.configure(text='下一步：裁剪 →')
        elif n == 1: self.next_btn.configure(text='下一步：选场景 →')
        elif n == 2: self.next_btn.configure(text='下一步：确认生成 →')
        elif n == 3: self.next_btn.configure(text='🚀 开始生成并装入游戏', style='Teal.TButton')
        if n == 0: self._page_info()
        elif n == 1: self._page_crop()
        elif n == 2: self._page_scene()
        elif n == 3: self._page_confirm()

    # ---------- 预读取 ----------
    def _start_preview(self):
        def work(log):
            log('读取音频标签、时长与内嵌封面…')
            info = PL.preview_source(self.src_path, self.tmpdir)
            log('完成：%s — %s（%.1fs）' % (info.get('title'), info.get('artist'), info.get('duration', 0)))
            return info
        self.tr.run(work, on_log=lambda s: self.status_lbl.configure(text=str(s)), on_done=self._preview_done, on_error=self._preview_failed)

    def _preview_done(self, info):
        self.info = info
        self.duration = float(info.get('duration') or 0)
        self.cover_path = info.get('cover_tmp') if os.path.exists(info.get('cover_tmp', '')) else None
        self.song_name_lbl.configure(text='%s — %s  ·  %.1fs  ·  封面来源：%s' % (
            info.get('title', ''), info.get('artist', ''), self.duration, {'embedded': '内嵌封面', 'itunes': '联网搜索', 'generated': '自动生成'}.get(info.get('cover_source'), info.get('cover_source'))))
        self.status_lbl.configure(text='读取完成，可修改歌名/歌手/封面，然后点「下一步」')
        try:
            self.title_var.set(info.get('title', '')); self.artist_var.set(info.get('artist', '')); self.album_var.set(info.get('album', ''))
        except Exception:
            pass
        if self.step == 0:
            self._show_step(0)

    def _preview_failed(self, err):
        msg, tb = err
        messagebox.showerror('无法读取歌曲', msg, parent=self)
        self.destroy()

    # ---------- Step 1 ----------
    def _page_info(self):
        f = tk.Frame(self.body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        f.pack(fill='both', expand=True)
        if self.info is None:
            tk.Label(f, text='正在读取歌曲信息、封面与时长…\n若无内嵌封面会自动联网搜索，找不到则随机生成', font=F_H2, bg=C['panel'], fg=C['sub']).pack(expand=True)
            return
        left = tk.Frame(f, bg=C['panel']); left.pack(side='left', padx=26, pady=20)
        self.cover_lbl = tk.Label(left, bg='#f2ede4')
        self.cover_lbl.pack()
        ph = Image.new('RGB', (190, 190), (240, 235, 226))
        self._cover_ph = photo_from_pil(ph)
        self.cover_lbl.configure(image=self._cover_ph)
        self._refresh_cover()
        btns = tk.Frame(left, bg=C['panel']); btns.pack(pady=(10, 0))
        ttk.Button(btns, text='选择本地图片…', command=self._pick_cover_file).pack(pady=2, fill='x')
        ttk.Button(btns, text='🎲 随机生成封面', command=self._random_cover).pack(pady=2, fill='x')
        tk.Label(left, text='圆形唱片封面 & 方形缩略图\n由同一张封面自动生成', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(pady=(6, 0))

        right = tk.Frame(f, bg=C['panel']); right.pack(side='left', fill='both', expand=True, padx=(0, 26), pady=20)
        tk.Label(right, text='歌曲信息（可修改）', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', pady=(0, 8))
        self.title_var = tk.StringVar(value=self.info.get('title', ''))
        self.artist_var = tk.StringVar(value=self.info.get('artist', ''))
        self.album_var = tk.StringVar(value=self.info.get('album', ''))
        for lbl, var in [('歌名', self.title_var), ('歌手', self.artist_var), ('专辑', self.album_var)]:
            r = tk.Frame(right, bg=C['panel']); r.pack(fill='x', pady=5)
            tk.Label(r, text=lbl, font=F_BODY if False else font(10), bg=C['panel'], fg=C['sub'], width=6, anchor='e').pack(side='left')
            ttk.Entry(r, textvariable=var, font=font(11), width=44).pack(side='left', padx=8, fill='x', expand=True)
        r = tk.Frame(right, bg=C['panel']); r.pack(fill='x', pady=5)
        tk.Label(r, text='时长', font=font(10), bg=C['panel'], fg=C['sub'], width=6, anchor='e').pack(side='left')
        tk.Label(r, text='%.1f 秒（%d:%02d）' % (self.duration, int(self.duration // 60), int(self.duration % 60)), font=font(11, True), bg=C['panel'], fg=C['text']).pack(side='left', padx=8)
        r = tk.Frame(right, bg=C['panel']); r.pack(fill='x', pady=5)
        tk.Label(r, text='封面', font=font(10), bg=C['panel'], fg=C['sub'], width=6, anchor='e').pack(side='left')
        src_txt = {'embedded': '来自音乐文件内嵌封面', 'itunes': '音乐文件无封面 → 已联网搜索匹配封面', 'generated': '音乐文件无封面且未搜到 → 已自动生成随机封面'}.get(self.info.get('cover_source'), str(self.info.get('cover_source')))
        tk.Label(r, text=src_txt, font=font(10), bg=C['panel'], fg=C['ok'], wraplength=430, justify='left').pack(side='left', padx=8)
        tk.Label(right, text='软件会自动识别这两个字段并显示在选歌界面；若歌曲文件本身没有封面图，会自动联网查找，找不到再生成随机封面。',
                 font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=520, justify='left').pack(anchor='w', pady=(14, 0))
        tk.Label(right, text='文件名：' + os.path.basename(self.src_path), font=F_TINY, bg=C['panel'], fg=C['sub']).pack(anchor='w', pady=(6, 0))

    def _refresh_cover(self):
        if not hasattr(self, 'cover_lbl') or not self.cover_lbl.winfo_exists():
            return
        img = load_pix(self.cover_path, size=(190, 190), circle=True, key='wiz_cover_%s_%d' % (self.cover_path, os.path.getmtime(self.cover_path) if self.cover_path and os.path.exists(self.cover_path) else 0), bg=(250, 246, 239))
        self.cover_lbl.configure(image=img); self.cover_lbl.image = img

    def _pick_cover_file(self):
        fp = filedialog.askopenfilename(parent=self, title='选择封面图片', filetypes=[('图片', '*.jpg;*.jpeg;*.png;*.webp;*.bmp'), ('所有文件', '*.*')])
        if not fp: return
        try:
            dst = os.path.join(self.tmpdir, 'cover.jpg'); th = os.path.join(self.tmpdir, 'thumb.jpg')
            im = Image.open(fp).convert('RGB')
            # 正方形裁切
            w, h = im.size; s = min(w, h)
            im = im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((640, 640), Image.LANCZOS)
            im.save(dst, quality=92); im.resize((320, 320), Image.LANCZOS).save(th, quality=90)
            self.cover_path = dst; self.info['cover_source'] = 'local'; self.info['cover_tmp'] = dst; self.info['thumb_tmp'] = th
            clear_photo_cache('wiz_cover_'); self._refresh_cover()
        except Exception as e:
            messagebox.showerror('封面失败', str(e), parent=self)

    def _random_cover(self):
        try:
            dst = os.path.join(self.tmpdir, 'cover.jpg'); th = os.path.join(self.tmpdir, 'thumb.jpg')
            AM.generate_random_cover(self.title_var.get(), self.artist_var.get(), dst)
            Image.open(dst).resize((320, 320), Image.LANCZOS).save(th, quality=90)
            self.cover_path = dst; self.info['cover_source'] = 'generated'; self.info['cover_tmp'] = dst; self.info['thumb_tmp'] = th
            clear_photo_cache('wiz_cover_'); self._refresh_cover()
        except Exception as e:
            messagebox.showerror('生成失败', str(e), parent=self)

    # ---------- Step 2 裁剪 ----------
    def _page_crop(self):
        f = tk.Frame(self.body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        f.pack(fill='both', expand=True)
        tk.Label(f, text='选择歌曲长度', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=22, pady=(16, 2))
        tk.Label(f, text='可以放整首歌，也可以只取其中一段（例如只保留副歌或最精彩的部分）。裁剪后谱面、波形与结束动画都会自动对齐所选长度。', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(anchor='w', padx=22)
        row = tk.Frame(f, bg=C['panel']); row.pack(anchor='w', padx=22, pady=10)
        ttk.Radiobutton(row, text='🎵 使用整首歌曲（%.1fs）' % self.duration, value='full', variable=self.crop_mode, style='Panel.TRadiobutton', command=self._crop_mode_changed).pack(side='left', padx=(0, 20))
        ttk.Radiobutton(row, text='✂ 只取其中一段（进入裁剪）', value='part', variable=self.crop_mode, style='Panel.TRadiobutton', command=self._crop_mode_changed).pack(side='left')

        self.crop_panel = tk.Frame(f, bg=C['panel']); self.crop_panel.pack(fill='both', expand=True, padx=22, pady=4)
        self.wave_cv = tk.Canvas(self.crop_panel, width=880, height=170, bg='#fbf8f2', highlightbackground=C['line'], highlightthickness=1)
        self.wave_cv.pack(fill='x', pady=(4, 6))
        self.wave_cv.bind('<Configure>', lambda e: self._draw_crop_wave())
        self.wave_cv.bind('<Button-1>', self._wave_click)
        self.wave_cv.bind('<Button-3>', self._wave_click)
        self.crop_hint = tk.Label(self.crop_panel, text='正在准备波形…', font=F_SMALL, bg=C['panel'], fg=C['sub'])
        self.crop_hint.pack(anchor='w')

        grid = tk.Frame(self.crop_panel, bg=C['panel']); grid.pack(fill='x', pady=6)
        self.start_lbl = tk.Label(grid, text='起点 0.0s', font=font(10, True), bg=C['panel'], fg=C['text'], width=20, anchor='w')
        self.start_lbl.grid(row=0, column=0, sticky='w')
        self.start_scale = ttk.Scale(grid, from_=0, to=max(1, self.duration), variable=self.start_var, command=self._on_crop_slider)
        self.start_scale.grid(row=0, column=1, sticky='ew', padx=8, pady=4)
        self.end_lbl = tk.Label(grid, text='终点 %.1fs' % self.duration, font=font(10, True), bg=C['panel'], fg=C['text'], width=20, anchor='w')
        self.end_lbl.grid(row=1, column=0, sticky='w')
        self.end_scale = ttk.Scale(grid, from_=0, to=max(1, self.duration), variable=self.end_var, command=self._on_crop_slider)
        self.end_scale.grid(row=1, column=1, sticky='ew', padx=8, pady=4)
        grid.columnconfigure(1, weight=1)
        self.end_var.set(self.duration)
        quick = tk.Frame(self.crop_panel, bg=C['panel']); quick.pack(anchor='w', pady=4)
        for lbl, a, b in [('整首', 0.0, self.duration), ('前 60 秒', 0.0, min(60.0, self.duration)), ('中段 90 秒', max(0.0, self.duration / 2 - 45), min(self.duration, self.duration / 2 + 45)),
                          ('后 60 秒', max(0.0, self.duration - 60.0), self.duration), ('前奏后→结尾', min(15.0, self.duration * 0.15), self.duration)]:
            ttk.Button(quick, text=lbl, command=lambda a=a, b=b: self._set_crop(a, b)).pack(side='left', padx=3)
        self.play_btn = ttk.Button(quick, text='▶ 试听所选片段', command=self._play_selected)
        self.play_btn.pack(side='left', padx=(16, 3))
        ttk.Button(quick, text='■ 停止', command=self._stop_preview).pack(side='left', padx=3)
        tk.Label(self.crop_panel, text='提示：在波形上点击可直接把「起点/终点」移到点击位置（左键设起点，右键设终点）；试听会播放所选区间约最多 12 秒。',
                 font=F_TINY, bg=C['panel'], fg=C['sub']).pack(anchor='w', pady=(6, 0))
        self._crop_mode_changed()

    def _ensure_crop_audio(self):
        if self.crop_ready or getattr(self, '_crop_loading', False):
            return
        if self.tr.busy:
            # 共享后台任务正在跑（如歌曲信息读取 / 风格分析），稍后自动重试
            self.after(350, self._ensure_crop_audio)
            return
        self._crop_loading = True
        self.crop_hint.configure(text='正在解码整首歌曲以显示波形（约 1~3 秒）…')
        def work(log):
            dur = AM.convert_audio(self.src_path, self.crop_wav)
            wave = CH.build_wave_cache(self.crop_wav, os.path.join(self.tmpdir, 'wave.json'), fps=30.0)
            return dur, wave
        def done(res):
            self._crop_loading = False
            self.crop_ready = True
            dur, wave = res
            self.wave = wave
            self.crop_hint.configure(text='波形就绪：%d 秒，请拖动滑块或点击波形设置起点 / 终点' % int(dur))
            self._draw_crop_wave()
        def fail(err):
            self._crop_loading = False
            self.crop_hint.configure(text='波形生成失败（不影响裁剪数值设置）：' + str(err[0]))
        self.tr.run(work, on_log=lambda s: None, on_done=done, on_error=fail)

    def _crop_mode_changed(self):
        if not hasattr(self, 'start_scale') or not self.start_scale.winfo_exists():
            return
        part = self.crop_mode.get() == 'part'
        state = 'normal' if part else 'disabled'
        self.start_scale.configure(state=state); self.end_scale.configure(state=state); self.play_btn.configure(state=state)
        self.wave_cv.configure(cursor='hand2' if part else 'arrow')
        if not part:
            self.start_var.set(0.0); self.end_var.set(self.duration)
        self._update_crop_labels(); self._draw_crop_wave()
        if part:
            self._ensure_crop_audio()

    def _set_crop(self, a, b):
        if self.crop_mode.get() != 'part':
            self.crop_mode.set('part'); self._crop_mode_changed()
        self.start_var.set(max(0.0, min(self.duration, a))); self.end_var.set(max(0.0, min(self.duration, b)))
        if self.end_var.get() < self.start_var.get() + 2:
            self.end_var.set(min(self.duration, self.start_var.get() + 2))
        self._update_crop_labels(); self._draw_crop_wave()

    def _on_crop_slider(self, v=None):
        # 保证 end > start + 2s
        try:
            if self.end_var.get() < self.start_var.get() + 2.0:
                if v is not None and float(v) == self.start_var.get():
                    self.start_var.set(max(0.0, self.end_var.get() - 2.0))
                else:
                    self.end_var.set(min(self.duration, self.start_var.get() + 2.0))
        except Exception:
            pass
        self._update_crop_labels(); self._draw_crop_wave()

    def _update_crop_labels(self):
        try:
            a = float(self.start_var.get()); b = float(self.end_var.get())
        except Exception:
            a, b = 0.0, self.duration
        if self.crop_mode.get() == 'full': a, b = 0.0, self.duration
        self.start_lbl.configure(text='起点 %.1fs (%d:%02d)' % (a, int(a // 60), int(a % 60)))
        self.end_lbl.configure(text='终点 %.1fs (%d:%02d) · 片段 %.1fs' % (b, int(b // 60), int(b % 60), b - a))

    def _draw_crop_wave(self):
        if not hasattr(self, 'wave_cv') or not self.wave_cv.winfo_exists():
            return
        cv = self.wave_cv
        cv.delete('all')
        W = max(200, cv.winfo_width()); H = max(100, cv.winfo_height())
        dur = max(1.0, self.duration)
        try:
            a = float(self.start_var.get()); b = float(self.end_var.get())
        except Exception:
            a, b = 0.0, dur
        # 波形
        if self.wave and self.wave.get('peaks'):
            peaks = self.wave['peaks']; fps = float(self.wave.get('fps', 30.0))
            mid = H / 2.0
            pts = []
            px = 0
            while px < W:
                t0 = px / float(W) * dur; t1 = (px + 2) / float(W) * dur
                i0 = int(t0 * fps); i1 = max(i0 + 1, int(t1 * fps))
                if i0 >= len(peaks): break
                v = max(peaks[i0:min(len(peaks), i1)])
                h = max(1.0, v * (H * 0.42))
                pts.extend([px, mid - h])
                px += 2
            if len(pts) >= 4:
                rev = []
                for i in range(len(pts) - 2, 1, -2):
                    rev.extend([pts[i], mid + (mid - pts[i + 1])])
                cv.create_line(*(pts + rev), fill='#9cc9c2', width=1)
        else:
            cv.create_text(W // 2, H // 2, text='波形加载中…', font=F_SMALL, fill='#aaa196')
        # 选择区间遮罩
        if self.crop_mode.get() == 'part':
            xa = int(a / dur * W); xb = int(b / dur * W)
            cv.create_rectangle(xa, 0, xb, H, outline=C['accent'], width=2, fill='#c94f6d', stipple='gray12')
            cv.create_rectangle(0, 0, max(0, xa), H, fill='#000000', stipple='gray25')
            cv.create_rectangle(min(W, xb), 0, W, H, fill='#000000', stipple='gray25')
            for x, col in ((xa, C['accent']), (xb, C['accent'])):
                cv.create_line(x, 0, x, H, fill=col, width=3)
                cv.create_rectangle(x - 4, H / 2 - 14, x + 4, H / 2 + 14, fill=col, outline='')
            cv.create_text((xa + xb) / 2, 16, text='%.1fs' % (b - a), font=font(10, True), fill=C['accent'])
        else:
            cv.create_text(W // 2, 16, text='整首歌曲 %.1fs' % dur, font=font(10, True), fill=C['accent2'])
        # 秒刻度
        step = 10 if dur > 60 else (5 if dur > 20 else 1)
        t = 0
        while t <= dur + 0.01:
            x = int(t / dur * W)
            cv.create_line(x, H - 14, x, H, fill='#b8ad9d')
            cv.create_text(x + 2, H - 8, text='%ds' % t, anchor='w', font=F_TINY, fill='#8f8578')
            t += step

    def _wave_click(self, e):
        if self.crop_mode.get() != 'part':
            return
        W = max(1, self.wave_cv.winfo_width())
        t = max(0.0, min(self.duration, e.x / float(W) * self.duration))
        if getattr(e, 'num', 0) == 3 or (e.state & 0x0001):
            self.end_var.set(max(t, self.start_var.get() + 2.0)); self._on_crop_slider()
        else:
            self.start_var.set(min(t, self.end_var.get() - 2.0)); self._on_crop_slider()

    def _play_selected(self):
        if not winsound:
            return
        try:
            a = float(self.start_var.get()); b = float(self.end_var.get())
            if b - a < 0.5:
                return
            self._stop_preview()
            tmp = os.path.join(self.tmpdir, 'preview_snip.wav')
            cmd = [P.FFMPEG, '-y', '-loglevel', 'error', '-ss', '%.3f' % a, '-t', '%.2f' % min(12.0, b - a), '-i', self.src_path, '-ac', '2', '-ar', '44100', tmp]
            r = subprocess.run(cmd, creationflags=0x08000000 if os.name == 'nt' else 0)
            if not os.path.exists(tmp):
                raise RuntimeError('转码失败')
            winsound.PlaySound(tmp, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            self.playing_preview = True
            self.play_btn.configure(text='♪ 试听中…')
            self.after(int(min(12.0, b - a) * 1000) + 150, lambda: self.play_btn.configure(text='▶ 试听所选片段'))
        except Exception as ex:
            messagebox.showerror('试听失败', str(ex), parent=self)

    def _stop_preview(self):
        if winsound:
            try: winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception: pass
        self.playing_preview = False
        try: self.play_btn.configure(text='▶ 试听所选片段')
        except Exception: pass

    # ---------- Step 3 场景 ----------
    def _page_scene(self):
        for w in self.body.winfo_children():
            w.destroy()
        wrap = tk.Frame(self.body, bg=C['bg']); wrap.pack(fill='both', expand=True)
        left = tk.Frame(wrap, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1, width=420)
        left.pack(side='left', fill='y'); left.pack_propagate(False)
        tk.Label(left, text='选择场景来源', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=14, pady=(12, 4))
        for val, text, desc in [
            ('official', '① 沿用游戏本体（官方）场景', '分类选择 9 个自由演奏可用官方主题：钟楼与幻想、森林、和风、中世纪、工厂。\n直接沿用官方背景、镜头与分镜表现，只替换成你的歌曲与自制谱面。'),
            ('auto', '② 自动匹配歌曲风格生成场景', '联网检索歌曲风格意境（标签 + iTunes 曲风）+ 音频 BPM/能量/明暗分析，\n自动挑选高度相符的背景、跑道、上下物件与飘浮特效。'),
            ('custom', '③ 我自己制作场景', '玩家自备素材并搭建：大背景、跑道必选，其余树叶/齿轮/海草/光效自由添加；\n可导入自己的图片或让软件生成素材，全部素材可复用。'),
        ]:
            card = tk.Frame(left, bg='#fffdf9', highlightbackground=C['line'], highlightthickness=1); card.pack(fill='x', padx=12, pady=5)
            ttk.Radiobutton(card, text=text, value=val, variable=self.scene_mode, style='Panel.TRadiobutton', command=self._scene_mode_changed).pack(anchor='w', padx=8, pady=(6, 0))
            tk.Label(card, text=desc, font=F_TINY, bg='#fffdf9', fg=C['sub'], justify='left', wraplength=365).pack(anchor='w', padx=30, pady=(0, 6))
        self.scene_opts = tk.Frame(left, bg=C['panel']); self.scene_opts.pack(fill='both', expand=True, padx=12, pady=6)

        right = tk.Frame(wrap, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        right.pack(side='left', fill='both', expand=True, padx=(12, 0))
        tk.Label(right, text='场景预览', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=14, pady=(12, 4))
        self.scene_prev_lbl = tk.Label(right, bg='#1c2230')
        self.scene_prev_lbl.pack(padx=14, pady=6)
        ph2 = Image.new('RGB', (470, 264), (28, 34, 48))
        self._sprev_ph = photo_from_pil(ph2)
        self.scene_prev_lbl.configure(image=self._sprev_ph)
        self.scene_desc = tk.Label(right, text='', font=F_SMALL, bg=C['panel'], fg=C['text'], justify='left', wraplength=470, anchor='w')
        self.scene_desc.pack(fill='x', padx=14, pady=6)
        self.scene_mode.set('auto' if self.scene_mode.get() not in ('official', 'auto', 'custom') else self.scene_mode.get())
        self._scene_mode_changed()

    def _scene_mode_changed(self):
        for w in self.scene_opts.winfo_children():
            w.destroy()
        mode = self.scene_mode.get()
        if mode == 'official':
            self._official_opts()
        elif mode == 'auto':
            self._auto_opts()
        else:
            self._custom_opts()

    # 官方场景分组列表
    def _official_opts(self):
        groups = SM.official_scene_groups()
        tk.Label(self.scene_opts, text='官方主题（按类别分组）', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(anchor='w')
        self.official_lb = tk.Listbox(self.scene_opts, height=15, font=font(9), bg='#fffdf9', fg=C['text'], selectbackground=C['accent_soft'], selectforeground=C['text'], activestyle='none', relief='flat', highlightthickness=1, highlightbackground=C['line'])
        self.official_lb.pack(fill='both', expand=True, pady=4)
        self._official_index = []
        for gname, items in groups.items():
            self.official_lb.insert('end', '▐ ' + gname)
            self._official_index.append(None)
            for o in items:
                self.official_lb.insert('end', '   %s  %s  · Theme %d' % (o['name'], o['name_en'], o['theme']))
                self._official_index.append(o)
        for i in range(self.official_lb.size()):
            if self._official_index[i] is None:
                self.official_lb.itemconfigure(i, fg=C['accent'])
        self.official_lb.bind('<<ListboxSelect>>', self._on_official_select)
        self.official_lb.bind('<MouseWheel>', lambda e: self.official_lb.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
        # 默认选中第一个真实项
        for i, o in enumerate(self._official_index):
            if o:
                self.official_lb.selection_set(i); self.selected_official = o['theme']; self._update_scene_preview(); break

    def _on_official_select(self, e=None):
        sel = self.official_lb.curselection()
        if not sel: return
        o = self._official_index[sel[0]]
        if o is None:
            # 点到分组标题：跳到下一个真实项
            for j in range(sel[0] + 1, len(self._official_index)):
                if self._official_index[j]:
                    self.official_lb.selection_clear(0, 'end'); self.official_lb.selection_set(j); o = self._official_index[j]; break
        if o:
            self.selected_official = o['theme']
            self._update_scene_preview()

    def _auto_opts(self):
        tk.Label(self.scene_opts, text='自动风格分析', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(anchor='w')
        self.auto_lbl = tk.Label(self.scene_opts, text='正在联网检索歌曲风格并分析音频…', font=F_SMALL, bg=C['panel'], fg=C['text'], justify='left', wraplength=370, anchor='w')
        self.auto_lbl.pack(fill='x', pady=4)
        self.auto_cb = ttk.Combobox(self.scene_opts, values=[('%s — %s' % (p['name'], p.get('id'))) for p in SM.list_presets()], state='readonly', font=font(9))
        self.auto_cb.pack(fill='x', pady=4)
        self.auto_cb.bind('<<ComboboxSelected>>', self._on_auto_preset_combo)
        self.auto_reason = tk.Label(self.scene_opts, text='', font=F_TINY, bg=C['panel'], fg=C['sub'], justify='left', wraplength=370, anchor='w')
        self.auto_reason.pack(fill='x', pady=2)
        btnrow = tk.Frame(self.scene_opts, bg=C['panel']); btnrow.pack(fill='x', pady=4)
        ttk.Button(btnrow, text='🔄 重新分析', command=self._run_auto_analyze).pack(side='left')
        tk.Label(btnrow, text='  推荐结果可手动改选预设', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        if self.auto_result is None:
            self._run_auto_analyze()
        else:
            self._apply_auto_result(self.auto_result, keep_choice=True)

    def _run_auto_analyze(self):
        if self.tr.busy:
            self.after(300, self._run_auto_analyze); return
        self.auto_lbl.configure(text='正在联网检索歌曲风格并分析音频特征（BPM/能量/明亮度/调式）…')
        meta = {'title': self.title_var.get().strip(), 'artist': self.artist_var.get().strip(), 'album': self.album_var.get().strip(), 'genre': ''}
        def work(log):
            log('解码整首歌曲分析音频特征…')
            wav = self.crop_wav if os.path.exists(self.crop_wav) else None
            if not wav:
                wav = os.path.join(self.tmpdir, 'full.wav'); AM.convert_audio(self.src_path, wav)
            res = PL.analyze_style(meta, wav)
            return res
        def done(res):
            self.auto_result = res
            if self.scene_mode.get() == 'auto' and self.auto_lbl.winfo_exists():
                self._apply_auto_result(res)
        def fail(err):
            if self.scene_mode.get() == 'auto' and self.auto_lbl.winfo_exists():
                self.auto_lbl.configure(text='分析失败：%s\n可手动在下方选择预设。' % err[0])
        self.tr.run(work, on_log=lambda s: None, on_done=done, on_error=fail)

    def _apply_auto_result(self, res, keep_choice=False):
        self.auto_preset = res.get('preset', 'ocean_flower')
        if not keep_choice or not self.auto_cb.get():
            self.selected_preset = self.auto_preset
            for p in SM.list_presets():
                if p['id'] == self.auto_preset:
                    self.auto_cb.set('%s — %s' % (p['name'], p.get('id'))); break
        f = res.get('features', {})
        self.auto_lbl.configure(text='推荐场景：%s\n音频特征：BPM %.1f · 能量 %.2f · 明亮度 %.2f · %s · 时长 %.0fs' % (
            res.get('label', ''), f.get('bpm', 120), f.get('energy', .5), f.get('brightness', .5), '小调' if f.get('minor') else '大调', f.get('duration', self.duration)))
        self.auto_reason.configure(text='判断依据：%s' % res.get('reason', '') + ('\n联网曲风线索：' + res.get('style_hint', '') if res.get('style_hint') else ''))
        self._update_scene_preview()

    def _on_auto_preset_combo(self, e=None):
        txt = self.auto_cb.get()
        if ' — ' in txt:
            self.selected_preset = txt.split(' — ')[-1]
        self._update_scene_preview()

    def _custom_opts(self):
        tk.Label(self.scene_opts, text='我的场景 / 可编辑预设', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(anchor='w')
        self.preset_map = {}
        for p in SM.list_presets():
            tag = '我的' if not p.get('builtin', True) else '预设'
            self.preset_map['[%s] %s' % (tag, p['name'])] = p
        self.custom_cb = ttk.Combobox(self.scene_opts, values=list(self.preset_map.keys()), state='readonly', font=font(9))
        self.custom_cb.pack(fill='x', pady=4)
        self.custom_cb.bind('<<ComboboxSelected>>', self._on_custom_combo)
        if self.user_cfg:
            self.custom_cb.set('[我的] ' + self.user_cfg.get('name', '自定义场景'))
        elif self.preset_map:
            self.custom_cb.current(0); self._on_custom_combo()
        b = tk.Frame(self.scene_opts, bg=C['panel']); b.pack(fill='x', pady=4)
        ttk.Button(b, text='🎨 打开场景搭建器…', style='Teal.TButton', command=self._open_builder).pack(side='left')
        ttk.Button(b, text='编辑当前选中', command=self._edit_custom).pack(side='left', padx=4)
        tk.Label(self.scene_opts, text='搭建器里可以：分类浏览素材库、导入自己的图片、程序生成素材、添加底部/顶部物件与飘浮粒子、调节数量/大小/速度/摆动/透明度、实时预览并保存。',
                 font=F_TINY, bg=C['panel'], fg=C['sub'], justify='left', wraplength=370).pack(anchor='w', pady=(8, 0))

    def _on_custom_combo(self, e=None):
        p = self.preset_map.get(self.custom_cb.get())
        if p:
            self.selected_preset_obj = p
            self._update_scene_preview()

    def _open_builder(self):
        base = self.user_cfg or getattr(self, 'selected_preset_obj', None) or SM.get_preset('ocean_flower')
        base = copy.deepcopy(base)
        base['name'] = '我的场景 · ' + (self.title_var.get().strip() or '自定义')
        def saved(sc):
            self.user_cfg = sc
            self.scene_mode.set('custom')
            self._show_step(2)
            # 重新选择新场景
            vals = list(self.preset_map.keys())
            for p in SM.list_presets():
                if p.get('id') == sc.get('id'):
                    label = '[我的] ' + p['name']
                    if label not in vals:
                        self.custom_cb.configure(values=list(self.preset_map.keys()) + [label])
                    self.custom_cb.set(label)
            self._update_scene_preview()
        SceneBuilder(self, initial_config=base, on_save=saved, title='场景搭建器 · ' + (self.title_var.get().strip() or '我的场景'))

    def _edit_custom(self):
        p = self.preset_map.get(self.custom_cb.get()) or getattr(self, 'selected_preset_obj', None)
        if not p:
            return
        base = copy.deepcopy(p)
        base['name'] = p.get('name', '我的场景') if not p.get('builtin', True) else ('我的 · ' + p.get('name', '场景'))
        def saved(sc):
            self.user_cfg = sc; self._show_step(2)
            for q in SM.list_presets():
                if q.get('id') == sc.get('id'):
                    label = '[我的] ' + q['name']
                    self.custom_cb.configure(values=['[%s] %s' % ('我的' if not x.get('builtin', True) else '预设', x['name']) for x in SM.list_presets()])
                    self.custom_cb.set(label)
            self._update_scene_preview()
        SceneBuilder(self, initial_config=base, on_save=saved, title='场景搭建器 · ' + base.get('name', ''))

    def _scene_preview_pil(self):
        mode = self.scene_mode.get()
        if mode == 'official':
            o = SM.official_by_theme(self.selected_official)
            return PL._official_preview(o)
        if mode == 'auto':
            sc = SM.get_preset(self.selected_preset) or SM.get_preset('ocean_flower')
        else:
            if self.user_cfg:
                sc = self.user_cfg
            else:
                sc = self.preset_map.get(self.custom_cb.get()) if hasattr(self, 'custom_cb') else None
                sc = sc or SM.get_preset('ocean_flower')
        tmp = os.path.join(self.tmpdir, 'scene_prev.jpg')
        SM.render_preview(sc, tmp, size=(940, 528))
        return Image.open(tmp).convert('RGB')

    def _update_scene_preview(self):
        if not hasattr(self, 'scene_prev_lbl') or not self.scene_prev_lbl.winfo_exists():
            return
        try:
            im = self._scene_preview_pil().resize((470, 264), Image.LANCZOS)
            ph = photo_from_pil(im, key='wiz_scene_%s_%s_%s_%d' % (self.scene_mode.get(), self.selected_official, self.selected_preset, int(time.time() * 10) % 1000000))
            self.scene_prev_lbl.configure(image=ph); self.scene_prev_lbl.image = ph
        except Exception as e:
            self.scene_prev_lbl.configure(image='', text='预览失败：' + str(e), fg='#ffffff')
        mode = self.scene_mode.get()
        if mode == 'official':
            o = SM.official_by_theme(self.selected_official)
            self.scene_desc.configure(text='【官方原版场景】%s（%s · %s）\n主题：%s\n%s' % (o['name'], o['name_en'], o['group'], o['theme'], o['desc']))
        elif mode == 'auto':
            self.scene_desc.configure(text='【自动风格场景】%s\n（按歌曲风格匹配生成，可在左侧更换其它预设）' % (self.auto_result.get('label', '') if self.auto_result else '分析中…'))
        else:
            sc = self.user_cfg or getattr(self, 'selected_preset_obj', None) or (self.preset_map.get(self.custom_cb.get()) if hasattr(self, 'custom_cb') else None) or {}
            self.scene_desc.configure(text='【玩家自制场景】%s\n%s' % (sc.get('name', ''), sc.get('desc', '玩家自行搭建的场景')))

    # ---------- Step 4 确认 ----------
    def _page_confirm(self):
        f = tk.Frame(self.body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        f.pack(fill='both', expand=True)
        self.end_anim_var = tk.BooleanVar(value=True)
        self.tgt_normal_var = tk.IntVar(value=5)
        self.tgt_hard_var = tk.IntVar(value=11)
        left = tk.Frame(f, bg=C['panel']); left.pack(side='left', fill='both', expand=True, padx=22, pady=18)
        tk.Label(left, text='确认信息', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', pady=(0, 8))
        a, b = self._crop_range()
        if a is None or b is None:
            a, b = 0.0, float(self.duration or 0.0)
        mode = self.scene_mode.get()
        if mode == 'official':
            o = SM.official_by_theme(self.selected_official); scene_name = '官方场景 · %s（Theme %d）' % (o['name'], o['theme'])
        elif mode == 'auto':
            sc = SM.get_preset(self.selected_preset) or SM.get_preset('ocean_flower'); scene_name = '自动风格场景 · %s' % sc.get('name', '')
        else:
            sc = self.user_cfg or getattr(self, 'selected_preset_obj', None) or SM.get_preset('ocean_flower'); scene_name = '自制场景 · %s' % sc.get('name', '')
        lines = [
            ('歌名', self.title_var.get().strip() or 'Untitled'),
            ('歌手', self.artist_var.get().strip() or 'Unknown'),
            ('专辑', self.album_var.get().strip()),
            ('时长', '%.1f 秒（%s）' % (b - a, '整首' if (a <= 0.01 and b >= self.duration - 0.05) else '裁剪 %.1fs ~ %.1fs' % (a, b))),
            ('封面', {'embedded': '内嵌封面', 'itunes': '联网搜索', 'generated': '随机生成', 'local': '本地图片'}.get(self.info.get('cover_source'), str(self.info.get('cover_source')))),
            ('场景', scene_name),
            ('谱面', '自动生成 Normal（舒适，3~8级）+ Hard（挑战，9~15级）两档：按下面选的目标等级分别生成，含卡点精修、跑道（坡道/悬崖缺口）同步编排、'
                    '地面长按/跳跃长按/双长按/双押/连打MultiHit/黄星；生成后可在谱面工坊逐音微调'),
            ('结束动画', '角色向右奔跑到底 → 起跳 → 进入结算画面' if self.end_anim_var.get() else '关闭（直接进入结算）'),
        ]
        for k, v in lines:
            r = tk.Frame(left, bg=C['panel']); r.pack(fill='x', pady=4)
            tk.Label(r, text=k, font=font(10, True), bg=C['panel'], fg=C['sub'], width=8, anchor='ne').pack(side='left')
            tk.Label(r, text=v, font=font(10), bg=C['panel'], fg=C['text'], justify='left', wraplength=520, anchor='w').pack(side='left', padx=8)
        lvl_row = tk.Frame(left, bg=C['panel']); lvl_row.pack(fill='x', pady=(10, 2))
        tk.Label(lvl_row, text='谱面等级', font=font(10, True), bg=C['panel'], fg=C['sub'], width=8, anchor='ne').pack(side='left')
        tk.Label(lvl_row, text='Normal 目标等级', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left', padx=(8, 2))
        ttk.Spinbox(lvl_row, from_=3, to=8, width=4, textvariable=self.tgt_normal_var, font=font(10)).pack(side='left')
        tk.Label(lvl_row, text='（3~8 级 · 舒适）    Hard 目标等级', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left', padx=(6, 2))
        ttk.Spinbox(lvl_row, from_=9, to=15, width=4, textvariable=self.tgt_hard_var, font=font(10)).pack(side='left')
        tk.Label(lvl_row, text='（9~15 级 · 挑战）', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left', padx=2)
        tk.Label(left, text='两档难度区分明显：Normal 以地面/跳跃单点、温和缺口和少量长按为主；Hard 音符更密、双押/双长按/连打更多、坡道更陡、缺口节奏更多变。'
                            '生成时会同步按歌曲 BPM 与起音生成跑道：上坡段音符斜向上编排、下坡回落、悬崖缺口附近自动配跳跃单击或长按跨过。',
                 font=F_TINY, bg=C['panel'], fg=C['sub'], justify='left', wraplength=600).pack(anchor='w', pady=(2, 6))
        ttk.Checkbutton(left, text='歌曲结束时播放结束动画（角色右跑到底起跳 → 结算）', variable=self.end_anim_var).pack(anchor='w', pady=(6, 4))
        tk.Label(left, text='生成完成后会自动把这首歌装入游戏槽位（默认 2 个安全槽，可在主界面「🧩 槽位」自定义扩建到 3~8 个），并自动部署到游戏目录。若游戏目录未设置，会提示你选择。',
                 font=F_TINY, bg=C['panel'], fg=C['sub'], justify='left', wraplength=560).pack(anchor='w', pady=(4, 0))
        self.log_box = tk.Text(left, height=10, bg='#fbf8f2', fg=C['text'], font=font(9), relief='flat', wrap='word', padx=8, pady=6)
        self.log_box.pack(fill='both', expand=True, pady=(10, 0))
        self.log_box.insert('end', '点击右下角「开始生成并装入游戏」开始…\n')
        self.log_box.configure(state='disabled')
        self.finished = False

    def _crop_range(self):
        if self.crop_mode.get() == 'full':
            return None, None
        a = max(0.0, float(self.start_var.get())); b = min(self.duration, float(self.end_var.get()))
        if b - a < 3.0:
            b = min(self.duration, a + 3.0)
        return round(a, 3), round(b, 3)

    # ---------- 导航 ----------
    def _collect_info(self):
        if not self.info:
            return False
        self.info['title'] = self.title_var.get().strip() or 'Untitled'
        self.info['artist'] = self.artist_var.get().strip() or 'Unknown'
        self.info['album'] = self.album_var.get().strip()
        if self.cover_path and os.path.exists(self.cover_path):
            self.info['cover_tmp'] = self.cover_path
            th = os.path.join(self.tmpdir, 'thumb.jpg')
            if not os.path.exists(th) or os.path.getmtime(th) < os.path.getmtime(self.cover_path) - 1:
                try: AM.make_square(self.cover_path, th, 320)
                except Exception: pass
            self.info['thumb_tmp'] = th
        return True

    def _prev(self):
        self._stop_preview()
        if self.step > 0:
            self._show_step(self.step - 1)

    def _next(self):
        if self.busy:
            return
        if self.step == 0:
            if not self.info:
                return
            if not self._collect_info():
                return
            self._show_step(1)
        elif self.step == 1:
            a, b = self._crop_range()
            if self.crop_mode.get() == 'part':
                if b - a < 3.0:
                    messagebox.showwarning('片段太短', '所选片段至少需要 3 秒，请调整起点/终点。', parent=self); return
            self._stop_preview()
            self._show_step(2)
        elif self.step == 2:
            if self.scene_mode.get() == 'auto' and self.auto_result is None and self.tr.busy:
                messagebox.showinfo('稍等', '正在分析歌曲风格，请等分析完成后再继续（或改选其它场景模式）。', parent=self); return
            self._show_step(3)
        elif self.step == 3:
            self._start_generate()

    # ---------- 生成 ----------
    def _build_scene_spec(self):
        mode = self.scene_mode.get()
        if mode == 'official':
            return {'mode': 'official', 'theme': int(self.selected_official)}
        if mode == 'auto':
            return {'mode': 'preset', 'preset': self.selected_preset}
        sc = self.user_cfg
        if not sc:
            sc = getattr(self, 'selected_preset_obj', None) or (self.preset_map.get(self.custom_cb.get()) if hasattr(self, 'custom_cb') else None) or SM.get_preset('ocean_flower')
        sc = copy.deepcopy(sc)
        if sc.get('builtin', True):
            sc['name'] = '我的 · ' + sc.get('name', '场景')
        return {'mode': 'custom', 'config': sc}

    def _log(self, s):
        try:
            self.log_box.configure(state='normal'); self.log_box.insert('end', str(s) + '\n'); self.log_box.see('end'); self.log_box.configure(state='disabled')
        except Exception:
            pass

    def _start_generate(self):
        if self.busy:
            return
        if not self._collect_info():
            return
        self._stop_preview()
        self.busy = True
        self.next_btn.configure(state='disabled', text='生成中…')
        self.back_btn.configure(state='disabled')
        self.status_lbl.configure(text='正在生成，请稍候（约 10~30 秒）…')
        start, end = self._crop_range()
        scene_spec = self._build_scene_spec()
        end_anim = bool(self.end_anim_var.get())
        try:
            tgt_n = max(3, min(8, int(self.tgt_normal_var.get())))
        except Exception:
            tgt_n = 5
        try:
            tgt_h = max(9, min(15, int(self.tgt_hard_var.get())))
        except Exception:
            tgt_h = 11
        self.tgt_normal_var.set(tgt_n); self.tgt_hard_var.set(tgt_h)
        info = dict(self.info)
        log = self._log
        def work(logfn):
            logfn('开始制作：%s — %s' % (info['title'], info['artist']))
            logfn('裁剪：' + ('整首' if start is None else '%.1fs ~ %.1fs' % (start, end)))
            logfn('目标等级：Normal Lv.%d（3~8级） / Hard Lv.%d（9~15级）——两档独立生成跑道与谱面' % (tgt_n, tgt_h))
            meta = PL.create_song(self.src_path, info, start=start, end=end, scene_spec=scene_spec, end_anim=end_anim, progress=logfn,
                                  target_normal=tgt_n, target_hard=tgt_h)
            # 自动装入游戏槽位：按槽位设置容量（2~8；>2 时需已勾选对应借用官方曲目）
            s = P.load_settings()
            try:
                maxs = max(2, min(8, int(s.get('max_slots', 2) or 2)))
            except Exception:
                maxs = 2
            if maxs > 2 and len([x for x in (s.get('slot_borrow') or []) if x]) != maxs - 2:
                maxs = 2
            active = [x for x in s.get('active', []) if LIB.load_meta(x)]
            if meta['id'] not in active:
                active.append(meta['id'])
            active = active[-maxs:]
            LIB.set_active(active)
            logfn('已加入游戏槽位（容量 %d）：' % maxs + ' / '.join((LIB.load_meta(x) or {}).get('title', '') for x in active))
            game_dir = P.detect_game_dir()
            if game_dir:
                logfn('正在部署到游戏目录：' + game_dir)
                DP.deploy_active(active_ids=active, game_dir=game_dir, progress=logfn)
                meta['deployed'] = True
            else:
                logfn('⚠ 尚未检测到 Nientum 游戏目录：歌曲已保存进曲库并标记为装入槽位，请回到主界面选择游戏目录后点击「部署并启动」。')
            meta['slot'] = active.index(meta['id']) + 1 if meta['id'] in active else 0
            LIB.save_meta(meta)
            return meta
        def done(meta):
            self.busy = False
            self.finished = True
            self.status_lbl.configure(text='✅ 完成！')
            self._log('✅ 生成完成并已部署。')
            self.next_btn.configure(state='normal', text='✅ 完成', style='Accent.TButton', command=self._finish)
            self.back_btn.configure(state='disabled')
            if self.on_done:
                try: self.on_done(meta)
                except Exception: pass
            game_dir = P.detect_game_dir()
            ans = messagebox.askyesno('生成完成', '《%s》已生成双难度谱面与场景%s！\n\n是否现在启动游戏试玩？' % (meta.get('title', ''), ('并部署到游戏' if meta.get('deployed') else '（尚未设置游戏目录，请回主界面设置后部署）')),
                                      parent=self) if game_dir else False
            if ans:
                ok, how = P.launch_game(game_dir)
                if not ok:
                    messagebox.showerror('启动失败', '未能找到 Steam，请从 Steam 手动启动 Nientum。', parent=self)
            self._finish()
        def fail(err):
            self.busy = False
            self._log('❌ ' + err[0])
            self._log(err[1])
            self.next_btn.configure(state='normal', text='🚀 重新尝试生成', style='Teal.TButton')
            self.back_btn.configure(state='normal')
            messagebox.showerror('生成失败', err[0], parent=self)
        self.tr.run(work, on_log=self._log, on_done=done, on_error=fail)

    def _finish(self):
        try:
            self.destroy()
        except Exception:
            pass

    def destroy(self):
        self._stop_preview()
        try:
            if hasattr(self, 'tr'): self.tr.busy = False
        except Exception:
            pass
        try:
            parent = self.parent
            super().destroy()
        except Exception:
            pass
        try:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        except Exception:
            pass