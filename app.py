# -*- coding: utf-8 -*-
"""Nientum 曲工坊 —— 一体化自制曲制作/场景/谱面/部署/分享工具"""
import os, sys, json, time, copy, traceback, threading, subprocess
from PIL import Image, ImageDraw
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

APP_ROOT = os.path.dirname(os.path.abspath(__file__))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

from core import paths as P
from core import library as LIB, deploy as DP, pack as PK, pipeline as PL, scene as SM, chart as CH, audio_meta as AM, end_anim as EA
from ui_common import (C, apply_style, font, F_H2, F_SMALL, F_TINY, center_window, load_pix, photo_from_pil,
                       scroll_frame, run_async_dialog, clear_photo_cache, TaskRunner)
from ui_add_song import AddSongWizard
from ui_chart_editor import ChartEditor
from ui_scene_builder import SceneBuilder

AUDIO_EXTS = ('.mp3', '.flac', '.m4a', '.ogg', '.wav', '.opus', '.aac', '.wma')

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False
    DND_FILES = None


class ScenePicker(tk.Toplevel):
    """更换场景：官方 / 自动风格 / 自制 三选一"""
    def __init__(self, parent, meta, on_apply):
        super().__init__(parent)
        self.meta = meta; self.on_apply = on_apply
        self.title('更换场景 · ' + meta.get('title', ''))
        self.configure(bg=C['bg'])
        center_window(self, 1020, 720, parent)
        self.transient(parent); self.grab_set()
        cur = meta.get('scene') or {}
        mode0 = 'official' if cur.get('mode') == 'official' else ('custom' if cur.get('scene_id') else 'auto')
        self.mode = tk.StringVar(value=mode0)
        self.selected_official = int(cur.get('theme', 1)) if mode0 == 'official' else 1
        presets = SM.list_presets()
        self.preset_map = {}
        for p in presets:
            tag = '预设' if p.get('builtin', True) else '我的'
            self.preset_map['[%s] %s' % (tag, p['name'])] = p
        pid_now = cur.get('preset') or 'ocean_flower'
        self.selected_preset = pid_now
        self.user_cfg = cur.get('config') if cur.get('mode') != 'official' else None
        self.auto_result = {'preset': pid_now, 'reason': '保持当前自动匹配场景' if mode0 != 'official' else '', 'label': cur.get('name', ''), 'features': meta.get('features', {})}
        self.auto_preset = pid_now
        self._build()
        self._mode_changed()

    def _build(self):
        top = tk.Frame(self, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1); top.pack(fill='x')
        tk.Label(top, text='🎬 更换场景', font=(font(16)[0], 16, 'bold'), bg=C['panel'], fg=C['text']).pack(side='left', padx=14, pady=10)
        tk.Label(top, text='  三种方式：沿用官方本体场景 / 按歌曲风格自动生成 / 自己搭建', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        ttk.Button(top, text='取消', command=self.destroy).pack(side='right', padx=(4, 12))
        ttk.Button(top, text='✅ 应用所选场景', style='Accent.TButton', command=self._apply).pack(side='right')
        body = tk.Frame(self, bg=C['bg']); body.pack(fill='both', expand=True, padx=14, pady=10)
        left = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1, width=380)
        left.pack(side='left', fill='y'); left.pack_propagate(False)
        tk.Label(left, text='场景来源', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=12, pady=(10, 4))
        for val, text in [('official', '① 沿用游戏本体官方场景（9 主题）'), ('auto', '② 按歌曲风格自动匹配'), ('custom', '③ 自己制作 / 我的场景')]:
            ttk.Radiobutton(left, text=text, value=val, variable=self.mode, style='Panel.TRadiobutton', command=self._mode_changed).pack(anchor='w', padx=14, pady=5)
        self.opts = tk.Frame(left, bg=C['panel']); self.opts.pack(fill='both', expand=True, padx=10, pady=6)
        right = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        right.pack(side='left', fill='both', expand=True, padx=(12, 0))
        tk.Label(right, text='预览', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=12, pady=(10, 4))
        self.prev_lbl = tk.Label(right, bg='#1c2230'); self.prev_lbl.pack(padx=12, pady=4)
        self._ph = photo_from_pil(Image.new('RGB', (520, 292), (28, 34, 48)))
        self.prev_lbl.configure(image=self._ph)
        self.desc_lbl = tk.Label(right, text='', font=F_SMALL, bg=C['panel'], fg=C['text'], justify='left', wraplength=520, anchor='w')
        self.desc_lbl.pack(fill='x', padx=12, pady=6)

    def _mode_changed(self):
        for w in self.opts.winfo_children():
            w.destroy()
        m = self.mode.get()
        if m == 'official':
            groups = SM.official_scene_groups()
            self.o_lb = tk.Listbox(self.opts, height=22, font=font(9), bg='#fffdf9', fg=C['text'], selectbackground=C['accent_soft'], selectforeground=C['text'], activestyle='none', relief='flat', highlightthickness=1, highlightbackground=C['line'])
            self.o_lb.pack(fill='both', expand=True)
            self._o_idx = []
            for gname, items in groups.items():
                self.o_lb.insert('end', '▐ ' + gname); self._o_idx.append(None)
                for o in items:
                    self.o_lb.insert('end', '   %s  %s  · T%d' % (o['name'], o['name_en'], o['theme'])); self._o_idx.append(o)
            for i in range(self.o_lb.size()):
                if self._o_idx[i] is None: self.o_lb.itemconfigure(i, fg=C['accent'])
            self.o_lb.bind('<<ListboxSelect>>', self._on_official)
            self.o_lb.bind('<MouseWheel>', lambda e: self.o_lb.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
            for i, o in enumerate(self._o_idx):
                if o and o['theme'] == self.selected_official:
                    self.o_lb.selection_set(i); self.o_lb.see(i); break
        elif m == 'auto':
            tk.Label(self.opts, text='当前风格匹配：' + (self.auto_result.get('label', '') or self.auto_preset), font=F_SMALL, bg=C['panel'], fg=C['text'], wraplength=330, justify='left', anchor='w').pack(fill='x', pady=4)
            tk.Label(self.opts, text=self.auto_result.get('reason', ''), font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=330, justify='left', anchor='w').pack(fill='x', pady=2)
            self.a_cb = ttk.Combobox(self.opts, values=['%s — %s' % (p['name'], p['id']) for p in SM.list_presets() if p.get('builtin', True)], state='readonly', font=font(9))
            self.a_cb.pack(fill='x', pady=6)
            for p in SM.list_presets():
                if p.get('id') == self.auto_preset:
                    self.a_cb.set('%s — %s' % (p['name'], p['id'])); break
            self.a_cb.bind('<<ComboboxSelected>>', self._on_auto_sel)
            ttk.Button(self.opts, text='🔄 重新联网分析歌曲风格', command=self._reanalyze).pack(anchor='w', pady=4)
        else:
            self.c_cb = ttk.Combobox(self.opts, values=list(self.preset_map.keys()), state='readonly', font=font(9))
            self.c_cb.pack(fill='x', pady=4)
            self.c_cb.bind('<<ComboboxSelected>>', self._on_custom_sel)
            if self.user_cfg:
                self.c_cb.set('[我的] ' + self.user_cfg.get('name', '自定义场景'))
            elif self.preset_map:
                self.c_cb.current(0); self._on_custom_sel()
            b = tk.Frame(self.opts, bg=C['panel']); b.pack(anchor='w', pady=4)
            ttk.Button(b, text='🎨 打开场景搭建器', style='Teal.TButton', command=self._open_builder).pack(side='left')
            ttk.Button(b, text='编辑当前', command=self._edit_current).pack(side='left', padx=4)
            tk.Label(self.opts, text='素材库含大背景/跑道/底部/顶部/飘浮/光效六大类，支持导入图片与程序生成素材。', font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=330, justify='left').pack(anchor='w', pady=6)
        self._update_prev()

    def _on_official(self, e=None):
        sel = self.o_lb.curselection()
        if not sel: return
        o = self._o_idx[sel[0]]
        if o is None:
            for j in range(sel[0] + 1, len(self._o_idx)):
                if self._o_idx[j]:
                    self.o_lb.selection_clear(0, 'end'); self.o_lb.selection_set(j); o = self._o_idx[j]; break
        if o:
            self.selected_official = o['theme']; self._update_prev()

    def _on_auto_sel(self, e=None):
        t = self.a_cb.get()
        if ' — ' in t: self.auto_preset = t.split(' — ')[-1]
        self._update_prev()

    def _on_custom_sel(self, e=None):
        self.selected_preset_obj = self.preset_map.get(self.c_cb.get())
        self._update_prev()

    def _reanalyze(self):
        wav = os.path.join(LIB.song_dir(self.meta['id']), 'audio.wav')
        def work(log):
            res = PL.analyze_style(self.meta, wav, self.meta.get('style_text', ''))
            return res
        def done(res, top=None):
            self.auto_result = res; self.auto_preset = res.get('preset', 'ocean_flower')
            if self.mode.get() == 'auto':
                self._mode_changed()
            messagebox.showinfo('分析完成', '推荐场景：%s\n判断依据：%s' % (res.get('label', ''), res.get('reason', '')), parent=self)
        run_async_dialog(self, '重新分析歌曲风格', work, done, 520, 260)

    def _open_builder(self):
        base = copy.deepcopy(self.user_cfg or getattr(self, 'selected_preset_obj', None) or SM.get_preset('ocean_flower'))
        base['name'] = '我的场景 · ' + self.meta.get('title', '')
        def saved(sc):
            self.user_cfg = sc; self.mode.set('custom'); self._mode_changed()
            self.c_cb.set('[我的] ' + sc.get('name', ''))
            self._update_prev()
        SceneBuilder(self, initial_config=base, on_save=saved)

    def _edit_current(self):
        p = self.preset_map.get(self.c_cb.get())
        if not p: return
        base = copy.deepcopy(p)
        if base.get('builtin', True):
            base['name'] = '我的 · ' + base.get('name', '场景')
        def saved(sc):
            self.user_cfg = sc; self._mode_changed()
            self.c_cb.set('[我的] ' + sc.get('name', '')); self._update_prev()
        SceneBuilder(self, initial_config=base, on_save=saved)

    def _current_scene(self):
        m = self.mode.get()
        if m == 'official':
            return SM.official_by_theme(self.selected_official), True
        if m == 'auto':
            return SM.get_preset(self.auto_preset) or SM.get_preset('ocean_flower'), False
        return self.user_cfg or getattr(self, 'selected_preset_obj', None) or SM.get_preset('ocean_flower'), False

    def _update_prev(self):
        try:
            sc, is_off = self._current_scene()
            if is_off:
                im = PL._official_preview(sc).resize((520, 292), Image.LANCZOS)
                self.desc_lbl.configure(text='【官方原版场景】%s（%s · %s · Theme %d）\n%s\n将直接沿用官方原版背景、镜头与分镜表现；谱面只替换主题。' % (
                    sc['name'], sc['name_en'], sc['group'], sc['theme'], sc['desc']))
            else:
                tmp = os.path.join(P.RUNTIME_DIR, '_picker_prev.jpg')
                SM.render_preview(sc, tmp, size=(940, 528))
                im = Image.open(tmp).convert('RGB').resize((520, 292), Image.LANCZOS)
                self.desc_lbl.configure(text='【%s】%s\n%s' % ('自制场景' if not sc.get('builtin', True) or self.mode.get() == 'custom' else '自动风格预设', sc.get('name', ''), sc.get('desc', '')))
            ph = photo_from_pil(im, key='picker_%s_%s_%s_%d_%s' % (self.mode.get(), self.selected_official, self.auto_preset, int(time.time() * 10) % 1000000, sc.get('id', '')))
            self.prev_lbl.configure(image=ph); self.prev_lbl.image = ph
        except Exception as e:
            self.desc_lbl.configure(text='预览失败：' + str(e))

    def _apply(self):
        m = self.mode.get()
        if m == 'official':
            spec = {'mode': 'official', 'theme': int(self.selected_official)}
        elif m == 'auto':
            spec = {'mode': 'preset', 'preset': self.auto_preset}
        else:
            sc = self.user_cfg
            if not sc:
                sc = copy.deepcopy(getattr(self, 'selected_preset_obj', None) or SM.get_preset('ocean_flower'))
                if sc.get('builtin', True):
                    sc['name'] = '我的 · ' + sc.get('name', '场景')
            spec = {'mode': 'custom', 'config': sc}
        sid = self.meta['id']
        def work(log):
            return PL.set_song_scene(sid, spec, progress=log)
        def done(meta, top=None):
            if self.on_apply: self.on_apply(meta)
            messagebox.showinfo('场景已应用', '已更换为：%s\n如需让游戏内生效，请回主界面点击「部署并启动游戏」。' % (meta.get('scene', {}).get('name', '')), parent=self)
            self.destroy()
        run_async_dialog(self, '应用场景', work, done, 520, 300)


class MainApp:
    def __init__(self, root):
        self.root = root
        apply_style(root)
        root.title('Nientum 曲工坊 — 歌曲 · 谱面 · 场景 · 分享')
        center_window(root, 1320, 840)
        self.game_dir = P.detect_game_dir()
        self.songs = []
        self.sel_id = None
        self._drop_queue = []
        self._build_ui()
        self._setup_dnd()
        self.refresh()
        if not self.game_dir:
            self.root.after(500, self._ask_game_dir_first)

    # ---------------- UI ----------------
    def _build_ui(self):
        # 顶栏
        hdr = tk.Frame(self.root, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        hdr.pack(fill='x')
        left = tk.Frame(hdr, bg=C['panel']); left.pack(side='left', padx=16, pady=10)
        tk.Label(left, text='🎵 Nientum 曲工坊', font=(font(20)[0], 20, 'bold'), bg=C['panel'], fg=C['text']).pack(side='left')
        tk.Label(left, text='   拖入歌曲 → 自动生成双难度谱面 + 场景 → 装入游戏或打包分享', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left', pady=(8, 0))
        right = tk.Frame(hdr, bg=C['panel']); right.pack(side='right', padx=14)
        self.game_lbl = tk.Label(right, text='', font=F_TINY, bg=C['panel'], fg=C['sub'], justify='right')
        self.game_lbl.pack(side='left', padx=(0, 8))
        ttk.Button(right, text='📁 选择游戏目录', command=self._choose_game_dir).pack(side='left')

        # 工具栏
        tb = tk.Frame(self.root, bg=C['bg']); tb.pack(fill='x', padx=14, pady=(10, 6))
        ttk.Button(tb, text='＋ 添加歌曲（也可直接拖入）', style='Accent.TButton', command=self._add_song_dialog).pack(side='left')
        ttk.Button(tb, text='📦 导入分享包', command=self._import_pack).pack(side='left', padx=6)
        ttk.Button(tb, text='📤 导出所选分享包', command=self._export_selected).pack(side='left')
        ttk.Button(tb, text='▶ 部署并启动游戏', style='Teal.TButton', command=self._deploy_and_launch).pack(side='right')
        ttk.Button(tb, text='⏹ 恢复官方资源', command=self._restore_official).pack(side='right', padx=6)

        # 主体
        body = tk.Frame(self.root, bg=C['bg']); body.pack(fill='both', expand=True, padx=14, pady=(0, 6))
        # 左侧曲库
        lp = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1, width=390)
        lp.pack(side='left', fill='y'); lp.pack_propagate(False)
        lh = tk.Frame(lp, bg=C['panel']); lh.pack(fill='x', padx=12, pady=(10, 4))
        tk.Label(lh, text='📚 我的曲库', font=F_H2, bg=C['panel'], fg=C['text']).pack(side='left')
        self.count_lbl = tk.Label(lh, text='', font=F_SMALL, bg=C['panel'], fg=C['sub']); self.count_lbl.pack(side='right')
        self.slot_btn = ttk.Button(lh, text='🧩 槽位 2/2', width=10, command=self._open_slot_expand)
        self.slot_btn.pack(side='right', padx=(0, 6))
        self.slot_hint = tk.Label(lp, text='', font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=360, justify='left')
        self.slot_hint.pack(anchor='w', padx=12)
        self.list_sf, self.list_inner = scroll_frame(lp, bg=C['panel'])
        self.list_sf.pack(fill='both', expand=True, padx=6, pady=6)

        # 右侧详情
        rp = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        rp.pack(side='left', fill='both', expand=True, padx=(12, 0))
        self.detail = tk.Frame(rp, bg=C['panel']); self.detail.pack(fill='both', expand=True)

        # 底栏
        ft = tk.Frame(self.root, bg=C['bg']); ft.pack(fill='x', padx=16, pady=(0, 8))
        self.status_lbl = tk.Label(ft, text='就绪', font=F_SMALL, bg=C['bg'], fg=C['sub'], anchor='w')
        self.status_lbl.pack(side='left', fill='x', expand=True)
        tk.Label(ft, text='分享包格式 .nswpack · 对方用曲工坊导入即可游玩', font=F_TINY, bg=C['bg'], fg=C['sub']).pack(side='right')

    def _setup_dnd(self):
        if not HAS_DND:
            self.status_lbl.configure(text='提示：当前环境未启用拖拽扩展，请用「＋ 添加歌曲」按钮选择文件；拖拽功能在便携版中可用。')
            return
        try:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind('<<Drop>>', self._on_drop)
        except Exception as e:
            self.status_lbl.configure(text='拖拽注册失败：%s' % e)

    def _on_drop(self, event):
        try:
            paths = self.root.tk.splitlist(event.data)
        except Exception:
            paths = [event.data]
        files = [p for p in paths if p.lower().endswith(AUDIO_EXTS)]
        if not files:
            messagebox.showinfo('不支持的文件', '请拖入音频文件（mp3 / flac / m4a / ogg / wav 等）。', parent=self.root); return
        self._drop_queue.extend(files)
        if len(self._drop_queue) > 1:
            messagebox.showinfo('批量拖入', '共拖入 %d 首，将依次打开添加向导。' % len(self._drop_queue), parent=self.root)
        self._process_drop_queue()

    def _process_drop_queue(self):
        if not self._drop_queue:
            return
        fp = self._drop_queue.pop(0)
        wiz = AddSongWizard(self.root, fp, on_done=self._on_song_added)
        def on_destroy(e=None):
            if e.widget is wiz and self._drop_queue:
                self.root.after(200, self._process_drop_queue)
        wiz.bind('<Destroy>', on_destroy, add='+')

    def _on_song_added(self, meta):
        self.refresh(select_id=meta.get('id'))
        self.set_status('已添加并装入：%s — %s' % (meta.get('title', ''), meta.get('artist', '')))

    # ---------------- 槽位扩建 ----------------
    def _max_slots(self):
        s = P.load_settings()
        try:
            n = int(s.get('max_slots', 2))
        except Exception:
            n = 2
        n = max(2, min(8, n))
        borrow = [x for x in (s.get('slot_borrow') or []) if x]
        # 设置异常时自动回落到安全 2 槽（不会默默占用未选择的官方曲目）
        if n > 2 and len(borrow) != n - 2:
            n = 2
        return n

    def _open_slot_expand(self):
        # 槽位自定义扩建：默认 2 个安全隐藏槽（官方 30 首完全不动）；3~8 槽需玩家自行勾选要借用的官方曲目轨。
        # 借位期间被借用的官方曲会被自制曲替换并从选曲列表隐藏；恢复 2 槽后自动还原。
        s = P.load_settings()
        cur_n = self._max_slots()
        cur_borrow = [x for x in (s.get('slot_borrow') or []) if x][:max(0, cur_n - 2)]
        try:
            with open(os.path.join(P.TPL_DIR, 'official_tracks.json'), 'r', encoding='utf-8') as f:
                off_tracks = json.load(f)
        except Exception:
            off_tracks = []
        top = tk.Toplevel(self.root); top.title('🧩 曲目槽位 · 自定义扩建')
        top.configure(bg=C['panel']); center_window(top, 760, 690, self.root)
        top.transient(self.root); top.grab_set()
        tk.Label(top, text='🧩 曲目槽位 · 自定义扩建', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=18, pady=(12, 2))
        tk.Label(top, text='槽 1、2 永远使用两条官方隐藏测试轨（不改任何官方曲目）。需要更多槽位时，可把槽位上限扩建到 3~8 个：'
                           '第 3 槽起需要你亲自勾选要「借用」的官方曲目轨 —— 借位期间这些官方曲会被你的自制曲替换并从选曲列表暂时隐藏，'
                           '点「恢复 2 个安全槽位」或把槽位改回 2 后，官方曲会自动还原。',
                 font=F_SMALL, bg=C['panel'], fg=C['sub'], justify='left', wraplength=715).pack(anchor='w', padx=18, pady=(0, 6))
        row = tk.Frame(top, bg=C['panel']); row.pack(fill='x', padx=18, pady=(2, 2))
        tk.Label(row, text='槽位上限', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left')
        nv = tk.IntVar(value=cur_n)
        ttk.Spinbox(row, from_=2, to=8, width=4, textvariable=nv, font=font(10)).pack(side='left', padx=(6, 12))
        tk.Label(row, text='（2 = 安全模式；3~8 = 自定义扩建）', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        req_lbl = tk.Label(top, text='', font=font(10, True), bg=C['panel'], fg=C['accent'], anchor='w', justify='left')
        req_lbl.pack(fill='x', padx=18, pady=(4, 2))
        tk.Label(top, text='要借用的官方曲目（仅当槽位上限 >2 时需要勾选）', font=F_SMALL, bg=C['panel'], fg=C['text'], anchor='w').pack(fill='x', padx=18)
        outer, inner = scroll_frame(top); outer.pack(fill='both', expand=True, padx=18, pady=(2, 6))
        cb_vars = {}
        def selected_keys():
            return [k for k, v in cb_vars.items() if v.get()]
        def refresh_req(*args):
            try:
                n = max(2, min(8, int(nv.get())))
            except Exception:
                n = 2
            need = n - 2
            sel = len(selected_keys())
            if need <= 0:
                req_lbl.configure(text='当前为 2 个安全槽位（不会占用任何官方曲目）', fg=C['accent2'])
            else:
                ok = (sel == need)
                req_lbl.configure(text='扩建到 %d 个槽位：需勾选 %d 首官方曲目作为借位轨（已选 %d 首，%s）' % (
                    n, need, sel, '正好' if ok else ('还需 %d 首' % (need - sel) if sel < need else '多选了 %d 首' % (sel - need))),
                    fg=(C['accent2'] if ok else C['err']))
        for t in off_tracks:
            k = t.get('key', '')
            if not k: continue
            title = (t.get('title', '') + (' ' + t.get('suffix', '') if t.get('suffix') else '')).strip()
            var = tk.BooleanVar(value=(k in cur_borrow)); cb_vars[k] = var
            f = tk.Frame(inner, bg='#fbf8f2', highlightbackground=C['line'], highlightthickness=1); f.pack(fill='x', pady=2, padx=2)
            cb = tk.Checkbutton(f, variable=var, bg='#fbf8f2', activebackground='#fbf8f2', command=refresh_req)
            cb.pack(side='left', padx=(6, 0))
            tk.Label(f, text='%s  —  %s' % (title, t.get('artist', '')), font=font(9, True), bg='#fbf8f2', fg=C['text'], anchor='w').pack(side='left', padx=(2, 6))
            tk.Label(f, text='Lv.%s / %s · %s' % (t.get('diff0', '-'), t.get('diff1', '-'), k), font=F_TINY, bg='#fbf8f2', fg=C['sub'], anchor='e').pack(side='right', padx=(4, 8))
        nv.trace_add('write', refresh_req)
        refresh_req()
        btns = tk.Frame(top, bg=C['panel']); btns.pack(fill='x', padx=18, pady=(4, 10))
        def apply_cfg(n, borrow, msg):
            s2 = P.load_settings()
            s2['max_slots'] = int(n); s2['slot_borrow'] = list(borrow)
            P.save_settings(s2)
            active = [x for x in s2.get('active', []) if LIB.load_meta(x)][:int(n)]
            LIB.set_active(active)
            top.destroy()
            self.refresh(select_id=self.sel_id)
            self.set_status(msg)
            if self.game_dir and active:
                self._redeploy_bg(active, reason=msg)
        def do_restore():
            if not messagebox.askyesno('恢复 2 个安全槽位', '将把槽位上限恢复为 2 个安全隐藏槽，之前借用的官方曲目全部还原（超出的自制曲仍保留在曲库）。\n如当前有多于 2 首激活曲目，只会保留前 2 首继续装入。继续吗？', parent=top):
                return
            apply_cfg(2, [], '槽位已恢复为 2 个安全槽位')
        def do_save():
            try:
                n = max(2, min(8, int(nv.get())))
            except Exception:
                messagebox.showwarning('输入有误', '槽位上限请填 2~8 的整数。', parent=top); return
            sel = selected_keys()
            if n == 2:
                borrow = []
            else:
                if len(sel) != n - 2:
                    messagebox.showwarning('借用曲目数量不符', '扩建到 %d 个槽位需要恰好勾选 %d 首官方曲目（当前勾选 %d 首）。' % (n, n - 2, len(sel)), parent=top); return
                borrow = sel
            note = '' if n == 2 else ('（借用了 %d 首官方曲目；被借位的官方曲会暂时隐藏，恢复 2 槽自动还原）' % len(borrow))
            apply_cfg(n, borrow, '槽位已设置为 %d 个%s' % (n, note))
        ttk.Button(btns, text='♻ 恢复 2 个安全槽位', command=do_restore).pack(side='left')
        ttk.Button(btns, text='取消', command=top.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(btns, text='✓ 保存并重新部署', style='Accent.TButton', command=do_save).pack(side='right', padx=(6, 0))

    # ---------------- 曲库/详情 ----------------
    def refresh(self, select_id=None):
        self.songs = LIB.list_songs()
        s = P.load_settings()
        maxs = self._max_slots()
        active = [x for x in s.get('active', []) if any(m['id'] == x for m in self.songs)]
        if len(active) > maxs:
            active = active[:maxs]
        if not active and self.songs:
            # 默认装入最近的几首（数量随槽位设置）
            active = [m['id'] for m in self.songs[:maxs]][::-1]
            LIB.set_active(active)
        elif active != s.get('active', []):
            LIB.set_active(active)
        self.active = active
        self.count_lbl.configure(text='%d 首 · 已装 %d/%d' % (len(self.songs), len(active), maxs))
        try:
            borrow_n = max(0, maxs - 2)
            extra_txt = ('（含借用 %d 首官方曲目）' % borrow_n) if borrow_n else '（安全隐藏槽，不占官方曲）'
            self.slot_hint.configure(text='游戏内可同时装入 %d 首%s；点「装入槽位」轮换，点「🧩 槽位」可自定义扩建到 3~8 个。' % (maxs, extra_txt))
            self.slot_btn.configure(text=('🧩 槽位：%d 个' % maxs))
        except Exception:
            pass
        if select_id:
            self.sel_id = select_id
        if self.sel_id not in [m['id'] for m in self.songs]:
            self.sel_id = self.songs[0]['id'] if self.songs else None
        self.game_lbl.configure(text=('游戏目录：' + self.game_dir) if self.game_dir else '⚠ 尚未找到 Nientum 游戏目录，请点击右侧按钮选择')
        self._refresh_list()
        self._refresh_detail()

    def _refresh_list(self):
        clear_photo_cache('thumb_')
        for w in self.list_inner.winfo_children():
            w.destroy()
        if not self.songs:
            box = tk.Frame(self.list_inner, bg=C['panel']); box.pack(fill='both', expand=True, pady=70)
            tk.Label(box, text='🎧', font=(font(40)[0], 40), bg=C['panel'], fg=C['sub']).pack()
            tk.Label(box, text='把歌曲文件拖到这里', font=F_H2, bg=C['panel'], fg=C['text']).pack(pady=(6, 2))
            tk.Label(box, text='支持 mp3 / flac / m4a / ogg / wav\n拖入后自动识别歌名歌手封面，生成双难度谱面与场景并装入游戏', font=F_SMALL, bg=C['panel'], fg=C['sub'], justify='center').pack()
            return
        for m in self.songs:
            sid = m['id']; selected = (sid == self.sel_id); act = sid in self.active
            outer = tk.Frame(self.list_inner, bg=(C['accent'] if selected else C['line']), padx=(3 if selected else 0), pady=0)
            outer.pack(fill='x', padx=2, pady=4)
            card = tk.Frame(outer, bg=(C['sel'] if selected else '#fffdf9'))
            card.pack(fill='x', padx=(2 if selected else 1), pady=1)
            thumb_path = os.path.join(LIB.song_dir(sid), 'thumb.jpg')
            if not os.path.exists(thumb_path):
                thumb_path = os.path.join(LIB.song_dir(sid), 'cover.jpg')
            try:
                img = load_pix(thumb_path, size=(66, 66), key='thumb_%s_%d' % (sid, int(os.path.getmtime(thumb_path)) if os.path.exists(thumb_path) else 0), bg=(248, 243, 235))
            except Exception:
                img = None
            il = tk.Label(card, image=img, bg=card['bg']); il.image = img; il.pack(side='left', padx=(8, 8), pady=8)
            col = tk.Frame(card, bg=card['bg']); col.pack(side='left', fill='both', expand=True, pady=6)
            trow = tk.Frame(col, bg=card['bg']); trow.pack(fill='x')
            tk.Label(trow, text=m.get('title', ''), font=font(11, True), bg=card['bg'], fg=C['text'], anchor='w').pack(side='left')
            if act:
                slot_no = self.active.index(sid) + 1
                tk.Label(trow, text=' 槽%d' % slot_no, font=font(8, True), bg=C['accent2'], fg='#ffffff', padx=5, pady=0).pack(side='left', padx=5)
            tk.Label(col, text=m.get('artist', ''), font=F_SMALL, bg=card['bg'], fg=C['sub'], anchor='w').pack(fill='x')
            sc = (m.get('scene') or {}).get('name', '未设场景')
            tk.Label(col, text='Lv.%d / %d  ·  %.0fs  ·  %s' % (int(m.get('diff0', 0)), int(m.get('diff1', 0)), float(m.get('duration', 0)), sc[:12]), font=F_TINY, bg=card['bg'], fg=C['sub'], anchor='w').pack(fill='x')
            for w in (outer, card, il, col, trow):
                w.bind('<Button-1>', lambda e, sid=sid: self._select_song(sid))
            for ch in col.winfo_children():
                ch.bind('<Button-1>', lambda e, sid=sid: self._select_song(sid))

    def _select_song(self, sid):
        if sid == self.sel_id:
            return
        self.sel_id = sid
        self._refresh_list(); self._refresh_detail()

    def _refresh_detail(self):
        for w in self.detail.winfo_children():
            w.destroy()
        m = next((x for x in self.songs if x['id'] == self.sel_id), None)
        if not m:
            tk.Label(self.detail, text='左侧还没有歌曲\n\n点击上方「＋ 添加歌曲」，或把音乐文件直接拖进窗口', font=F_H2, bg=C['panel'], fg=C['sub'], justify='center').pack(expand=True)
            return
        sid = m['id']; sdir = LIB.song_dir(sid); act = sid in self.active
        top = tk.Frame(self.detail, bg=C['panel']); top.pack(fill='x', padx=20, pady=(16, 8))
        cover_path = os.path.join(sdir, 'cover.jpg')
        try:
            cimg = load_pix(cover_path, size=(150, 150), circle=True, key='cover_%s_%d' % (sid, int(os.path.getmtime(cover_path)) if os.path.exists(cover_path) else 0), bg=C['panel'])
        except Exception:
            cimg = None
        cl = tk.Label(top, image=cimg, bg=C['panel']); cl.image = cimg; cl.pack(side='left', padx=(0, 16))
        info = tk.Frame(top, bg=C['panel']); info.pack(side='left', fill='both', expand=True)
        tk.Label(info, text=m.get('title', ''), font=(font(18)[0], 18, 'bold'), bg=C['panel'], fg=C['text'], anchor='w').pack(fill='x')
        tk.Label(info, text=m.get('artist', '') + ('  ·  ' + m.get('album', '') if m.get('album') else ''), font=font(11), bg=C['panel'], fg=C['sub'], anchor='w').pack(fill='x', pady=(2, 4))
        scene = m.get('scene') or {}
        meta_txt = '时长 %.1fs   ·   BPM %.1f   ·   能量 %.2f / 明亮度 %.2f / %s   ·   封面来源 %s' % (
            float(m.get('duration', 0)), float(m.get('bpm', 120)), float((m.get('features') or {}).get('energy', 0.5)),
            float((m.get('features') or {}).get('brightness', 0.5)), '小调' if (m.get('features') or {}).get('minor') else '大调',
            {'embedded': '内嵌', 'itunes': '联网搜索', 'generated': '随机生成', 'local': '本地图片'}.get(m.get('cover_source'), str(m.get('cover_source'))))
        tk.Label(info, text=meta_txt, font=F_SMALL, bg=C['panel'], fg=C['sub'], anchor='w').pack(fill='x')
        tk.Label(info, text='场景：' + scene.get('name', '未设置') + ('  （官方原版）' if scene.get('mode') == 'official' else ('  （自动风格）' if scene.get('preset') else '  （自制）')), font=F_SMALL, bg=C['panel'], fg=C['accent2'] if act else C['sub'], anchor='w').pack(fill='x', pady=(2, 0))
        try:
            end_txt = '结束动画主角：' + EA.display_name(m, sdir)
        except Exception:
            end_txt = '结束动画主角：自动'
        tk.Label(info, text=end_txt, font=F_SMALL, bg=C['panel'], fg=C['sub'], anchor='w').pack(fill='x', pady=(1, 0))
        # 按钮区
        btns = tk.Frame(info, bg=C['panel']); btns.pack(fill='x', pady=(8, 0))
        ttk.Button(btns, text=('✓ 已装入槽%d（点击卸下）' % (self.active.index(sid) + 1)) if act else '＋ 装入游戏槽位', style=('Teal.TButton' if not act else 'TButton'),
                   command=lambda: self._toggle_active(sid)).pack(side='left', padx=(0, 5))
        ttk.Button(btns, text='🎼 Normal 谱面', command=lambda: self._open_editor(sid, 'normal')).pack(side='left', padx=5)
        ttk.Button(btns, text='🎼 Hard 谱面', command=lambda: self._open_editor(sid, 'hard')).pack(side='left', padx=5)
        btns2 = tk.Frame(self.detail, bg=C['panel']); btns2.pack(fill='x', padx=20, pady=(0, 4))
        ttk.Button(btns2, text='🎬 更换场景', command=lambda: self._change_scene(m)).pack(side='left', padx=(0, 5))
        ttk.Button(btns2, text='🏃 结束主角', command=lambda: self._open_end_character(m)).pack(side='left', padx=5)
        ttk.Button(btns2, text='🔄 重新生成谱面', command=lambda: self._regen_charts(sid)).pack(side='left', padx=5)
        ttk.Button(btns2, text='📤 导出分享包 (.nswpack)', command=lambda: self._export_songs([sid])).pack(side='left', padx=5)
        ttk.Button(btns2, text='🗑 删除', style='Danger.TButton', command=lambda: self._delete_song(sid)).pack(side='right')

        # 场景预览 + 谱面数据
        mid = tk.Frame(self.detail, bg=C['panel']); mid.pack(fill='both', expand=True, padx=20, pady=(8, 6))
        prevp = os.path.join(sdir, 'scene_preview.jpg')
        if os.path.exists(prevp):
            try:
                pimg = load_pix(prevp, size=(480, 270), key='prev_%s_%d' % (sid, int(os.path.getmtime(prevp))))
                pl = tk.Label(mid, image=pimg, bg='#1c2230'); pl.image = pimg; pl.pack(side='left', padx=(0, 16))
            except Exception:
                pass
        stcol = tk.Frame(mid, bg=C['panel']); stcol.pack(side='left', fill='both', expand=True)
        tk.Label(stcol, text='谱面数据（双难度）', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w')
        for diff, label, colr in [('normal', 'Normal 舒适', C['accent2']), ('hard', 'Hard 挑战', C['accent'])]:
            st = (m.get('stats') or {}).get(diff, {})
            box = tk.Frame(stcol, bg='#fbf8f2', highlightbackground=C['line'], highlightthickness=1); box.pack(fill='x', pady=4)
            tk.Label(box, text='%s   Lv.%d' % (label, int(m.get('diff%d' % (0 if diff == 'normal' else 1), 0))), font=font(10, True), bg='#fbf8f2', fg=colr, anchor='w').pack(fill='x', padx=8, pady=(4, 0))
            gv = st.get('verify') if isinstance(st.get('verify'), dict) else st
            bad_gaps = gv.get('gaps_bad') or st.get('gaps_bad') or st.get('gap_missing') or []
            if gv.get('gaps') is not None:
                gtxt = '缺口跳跃覆盖 %s/%s' % (gv.get('gaps_ok', '-'), gv.get('gaps', '-'))
            else:
                gtxt = '缺口跳跃覆盖 %s' % (st.get('gap_cover', '-').replace('/', ' / '),)
            if bad_gaps:
                gtxt += ' ⚠未覆盖 %s' % (bad_gaps,)
            tk.Label(box, text='音符 %s · 长按 %s · 双押 %s · 黄星 %s\n%s' % (st.get('notes', '-'), st.get('holds', '-'), st.get('chords', '-'), st.get('coins', '-'), gtxt),
                     font=F_SMALL, bg='#fbf8f2', fg=(C['err'] if bad_gaps else C['sub']), justify='left', anchor='w').pack(fill='x', padx=8, pady=(0, 5))
        tips = tk.Label(self.detail, text='提示：谱面编辑器支持官方全部音符（地面/空中单击、地面/跳跃长按、双押、黄星 Coin、MultiHit）、卡点波形与起音标记、节拍吸附与缺口自动补齐。修改后记得重新部署游戏。',
                        font=F_TINY, bg=C['panel'], fg=C['sub'], justify='left', wraplength=800, anchor='w')
        tips.pack(fill='x', padx=20, pady=(0, 10))

    # ---------------- 动作 ----------------
    def set_status(self, s):
        try: self.status_lbl.configure(text=s)
        except Exception: pass

    def _add_song_dialog(self):
        fp = filedialog.askopenfilename(parent=self.root, title='选择歌曲文件', filetypes=[('音频文件', '*.mp3;*.flac;*.m4a;*.ogg;*.wav;*.opus;*.aac;*.wma'), ('所有文件', '*.*')])
        if fp:
            AddSongWizard(self.root, fp, on_done=self._on_song_added)

    def _choose_game_dir(self):
        d = filedialog.askdirectory(parent=self.root, title='选择 Nientum 游戏目录（包含 Nientum.exe 的文件夹）', initialdir=self.game_dir or 'C:\\')
        if not d:
            return
        if not P.is_game_dir(d):
            messagebox.showerror('目录无效', '所选目录里没有 Nientum.exe，请选择游戏安装根目录（Steam: steamapps\\common\\Liora）。', parent=self.root); return
        s = P.load_settings(); s['game_dir'] = d; P.save_settings(s)
        self.game_dir = d
        self.set_status('已设置游戏目录：' + d)
        self.refresh()

    def _ask_game_dir_first(self):
        if messagebox.askyesno('未找到游戏', '没有自动检测到 Nientum 游戏目录。\n是否现在手动选择游戏目录？（选“否”可稍后在右上角设置）', parent=self.root):
            self._choose_game_dir()

    def _toggle_active(self, sid):
        active = list(self.active)
        maxs = self._max_slots()
        if sid in active:
            active.remove(sid)
        else:
            active.append(sid)
            if len(active) > maxs:
                active = active[-maxs:]
        LIB.set_active(active)
        self.refresh(select_id=sid)
        if self.game_dir and active:
            self._redeploy_bg(active, reason='槽位已更新')
        elif self.game_dir and not active:
            self.set_status('已卸下全部歌曲（游戏内仍保留上次部署，点击「恢复官方资源」可还原）')

    def _redeploy_bg(self, active, reason=''):
        gd = self.game_dir
        if not gd:
            return
        def work(log):
            DP.deploy_active(active_ids=active, game_dir=gd, progress=log)
            return True
        def done(res, top=None):
            self.refresh(select_id=self.sel_id)
            self.set_status('%s：已自动重新部署到游戏' % reason)
        def fail(err):
            messagebox.showerror('部署失败', err[0], parent=self.root)
        # 静默进度弹窗（自动关闭）
        top = tk.Toplevel(self.root); top.title('正在部署…'); top.configure(bg=C['panel']); center_window(top, 520, 260, self.root)
        top.transient(self.root); top.grab_set()
        tk.Label(top, text='正在部署到游戏…', font=F_H2, bg=C['panel'], fg=C['text']).pack(pady=(12, 4))
        txt = tk.Text(top, height=8, bg='#fbf8f2', fg=C['text'], font=font(9), relief='flat', wrap='word', padx=8, pady=6)
        txt.pack(fill='both', expand=True, padx=14, pady=6)
        tr = TaskRunner(top)
        def lg(s):
            txt.insert('end', str(s) + '\n'); txt.see('end')
        def fin(r):
            top.destroy(); done(r)
        def er(e):
            top.destroy(); fail(e)
        tr.run(work, on_log=lg, on_done=fin, on_error=er)

    def _deploy_and_launch(self):
        if not self.game_dir or not P.is_game_dir(self.game_dir):
            self._choose_game_dir()
            if not self.game_dir: return
        active = [x for x in self.active if LIB.load_meta(x)]
        if not active:
            maxs = self._max_slots()
            if self.songs:
                picks = [m['id'] for m in self.songs[:maxs]]
                active = picks[1:] + picks[:1] if len(picks) > 1 else picks
                LIB.set_active(active); self.refresh(select_id=self.sel_id)
            else:
                messagebox.showinfo('曲库为空', '还没有歌曲，请先添加或拖入一首歌。', parent=self.root); return
        gd = self.game_dir
        def work(log):
            DP.deploy_active(active_ids=active, game_dir=gd, progress=log)
            return True
        def done(res, top=None):
            self.set_status('部署完成，正在通过 Steam 启动游戏…')
            ok, how = P.launch_game(gd)
            if not ok:
                messagebox.showerror('启动失败', '未能找到 Steam，请确认已安装 Steam 并登录后手动从 Steam 启动 Nientum（AppID 2725250）。', parent=self.root)
        run_async_dialog(self.root, '部署到 Nientum 游戏', work, done, 560, 340)

    def _restore_official(self):
        if not self.game_dir:
            self._choose_game_dir(); return
        if not messagebox.askyesno('恢复官方资源', '将把游戏的 bundle/catalog 还原为官方原始版本（自制曲暂时不会出现在游戏里）。\n曲库和分享包不受影响，随时可重新部署。继续吗？', parent=self.root):
            return
        try:
            DP.restore_game(self.game_dir)
            self.set_status('已恢复官方资源（可随时重新点「部署并启动游戏」）')
            messagebox.showinfo('已恢复', '游戏已还原为官方原始资源。', parent=self.root)
        except Exception as e:
            messagebox.showerror('恢复失败', str(e), parent=self.root)

    def _open_editor(self, sid, diff):
        ChartEditor(self.root, sid, difficulty=diff, on_saved=self._on_chart_saved)

    def _on_chart_saved(self, meta):
        self.refresh(select_id=meta.get('id'))
        self.set_status('谱面已保存：%s（如需游戏内生效请重新部署）' % meta.get('title', ''))

    def _change_scene(self, meta):
        ScenePicker(self.root, meta, on_apply=self._on_scene_changed)

    def _on_scene_changed(self, meta):
        self.refresh(select_id=meta.get('id'))
        self.set_status('场景已更换：%s' % meta.get('scene', {}).get('name', ''))

    def _open_end_character(self, meta):
        sid = meta['id']; sdir = LIB.song_dir(sid)
        cur = meta.get('end_character') or 'auto'
        auto_id = EA.auto_pick(meta)
        presets = EA.list_presets()
        auto_name = next((p['name'] for p in presets if p['id'] == auto_id), auto_id)
        top = tk.Toplevel(self.root); top.title('结束动画主角 · ' + meta.get('title', ''))
        top.configure(bg=C['panel']); center_window(top, 720, 660, self.root)
        top.transient(self.root); top.grab_set()
        tk.Label(top, text='🏃 结束动画主角', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=18, pady=(12, 2))
        tk.Label(top, text='每首曲子结束时，由本曲主角沿跑道跑到右侧并起跳结算。\n自动模式会按歌名/歌手匹配：安达与岛村 → 岛村；死別 / GUMI → 绿发歌姬；其他 → 中性旅人。也可以指定预设，或上传一张角色图片（透明底 PNG 最佳，纯色底会自动抠掉）。',
                 font=F_SMALL, bg=C['panel'], fg=C['sub'], justify='left', wraplength=680).pack(anchor='w', padx=18, pady=(0, 6))
        var = tk.StringVar(value=cur if cur in ('auto', 'custom') or any(p['id'] == cur for p in presets) else 'auto')
        body = tk.Frame(top, bg=C['panel']); body.pack(fill='both', expand=True, padx=18, pady=4)
        def row(pid, value, title, desc, img_folder):
            rf = tk.Frame(body, bg='#fbf8f2', highlightbackground=C['line'], highlightthickness=1); rf.pack(fill='x', pady=3)
            tk.Radiobutton(rf, text='', variable=var, value=value, bg='#fbf8f2', activebackground='#fbf8f2').pack(side='left', padx=(6, 0))
            pv = os.path.join(img_folder, 'preview.jpg') if img_folder else ''
            if pv and os.path.exists(pv):
                try:
                    im = load_pix(pv, size=(168, 42), key='endpv_%s_%d' % (value, int(os.path.getmtime(pv))), bg='#fbf8f2')
                    il = tk.Label(rf, image=im, bg='#fbf8f2'); il.image = im; il.pack(side='left', padx=6, pady=3)
                except Exception:
                    pass
            tf = tk.Frame(rf, bg='#fbf8f2'); tf.pack(side='left', fill='x', expand=True, padx=6)
            tk.Label(tf, text=title, font=font(10, True), bg='#fbf8f2', fg=C['text'], anchor='w').pack(fill='x', pady=(4, 0))
            tk.Label(tf, text=desc, font=F_TINY, bg='#fbf8f2', fg=C['sub'], anchor='w', justify='left', wraplength=430).pack(fill='x')
        row('auto', 'auto', '自动匹配（推荐）', '按歌曲信息自动选择；当前会选：' + auto_name, '')
        for p in presets:
            row(p['id'], p['id'], p['name'], p['desc'], p['dir'])
        row('custom', 'custom', '自定义 · 玩家上传角色', '选择一张人物图片生成奔跑帧；会覆盖本曲之前的自定义帧', '')
        cbox = tk.Frame(body, bg=C['panel']); cbox.pack(fill='x', pady=(4, 2))
        cst = tk.Label(cbox, text=('当前已有自定义帧' if EA.has_frames(EA.custom_dir(sdir)) else '尚未上传自定义角色图'),
                       font=F_SMALL, bg=C['panel'], fg=C['sub'], anchor='w'); cst.pack(side='left')
        def pick_custom():
            fp = filedialog.askopenfilename(parent=top, title='选择角色图片（透明底 PNG 最佳）',
                                            filetypes=[('图片', '*.png;*.jpg;*.jpeg;*.webp;*.bmp'), ('所有文件', '*.*')])
            if not fp: return
            try:
                EA.install_custom_from_image(sdir, fp)
            except Exception as e:
                messagebox.showerror('生成失败', str(e), parent=top); return
            var.set('custom'); cst.configure(text='已生成自定义奔跑帧：' + os.path.basename(fp), fg=C['accent2'])
        ttk.Button(cbox, text='🖼 选择图片并生成奔跑帧…', command=pick_custom).pack(side='right')
        btns = tk.Frame(top, bg=C['panel']); btns.pack(fill='x', padx=18, pady=10)
        def apply():
            choice = var.get()
            if choice == 'custom' and not EA.has_frames(EA.custom_dir(sdir)):
                messagebox.showwarning('还没有自定义角色', '请先点击「选择图片并生成奔跑帧…」上传角色图片。', parent=top); return
            m2 = LIB.load_meta(sid) or dict(meta)
            m2['end_character'] = choice
            LIB.save_meta(m2)
            top.destroy()
            self.refresh(select_id=meta.get('id'))
            if sid in self.active and self.game_dir:
                self._redeploy_bg(list(self.active), reason='结束主角已更新')
            else:
                self.set_status('结束动画主角已设为：' + EA.display_name(m2, sdir) + '（部署后生效）')
        def cancel(): top.destroy()
        ttk.Button(btns, text='取消', command=cancel).pack(side='right', padx=6)
        ttk.Button(btns, text='✓ 保存', style='Accent.TButton', command=apply).pack(side='right', padx=6)

    def _regen_charts(self, sid):
        m = LIB.load_meta(sid)
        if not m: return
        # 选择 Normal / Hard 目标等级 + 确认覆盖
        top = tk.Toplevel(self.root); top.title('重新生成并精修谱面'); top.configure(bg=C['panel'])
        center_window(top, 480, 320, self.root); top.transient(self.root); top.grab_set()
        tk.Label(top, text='🎼 重新生成谱面 · 选择目标等级', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=18, pady=(14, 4))
        tk.Label(top, text='《%s》\n将按目标等级重新生成并精修「跑道（坡道/悬崖缺口）+ 两档谱面」，原有手工修改会被覆盖；场景不变。\n'
                           'Normal 区间 3~8（舒适简单）；Hard 区间 9~15（变化多更具挑战）。' % m.get('title', ''),
                 font=F_SMALL, bg=C['panel'], fg=C['sub'], justify='left', wraplength=440).pack(anchor='w', padx=18, pady=4)
        tv = (m.get('target_levels') or {})
        nv = tk.IntVar(value=max(3, min(8, int(tv.get('normal', 5) or 5))))
        hv = tk.IntVar(value=max(9, min(15, int(tv.get('hard', 11) or 11))))
        row = tk.Frame(top, bg=C['panel']); row.pack(anchor='w', padx=22, pady=10)
        tk.Label(row, text='Normal 目标等级', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left')
        ttk.Spinbox(row, from_=3, to=8, width=4, textvariable=nv, font=font(10)).pack(side='left', padx=(4, 14))
        tk.Label(row, text='Hard 目标等级', font=F_SMALL, bg=C['panel'], fg=C['text']).pack(side='left')
        ttk.Spinbox(row, from_=9, to=15, width=4, textvariable=hv, font=font(10)).pack(side='left', padx=4)
        def go():
            try:
                tn = max(3, min(8, int(nv.get()))); th = max(9, min(15, int(hv.get())))
            except Exception:
                messagebox.showwarning('输入有误', '请输入 3~8 与 9~15 的整数等级', parent=top); return
            top.destroy()
            self._run_regen_charts(sid, m, tn, th)
        def cancel(): top.destroy()
        btns = tk.Frame(top, bg=C['panel']); btns.pack(pady=10)
        ttk.Button(btns, text='取消', command=cancel).pack(side='left', padx=6)
        ttk.Button(btns, text='🚀 按此等级重新生成', style='Accent.TButton', command=go).pack(side='left', padx=6)

    def _run_regen_charts(self, sid, m, target_normal, target_hard):
        sdir = LIB.song_dir(sid); wav = os.path.join(sdir, 'audio.wav')
        theme = int(m.get('scene', {}).get('theme', 1)) if m.get('scene', {}).get('mode') == 'official' else 1
        def work(log):
            log('目标等级：Normal Lv.%d / Hard Lv.%d；重新生成跑道与谱面…' % (target_normal, target_hard))
            res = CH.generate_pair(wav, sdir, m.get('title', ''), theme=theme, progress=log,
                                   target_normal=target_normal, target_hard=target_hard)
            CH.build_wave_cache(wav, os.path.join(sdir, 'wave.json'))
            mm = LIB.load_meta(sid)
            mm['bpm'] = res['features'].get('bpm', mm.get('bpm', 120))
            mm['features'] = res['features']
            mm['target_levels'] = {'normal': int(target_normal), 'hard': int(target_hard)}
            for diff in ('normal', 'hard'):
                st = dict(res[diff]); st.pop('path', None); st.pop('refine', None)
                mm.setdefault('stats', {})[diff] = st
                if diff == 'normal': mm['diff0'] = int(res[diff].get('level', 6))
                else: mm['diff1'] = int(res[diff].get('level', 12))
            LIB.save_meta(mm)
            return mm
        def done(meta, top=None):
            self.refresh(select_id=sid)
            self.set_status('谱面已重新生成：%s（Normal Lv.%d / Hard Lv.%d，请重新部署游戏）' % (meta.get('title', ''), meta.get('diff0', 0), meta.get('diff1', 0)))
            messagebox.showinfo('完成', '两档谱面与跑道已重新生成：\nNormal Lv.%s（目标 %d）\nHard Lv.%s（目标 %d）\n\n如需游戏内生效，请点击「部署并启动游戏」。' % (
                meta.get('diff0', '?'), target_normal, meta.get('diff1', '?'), target_hard), parent=self.root)
        run_async_dialog(self.root, '重新生成并精修谱面', work, done, 640, 420)

    def _export_selected(self):
        if not self.sel_id:
            messagebox.showinfo('未选择歌曲', '请先在左侧选择要导出的歌曲。', parent=self.root); return
        self._export_songs([self.sel_id])

    def _export_songs(self, ids):
        if not ids:
            return
        m = LIB.load_meta(ids[0]) or {}
        default = '%s.nswpack' % (m.get('title', 'song'))
        out = filedialog.asksaveasfilename(parent=self.root, title='保存分享包', defaultextension='.nswpack', initialfile=default, initialdir=P.EXPORT_DIR, filetypes=[('曲工坊分享包', '*.nswpack')])
        if not out:
            return
        def work(log):
            return PK.export_pack(ids, out_path=out, progress=log)
        def done(path, top=None):
            self.set_status('分享包已导出：' + path)
            if messagebox.askyesno('导出成功', '分享包已生成：\n%s\n\n大小 %.1f MB\n把文件发给别人，对方用曲工坊「导入分享包」即可游玩。\n\n是否打开所在文件夹？' % (path, os.path.getsize(path) / 1048576.0), parent=self.root):
                try: os.startfile(os.path.dirname(path))
                except Exception: pass
        run_async_dialog(self.root, '打包分享文件（.nswpack）', work, done, 560, 320)

    def _import_pack(self):
        fp = filedialog.askopenfilename(parent=self.root, title='选择 .nswpack 分享包', filetypes=[('曲工坊分享包', '*.nswpack'), ('所有文件', '*.*')])
        if not fp:
            return
        def work(log):
            return PK.import_pack(fp, progress=log)
        def done(metas, top=None):
            if metas:
                self.refresh(select_id=metas[0].get('id'))
                self.set_status('已导入 %d 首歌曲：%s' % (len(metas), '、'.join(x.get('title', '') for x in metas)))
                messagebox.showinfo('导入成功', '已导入 %d 首歌曲：\n%s\n\n已自动出现在左侧曲库（如槽位有空会自动装入，否则点击「装入游戏槽位」）。' % (len(metas), '\n'.join('· %s — %s' % (x.get('title', ''), x.get('artist', '')) for x in metas)), parent=self.root)
            else:
                messagebox.showwarning('导入结果', '分享包里没有可用歌曲。', parent=self.root)
        run_async_dialog(self.root, '导入分享包', work, done, 560, 300)

    def _delete_song(self, sid):
        m = LIB.load_meta(sid) or {}
        if not messagebox.askyesno('删除歌曲', '确定从曲库删除《%s》吗？\n（歌曲文件、谱面、场景数据都会从曲库移除，无法恢复；已导出的分享包不受影响）' % m.get('title', ''), parent=self.root):
            return
        was_active = sid in self.active
        LIB.delete_song(sid)
        self.sel_id = None
        self.refresh()
        self.set_status('已删除：' + m.get('title', ''))
        if was_active and self.game_dir and self.active:
            self._redeploy_bg(self.active, reason='删除后更新')


def main():
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    app = MainApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()