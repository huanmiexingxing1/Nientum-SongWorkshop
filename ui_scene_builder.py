# -*- coding: utf-8 -*-
"""场景搭建器：素材库分类浏览、导入/生成素材、图层编辑、实时预览、保存到场景预设"""
import os, json, copy, random, tempfile, math
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog, colorchooser
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
from core import scene as SM
from core import paths as P
from ui_common import C, font, F_H2, F_SMALL, F_TINY, center_window, load_pix, photo_from_pil, scroll_frame

CATS = [('all', '全部分类'), ('backgrounds', '🖼 大背景'), ('terrains', '🛣 跑道/地形'),
        ('bottoms', '🌿 底部物件（海草/花丛）'), ('tops', '⛓ 顶部悬垂物件'), ('floaters', '❄ 飘浮粒子'), ('fx', '✨ 光效')]
CAT_NAME = dict(CATS)
DEFAULT_KIND = {'bottoms': 'sway', 'tops': 'sway', 'floaters': 'drift', 'fx': 'glow'}

_preview_imgs = {}
_mat_cache = {}


def _mat_img(mid, size=None):
    key = (mid, size)
    if key in _mat_cache:
        return _mat_cache[key]
    p = SM.material_path(mid)
    if not p or not os.path.exists(p):
        return None
    im = Image.open(p).convert('RGBA')
    if size:
        im.thumbnail(size, Image.LANCZOS)
    _mat_cache[key] = im
    return im


def fast_preview(cfg, size=(660, 372), t=0.0):
    """轻量场景预览（用于搭建器实时编辑）。"""
    W, H = size
    bgp = SM.material_path(cfg.get('background', ''))
    if bgp and os.path.exists(bgp):
        bg = Image.open(bgp).convert('RGB')
        bw, bh = bg.size
        ratio = max(W / float(bw), H / float(bh))
        bg = bg.resize((int(bw * ratio) + 1, int(bh * ratio) + 1), Image.LANCZOS)
        x0 = int((bg.width - W) * 0.35); y0 = int((bg.height - H) * 0.5)
        canvas = bg.crop((x0, y0, x0 + W, y0 + H)).convert('RGBA')
    else:
        canvas = Image.new('RGBA', (W, H), (28, 34, 48, 255))
    # 地形缩略图铺底
    tid = cfg.get('terrain') or 'official_default'
    tp = os.path.join(SM.terrain_dir(tid), 'preview.jpg')
    if tid == 'official_default' or not os.path.exists(tp):
        tp = os.path.join(SM.terrain_dir('ocean_sand'), 'preview.jpg')
    if os.path.exists(tp):
        try:
            tm = Image.open(tp).convert('RGBA')
            tw = W; th = max(40, int(tm.height * tw / float(tm.width) * 0.9))
            tm = tm.resize((tw, th), Image.LANCZOS)
            canvas.alpha_composite(tm, (0, H - th))
        except Exception:
            pass
    rnd = random.Random(20261227)
    layers = list(cfg.get('layers', []))
    # 按 order 排序
    def order_key(l):
        return (l.get('order', 10), 0 if l.get('layer') != 'front' else 1)
    layers.sort(key=order_key)
    for l in layers:
        spr = l.get('sprite'); im = _mat_img(spr)
        if im is None:
            continue
        spring = float(l.get('speed', l.get('vx', l.get('riseSpeed', 0.5))) or 0.5)
        kind = l.get('kind', 'drift')
        if kind == 'parade':
            # 官方滚动横条：按 stripH（屏幕高 10.8 世界单位）换算像素并镜像无缝平铺
            strip_h = float(l.get('stripH', 2.8) or 2.8)
            ppu = H / 10.8
            sh = max(4, int(round(strip_h * ppu)))
            sw = max(4, int(round(sh * im.width / float(max(1, im.height)))))
            ss = im.resize((sw, sh), Image.LANCZOS)
            mir = ss.transpose(Image.FLIP_LEFT_RIGHT)
            piv = l.get('pivot', 'bottom')
            yw = float(l.get('y', 4.9 if piv == 'top' else (-4.6 if piv == 'bottom' else 0.0)))
            top_w = yw if piv == 'top' else ((yw + strip_h) if piv == 'bottom' else (yw + strip_h * 0.5))
            ytop = int(round((5.4 - top_w) / 10.8 * H))
            n = max(1, W // max(1, sw) + 2)
            ox = -int(round((float(l.get('speed', 0.8)) * 20) % max(1, sw)))
            for i in range(n):
                tile = ss if i % 2 == 0 else mir
                x = ox + i * sw
                x0 = max(0, x); x1 = min(W, x + sw)
                if x1 <= x0:
                    continue
                t = tile.crop((x0 - x, 0, x1 - x, sh))
                yy0 = max(0, ytop); yy1 = min(H, ytop + sh)
                if yy1 > yy0:
                    t = t.crop((0, yy0 - ytop, t.width, yy1 - ytop))
                    canvas.alpha_composite(t, (x0, yy0))
            continue
        if l.get('kind') == 'drift':
            spring = abs(float(l.get('vx', 0.4) or 0.4))
        cnt = int(l.get('count', 8))
        scmin = float(l.get('scaleMin', 0.4)); scmax = float(l.get('scaleMax', scmin))
        amin = float(l.get('alphaMin', 0.8)); amax = float(l.get('alphaMax', amin))
        for i in range(cnt):
            r = random.Random(hash(spr) & 0xffff + i * 7919)
            if kind == 'ray':
                xf = l.get('xMin', -6) + (l.get('xMax', 3) - l.get('xMin', -6)) * (i + 0.5) / max(1, cnt)
                xx = (xf + 9.5) / 19.0 * W; yy = H * (0.5 - float(l.get('y', 1.8)) / 11.0)
                sc = (scmin + scmax) / 2 * 0.25
                ang = -float(l.get('rot', 4)) - 18
            elif kind == 'sway':
                xf = l.get('xMin', -9) + (l.get('xMax', 9) - l.get('xMin', -9)) * (i + 0.5) / max(1, cnt)
                xx = (xf + 9.5) / 19.0 * W + (spring * 12)
                if l.get('pivot') == 'top':
                    yy = H * (1.0 - (float(l.get('y', 5.15)) + 5.5) / 11.0)
                else:
                    yy = H * (1.0 - (float(l.get('y', -5.28)) + 5.6) / 11.0) - H * 0.03
                sc = ((scmin + scmax) / 2) * 0.42
                ang = 0
            elif kind == 'sparkle':
                xf = r.uniform(l.get('xMin', -9), l.get('xMax', 9)); yf = r.uniform(l.get('yMin', -4.2), l.get('yMax', 4.5))
                xx = (xf + 9.5) / 19.0 * W; yy = H * (0.5 - yf / 10.5)
                sc = ((scmin + scmax) / 2) * 0.5
                ang = 0
            else:
                xf = r.uniform(l.get('xMin', -9), l.get('xMax', 9))
                if l.get('spreadY'):
                    yf = r.uniform(l.get('yMin', -4.2), l.get('yMax', 4.5))
                elif kind == 'rise':
                    yf = l.get('y', -4.8) + r.uniform(-0.4, 3.5)
                else:
                    yf = l.get('y', 0) + r.uniform(-0.5, 0.5)
                xx = (xf + 9.5) / 19.0 * W; yy = H * (0.5 - yf / 10.5)
                if l.get('pivot') == 'top':
                    yy = H * (1.0 - (float(l.get('y', 5.16)) + 5.5) / 11.0)
                elif l.get('pivot') == 'bottom':
                    yy = H * (1.0 - (float(l.get('y', -5.28)) + 5.6) / 11.0) - H * 0.03
                sc = ((scmin + scmax) / 2) * 0.42
                ang = r.uniform(-20, 20) if kind == 'drift' else 0
            w = max(4, int(im.width * sc)); h = max(4, int(im.height * sc))
            if w > W * 2 or h > H * 2.4:
                k = min(W * 2 / float(w), H * 2.4 / float(h))
                w = max(4, int(w * k)); h = max(4, int(h * k))
            try:
                part = im.resize((w, h), Image.LANCZOS)
                if ang:
                    part = part.rotate(ang, expand=True, resample=Image.BICUBIC)
                alpha = (amin + amax) * 0.5 * 0.88
                if alpha < 0.99:
                    a = part.split()[-1].point(lambda v: int(v * alpha))
                    part.putalpha(a)
                px = int(max(-part.width * 0.8, min(W - part.width * 0.2, xx - part.width // 2)))
                py = int(max(-part.height * 0.7, min(H - part.height * 0.25, yy - part.height // 2)))
                canvas.alpha_composite(part, (max(0, px), max(0, py)))
            except Exception:
                pass
    # 顶部/底部安全遮罩 + 小角色剪影
    d = ImageDraw.Draw(canvas, 'RGBA')
    d.rectangle([0, 0, W, 3], fill=(255, 255, 255, 40))
    # 小角色剪影
    cx = int(W * 0.42); cy = int(H * 0.62)
    d.ellipse([cx - 12, cy - 22, cx + 12, cy + 4], fill=(255, 255, 255, 215))
    d.polygon([(cx - 12, cy + 2), (cx + 12, cy + 2), (cx + 18, cy + 38), (cx - 20, cy + 38)], fill=(255, 255, 255, 205))
    d.rectangle([cx - 14, cy - 30, cx + 14, cy - 20], fill=(201, 79, 109, 255))
    d.text((12, H - 20), 'PREVIEW  (background & items scroll in game)', fill=(255, 255, 255, 190))
    return canvas.convert('RGB')


class SceneBuilder(tk.Toplevel):
    def __init__(self, parent, initial_config=None, on_save=None, title='场景搭建器'):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=C['bg'])
        center_window(self, 1250, 790, parent)
        self.transient(parent)
        self.on_save_cb = on_save
        self.cfg = copy.deepcopy(initial_config) if initial_config else SM.get_preset('ocean_flower')
        if not self.cfg:
            self.cfg = SM.make_custom_scene('我的场景', 'ocean_flower', 'ocean_sand', 0.6, [])
        self.cfg.setdefault('layers', [])
        self.cfg['layers'] = [l for l in self.cfg['layers'] if l.get('sprite')]
        self.sel_cat = 'all'
        self.sel_mat = None
        self.sel_layer = None
        self._preview_job = None
        self._slider_lock = False
        self._build_ui()
        self._refresh_mats()
        self._refresh_layers()
        self._refresh_meta()
        self.after(80, self._update_preview)
        self.protocol('WM_DELETE_WINDOW', self.destroy)

    # ---------- UI ----------
    def _build_ui(self):
        top = tk.Frame(self, bg=C['bg']); top.pack(fill='x', padx=14, pady=(10, 6))
        tk.Label(top, text='🎨 场景搭建器', font=(font(16)[0], 16, 'bold'), bg=C['bg'], fg=C['text']).pack(side='left')
        tk.Label(top, text='  选择大背景与跑道 → 从左侧素材库添加物件/粒子/光效 → 右侧调节参数', font=font(9), bg=C['bg'], fg=C['sub']).pack(side='left', padx=8)
        ttk.Button(top, text='取消', command=self.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(top, text='💾 保存并应用场景', style='Accent.TButton', command=self._save).pack(side='right')

        body = tk.Frame(self, bg=C['bg']); body.pack(fill='both', expand=True, padx=14, pady=(0, 12))
        # 左：素材库
        left = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1, width=260)
        left.pack(side='left', fill='y'); left.pack_propagate(False)
        tk.Label(left, text='素材库', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=10, pady=(8, 2))
        self.cat_var = tk.StringVar(value='全部分类')
        self.cat_cb = ttk.Combobox(left, textvariable=self.cat_var, values=[n for _, n in CATS], state='readonly', font=font(9))
        self.cat_cb.pack(fill='x', padx=10, pady=4)
        self.cat_cb.bind('<<ComboboxSelected>>', self._on_cat)
        # 来源筛选：全部 / 内置自制 / 9 套官方原版主题 / 玩家导入
        self.src_list = [('全部来源', None), ('内置/自制素材', 'builtin'), ('玩家导入', 'custom')]
        for t, g, cn, en, desc in SM.OFFICIAL_SCENES:
            self.src_list.append(('官方·%s' % cn, 'official:%d' % t))
        self.src_var = tk.StringVar(value='全部来源')
        self.src_cb = ttk.Combobox(left, textvariable=self.src_var, values=[x[0] for x in self.src_list], state='readonly', font=font(9))
        self.src_cb.pack(fill='x', padx=10, pady=(0, 4))
        self.src_cb.bind('<<ComboboxSelected>>', lambda e: self._refresh_mats())
        self.load_theme_btn = ttk.Button(left, text='⚡ 一键载入官方主题整套素材', command=self._load_official_theme)
        self.load_theme_btn.pack(fill='x', padx=10, pady=(0, 4))
        sf, self.mat_inner = scroll_frame(left, bg=C['panel'])
        sf.pack(fill='both', expand=True, padx=4, pady=4)
        btnrow = tk.Frame(left, bg=C['panel']); btnrow.pack(fill='x', padx=8, pady=(2, 8))
        ttk.Button(btnrow, text='＋ 导入图片…', command=self._import_image).pack(side='left', fill='x', expand=True, padx=(0, 3))
        ttk.Button(btnrow, text='✨ 生成素材…', command=self._gen_material).pack(side='left', fill='x', expand=True)
        tk.Label(left, text='支持 PNG/JPG 透明底贴图；导入后自动分类存储', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(anchor='w', padx=10, pady=(0, 6))

        # 中：预览
        mid = tk.Frame(body, bg=C['bg'])
        mid.pack(side='left', fill='both', expand=True, padx=10)
        self.preview_lbl = tk.Label(mid, bg='#1c2230', bd=0)
        self.preview_lbl.pack(pady=(4, 8))
        meta = tk.Frame(mid, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1)
        meta.pack(fill='x', pady=(0, 6))
        row = tk.Frame(meta, bg=C['panel']); row.pack(fill='x', padx=10, pady=6)
        tk.Label(row, text='场景名称', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        self.name_var = tk.StringVar(value=self.cfg.get('name', '我的场景'))
        ttk.Entry(row, textvariable=self.name_var, width=22, font=font(10)).pack(side='left', padx=6)
        tk.Label(row, text='背景滚动', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left', padx=(10, 2))
        self.bg_scroll_var = tk.DoubleVar(value=float(self.cfg.get('bgScroll', 0.6)))
        ttk.Scale(row, from_=0.0, to=2.0, variable=self.bg_scroll_var, length=110, command=lambda v: self._schedule_preview()).pack(side='left')
        self.breath_var = tk.BooleanVar(value=bool(self.cfg.get('bgBreathing', True)))
        ttk.Checkbutton(row, text='背景呼吸/轻晃', variable=self.breath_var, command=self._schedule_preview).pack(side='left', padx=6)
        row2 = tk.Frame(meta, bg=C['panel']); row2.pack(fill='x', padx=10, pady=(0, 8))
        tk.Label(row2, text='跑道地形', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        terrs = SM.entries('terrains')
        self.terr_map = {('%s（%s）' % (e['name'], e['id'])): e['id'] for e in terrs}
        self.terr_var = tk.StringVar()
        cur_t = self.cfg.get('terrain', 'official_default')
        for label, tid in self.terr_map.items():
            if tid == cur_t:
                self.terr_var.set(label)
        self.terr_cb = ttk.Combobox(row2, textvariable=self.terr_var, values=list(self.terr_map.keys()), state='readonly', font=font(9), width=36)
        self.terr_cb.pack(side='left', padx=6)
        self.terr_cb.bind('<<ComboboxSelected>>', lambda e: self._schedule_preview())
        tk.Label(row2, text='（选择「原版地形」时跟随官方场景）', font=F_TINY, bg=C['panel'], fg=C['sub']).pack(side='left')
        tip = tk.Label(mid, text='小提示：官方原版场景（9 个自由演奏可用主题）请在「更换场景 → 沿用官方场景」中选择；这里搭建的是完全自定义场景。',
                       font=F_TINY, bg=C['bg'], fg=C['sub'])
        tip.pack(anchor='w')

        # 右：图层与参数
        right = tk.Frame(body, bg=C['panel'], highlightbackground=C['line'], highlightthickness=1, width=310)
        right.pack(side='right', fill='y'); right.pack_propagate(False)
        tk.Label(right, text='场景图层', font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=10, pady=(8, 2))
        self.layer_lb = tk.Listbox(right, height=8, font=font(9), bg='#fffdf9', fg=C['text'], selectbackground=C['accent_soft'], selectforeground=C['text'], activestyle='none', relief='flat', highlightthickness=1, highlightbackground=C['line'])
        self.layer_lb.pack(fill='x', padx=10, pady=4)
        self.layer_lb.bind('<<ListboxSelect>>', self._on_layer_select)
        lbr = tk.Frame(right, bg=C['panel']); lbr.pack(fill='x', padx=10, pady=(0, 4))
        ttk.Button(lbr, text='▲ 上移', width=7, command=lambda: self._move_layer(-1)).pack(side='left')
        ttk.Button(lbr, text='▼ 下移', width=7, command=lambda: self._move_layer(1)).pack(side='left', padx=4)
        ttk.Button(lbr, text='🗑 删除', width=7, command=self._del_layer).pack(side='left')
        ttk.Button(lbr, text='复制', width=5, command=self._dup_layer).pack(side='left', padx=4)

        self.param_frame = tk.Frame(right, bg=C['panel']); self.param_frame.pack(fill='both', expand=True, padx=10, pady=4)
        tk.Label(self.param_frame, text='选中图层后可在这里调节数量、大小、速度、摆动、透明度', font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=280, justify='left').pack(anchor='w', pady=4)
        self.p_count = tk.IntVar(value=10); self.p_size = tk.DoubleVar(value=0.4); self.p_speed = tk.DoubleVar(value=0.6)
        self.p_sway = tk.DoubleVar(value=3.0); self.p_alpha = tk.DoubleVar(value=0.85); self.p_y = tk.DoubleVar(value=0.0)
        self._make_slider('数量', self.p_count, 1, 40, 1, True)
        self._make_slider('大小', self.p_size, 0.05, 2.0, 0.01, False)
        self._make_slider('速度/滚动', self.p_speed, 0.0, 2.5, 0.01, False)
        self._make_slider('摆动/浮动幅度', self.p_sway, 0.0, 10.0, 0.1, False)
        self._make_slider('不透明度', self.p_alpha, 0.1, 1.0, 0.01, False)
        self._make_slider('高度位置（底部物件/粒子用）', self.p_y, -6.5, 6.5, 0.05, False)
        self.front_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.param_frame, text='前景层（盖在角色前方）', variable=self.front_var, command=self._apply_params).pack(anchor='w', pady=(4, 0))
        self.pivot_var = tk.StringVar(value='auto')
        pw = tk.Frame(self.param_frame, bg=C['panel']); pw.pack(anchor='w', pady=2)
        tk.Label(pw, text='锚点', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        for txt, val in [('自动', 'auto'), ('底部', 'bottom'), ('顶部', 'top'), ('中心', 'center')]:
            ttk.Radiobutton(pw, text=txt, value=val, variable=self.pivot_var, command=self._apply_params).pack(side='left', padx=2)

    def _make_slider(self, label, var, lo, hi, res, integer):
        f = tk.Frame(self.param_frame, bg=C['panel']); f.pack(fill='x', pady=2)
        top = tk.Frame(f, bg=C['panel']); top.pack(fill='x')
        tk.Label(top, text=label, font=F_SMALL, bg=C['panel'], fg=C['sub']).pack(side='left')
        val_lbl = tk.Label(top, text='', font=F_SMALL, bg=C['panel'], fg=C['accent'])
        val_lbl.pack(side='right')

        def fmt(v):
            return str(int(round(float(v)))) if integer else ('%.2f' % float(v))

        def on_change(v):
            try:
                val_lbl.configure(text=fmt(v))
            except Exception:
                pass
            self._apply_params()
        sc = ttk.Scale(f, from_=lo, to=hi, variable=var, command=on_change)
        sc.pack(fill='x')
        f._val_lbl = val_lbl; f._fmt = fmt

    def _refresh_meta(self):
        pass

    def _on_cat(self, e=None):
        name = self.cat_var.get()
        for k, v in CATS:
            if v == name:
                self.sel_cat = k; break
        self._refresh_mats()

    def _src_match(self, e):
        sel = dict((lbl, key) for lbl, key in self.src_list).get(self.src_var.get())
        if sel is None:
            return True
        official = bool(e.get('official'))
        if sel == 'builtin':
            return (not official) and (not e.get('custom'))
        if sel == 'custom':
            return bool(e.get('custom')) or str(e.get('tags', '')).find('自定义') >= 0
        if str(sel).startswith('official:'):
            theme = int(str(sel).split(':')[1])
            src_name = SM.OFFICIAL_THEME_SRC.get(theme, '')
            return official and (e.get('src') == 'official:' + src_name or str(e.get('id', '')).startswith(SM.OFFICIAL_THEME_TID.get(theme, '###') + '_'))
        return True

    def _load_official_theme(self):
        """一键把所选官方主题的大背景 + 官方地形 + 全部原版滚动横条/物件载入当前场景。"""
        cur = dict((lbl, key) for lbl, key in self.src_list).get(self.src_var.get())
        theme = None
        if cur and str(cur).startswith('official:'):
            theme = int(str(cur).split(':')[1])
        if theme is None:
            # 弹窗选择官方主题
            win = tk.Toplevel(self); win.title('载入官方原版主题'); win.configure(bg=C['panel']); center_window(win, 380, 430, self)
            win.transient(self); win.grab_set()
            tk.Label(win, text='选择要载入的官方原版主题', font=F_H2, bg=C['panel'], fg=C['text']).pack(pady=(12, 4))
            tk.Label(win, text='将载入该主题的原版大背景、原版跑道、顶部/底部滚动横条与原版物件', font=F_TINY, bg=C['panel'], fg=C['sub'], wraplength=340).pack(pady=(0, 6))
            lb = tk.Listbox(win, font=font(10), height=10, activestyle='none')
            for t, g, cn, en, desc in SM.OFFICIAL_SCENES:
                lb.insert('end', '%s  %s  —  %s' % (cn, en, desc))
            lb.pack(fill='both', expand=True, padx=14, pady=4)
            if theme is None:
                lb.selection_set(0)
            res = {'t': None}
            def ok():
                sel = lb.curselection()
                if sel:
                    res['t'] = SM.OFFICIAL_SCENES[sel[0]][0]
                win.destroy()
            ttk.Button(win, text='载入这套官方素材', style='Accent.TButton', command=ok).pack(pady=10)
            self.wait_window(win)
            theme = res['t']
            if theme is None:
                return
        bundle = SM.official_theme_materials(theme)
        tid = bundle.get('bg_id') or (SM.OFFICIAL_THEME_TID.get(theme) + '_bg')
        trid = bundle.get('terrain_id') or SM.OFFICIAL_THEME_TID.get(theme)
        self.cfg['background'] = tid
        self.cfg['terrain'] = trid
        cur_sc = float(self.cfg.get('bgScroll', 0.65) or 0.65)
        self.cfg['bgScroll'] = round(max(0.45, min(1.2, cur_sc if cur_sc > 0.2 else 0.65)), 2)
        self.cfg['bgBreathing'] = True
        self.bg_scroll_var.set(self.cfg['bgScroll']); self.breath_var.set(True)
        layers = []
        strip_entries = [e for e in bundle.get('layers', []) if e.get('kind') == 'parade' or e.get('strip')]
        # 先底部、再顶部、再漂浮，保证叠放顺序自然
        order_cat = {'bottoms': 0, 'tops': 1, 'floaters': 2}
        strip_entries.sort(key=lambda e: order_cat.get(e.get('category'), 3))
        for e in strip_entries:
            lay = SM.default_layer(e)
            if lay:
                layers.append(lay)
        self.cfg['layers'] = layers
        self.sel_layer = 0 if layers else None
        self._refresh_layers()
        self._refresh_meta_and_terr()
        self._refresh_mats()
        self._schedule_preview()
        messagebox.showinfo('已载入官方主题', '已载入「%s」的原版大背景、原版跑道和 %d 条滚动/悬浮图层。\n可在右侧逐条调整速度、高度、透明度，也可继续从左侧添加其它素材。' % (
            next((t[2] for t in SM.OFFICIAL_SCENES if t[0] == theme), str(theme)), len(layers)), parent=self)

    def _refresh_meta_and_terr(self):
        try:
            cur_t = self.cfg.get('terrain', 'official_default')
            for label, tid in self.terr_map.items():
                if tid == cur_t:
                    self.terr_var.set(label); break
            self.bg_scroll_var.set(float(self.cfg.get('bgScroll', 0.65)))
            self.breath_var.set(bool(self.cfg.get('bgBreathing', True)))
        except Exception:
            pass

    def _refresh_mats(self):
        for w in self.mat_inner.winfo_children():
            w.destroy()
        for e in SM.entries(None if self.sel_cat == 'all' else self.sel_cat):
            if not self._src_match(e):
                continue
            mid = e['id']; cat = e.get('category')
            card = tk.Frame(self.mat_inner, bg='#ffffff', highlightbackground=C['line'], highlightthickness=1, cursor='hand2')
            card.pack(fill='x', padx=4, pady=3)
            thumb = os.path.splitext(SM.material_path(mid))[0] + '_thumb.jpg'
            if not os.path.exists(thumb):
                thumb = SM.material_path(mid)
            img = None
            try:
                if os.path.exists(thumb):
                    im = Image.open(thumb).convert('RGB')
                    im.thumbnail((52, 52), Image.LANCZOS)
                    sq = Image.new('RGB', (52, 52), (240, 236, 228)); sq.paste(im, ((52 - im.width) // 2, (52 - im.height) // 2))
                    img = photo_from_pil(sq, key='mat_%s_%d' % (mid, os.path.getmtime(thumb)))
            except Exception:
                pass
            lab = tk.Label(card, image=img, bg='#ffffff')
            lab.image = img
            lab.pack(side='left', padx=(5, 4), pady=4)
            col = tk.Frame(card, bg='#ffffff'); col.pack(side='left', fill='x', expand=True)
            tk.Label(col, text=e.get('name', mid), font=font(9, True), bg='#ffffff', fg=C['text'], anchor='w').pack(fill='x', pady=(5, 0))
            tk.Label(col, text=(e.get('kind', '') + ' · ' + e.get('tags', ''))[:18], font=F_TINY, bg='#ffffff', fg=C['sub'], anchor='w').pack(fill='x')
            plus = tk.Label(card, text='＋', font=font(13, True), bg='#ffffff', fg=C['accent'], cursor='hand2')
            plus.pack(side='right', padx=7)
            for w in (card, lab, plus, col):
                w.bind('<Button-1>', lambda ev, ee=e: self._use_material(ee))
                w.bind('<Double-Button-1>', lambda ev, ee=e: self._use_material(ee))
            if self.sel_mat and self.sel_mat.get('id') == mid:
                for w in (card, lab, col):
                    try: w.configure(bg=C['sel'])
                    except Exception: pass

    def _use_material(self, e):
        self.sel_mat = e; cat = e.get('category'); mid = e['id']
        self._refresh_mats()
        if cat == 'backgrounds':
            self.cfg['background'] = mid
            self._schedule_preview()
        elif cat == 'terrains':
            self.cfg['terrain'] = mid
            self.terr_var.set(next((k for k, v in self.terr_map.items() if v == mid), ''))
            self._schedule_preview()
        else:
            layer = SM.default_layer(e)
            if not layer:
                messagebox.showinfo('提示', '该素材类型不能加入图层', parent=self)
                return
            self.cfg['layers'].append(layer)
            self.sel_layer = len(self.cfg['layers']) - 1
            self._refresh_layers()
            self._schedule_preview()

    def _refresh_layers(self):
        self.layer_lb.delete(0, 'end')
        for i, l in enumerate(self.cfg['layers']):
            e = SM.material(l.get('sprite', ''))
            nm = e.get('name', l.get('sprite')) if e else l.get('sprite')
            kd = {'sway': '摇曳', 'drift': '飘动', 'rise': '上浮', 'sparkle': '闪烁', 'glow': '柔光', 'ray': '光柱', 'parade': '原版滚动横条'}.get(l.get('kind'), l.get('kind'))
            if l.get('kind') == 'parade':
                s = '%s  ·  %s  h=%.1f' % (nm, kd, float(l.get('stripH', 2.8)))
            else:
                s = '%s  ·  %s×%d' % (nm, kd, int(l.get('count', 8)))
            if l.get('layer') == 'front': s += ' [前景]'
            if l.get('pivot') == 'top': s += ' [顶部]'
            self.layer_lb.insert('end', s)
        if self.cfg['layers'] and self.sel_layer is not None:
            self.sel_layer = max(0, min(len(self.cfg['layers']) - 1, self.sel_layer))
            self.layer_lb.selection_set(self.sel_layer)
            self._load_layer_params()
        elif not self.cfg['layers']:
            self.sel_layer = None

    def _on_layer_select(self, e=None):
        sel = self.layer_lb.curselection()
        if sel:
            self.sel_layer = sel[0]
            self._load_layer_params()

    def _load_layer_params(self):
        if self.sel_layer is None or self.sel_layer >= len(self.cfg['layers']):
            return
        l = self.cfg['layers'][self.sel_layer]
        self._slider_lock = True
        try:
            if l.get('kind') == 'parade':
                self.p_count.set(1)
                self.p_size.set(round(max(0.05, min(2.0, float(l.get('stripH', 2.8)) / 3.0)), 2))
                self.p_speed.set(round(abs(float(l.get('speed', 0.85))), 2))
                self.p_sway.set(0.0)
                self.p_alpha.set(round((float(l.get('alphaMin', .96)) + float(l.get('alphaMax', 1.0))) / 2.0, 2))
                self.p_y.set(round(float(l.get('y', 4.9 if l.get('pivot') == 'top' else (-5.25 if l.get('pivot') == 'bottom' else 0.25))), 2))
                self.front_var.set(l.get('layer') == 'front')
                pv = l.get('pivot', 'auto')
                self.pivot_var.set(pv if pv in ('bottom', 'top', 'center') else 'auto')
                return
            self.p_count.set(int(l.get('count', 8)))
            self.p_size.set(round((float(l.get('scaleMin', .13)) + float(l.get('scaleMax', l.get('scaleMin', .13)))) / 2.0, 2))
            if l.get('kind') == 'sway': sp = float(l.get('speed', .8))
            elif l.get('kind') == 'rise': sp = float(l.get('riseSpeed', .3))
            elif l.get('kind') == 'drift': sp = abs(float(l.get('vx', .4)))
            elif l.get('kind') == 'glow': sp = float(l.get('riseSpeed', .05))
            else: sp = float(l.get('speed', .6))
            self.p_speed.set(round(sp, 2))
            if l.get('kind') == 'sway': sw = float(l.get('swayA1', 3.0))
            elif l.get('kind') == 'ray': sw = float(l.get('rot', 4.0))
            else: sw = float(l.get('swayAmp', l.get('swayA1', 0.3)))
            self.p_sway.set(round(sw, 1))
            self.p_alpha.set(round((float(l.get('alphaMin', .8)) + float(l.get('alphaMax', l.get('alphaMin', .8)))) / 2.0, 2))
            yv = float(l.get('y', 0.0)); self.p_y.set(round(yv, 2))
            self.front_var.set(l.get('layer') == 'front')
            pv = l.get('pivot', 'auto')
            self.pivot_var.set(pv if pv in ('bottom', 'top', 'center') else 'auto')
        finally:
            self._slider_lock = False
        # 更新滑块数值文字
        for f in self.param_frame.winfo_children():
            if hasattr(f, '_val_lbl'):
                var = None
                # identify by label
                lbl = f.winfo_children()[0].winfo_children()[0].cget('text')
                mapping = {'数量': self.p_count, '大小': self.p_size, '速度/滚动': self.p_speed, '摆动/浮动幅度': self.p_sway, '不透明度': self.p_alpha, '高度位置（底部物件/粒子用）': self.p_y}
                var = mapping.get(lbl)
                if var is not None:
                    f._val_lbl.configure(text=f._fmt(var.get()))

    def _apply_params(self):
        if self._slider_lock or self.sel_layer is None or self.sel_layer >= len(self.cfg['layers']):
            return
        l = self.cfg['layers'][self.sel_layer]
        kind = l.get('kind', 'drift'); cat = None
        e = SM.material(l.get('sprite', '')); cat = e.get('category') if e else None
        try:
            cnt = int(self.p_count.get()); size = float(self.p_size.get()); speed = float(self.p_speed.get())
            sway = float(self.p_sway.get()); alpha = float(self.p_alpha.get()); yy = float(self.p_y.get())
        except Exception:
            return
        l['count'] = max(1, min(60, cnt))
        l['scaleMin'] = round(size * 0.82, 3); l['scaleMax'] = round(size * 1.18, 3)
        l['alphaMin'] = round(max(0.05, alpha * 0.82), 3); l['alphaMax'] = round(min(1.0, alpha * 1.12), 3)
        if kind == 'parade':
            l['stripH'] = round(max(0.6, min(6.0, size * 3.0)), 2)
            l['speed'] = round(max(0.05, speed), 3)
            l['y'] = round(yy, 2)
        elif kind == 'sway':
            l['speed'] = round(speed, 3); l['swayA1'] = round(sway, 2); l['swayA2'] = round(sway * 0.45, 2)
            if cat == 'tops' or l.get('pivot') == 'top':
                l.setdefault('pivot', 'top'); l['y'] = round(max(3.0, min(5.6, yy if abs(yy) > 0.01 else 5.16)), 2)
            elif cat == 'bottoms' or l.get('pivot') == 'bottom':
                l.setdefault('pivot', 'bottom'); l['y'] = round(max(-6.2, min(-3.0, yy if abs(yy) > 0.01 else -5.28)), 2)
        elif kind == 'rise':
            l['riseSpeed'] = round(speed, 3); l['swayAmp'] = round(max(0.02, sway), 2); l['y'] = round(max(-6.0, min(4.0, yy)), 2)
        elif kind == 'glow':
            l['riseSpeed'] = round(speed, 3); l['swayAmp'] = round(max(0.02, sway), 2)
        elif kind == 'sparkle':
            l['swayAmp'] = round(max(0.02, sway), 2)
        elif kind == 'drift':
            old = float(l.get('vx', -0.35)) or -0.35
            sgn = -1.0 if old < 0 else 1.0
            l['vx'] = round(sgn * max(0.02, speed), 3)
            l['swayAmp'] = round(max(0.02, sway), 2)
        elif kind == 'ray':
            l['rot'] = round(sway, 2); l['rotJitter'] = round(sway * 1.5, 2)
        if self.front_var.get():
            l['layer'] = 'front'
        else:
            l.pop('layer', None)
        pv = self.pivot_var.get()
        if pv == 'auto':
            l.pop('pivot', None)
        else:
            l['pivot'] = pv
        self._refresh_layers()
        self._schedule_preview()

    def _move_layer(self, d):
        if self.sel_layer is None: return
        i = self.sel_layer; j = i + d
        if j < 0 or j >= len(self.cfg['layers']): return
        L = self.cfg['layers']; L[i], L[j] = L[j], L[i]; self.sel_layer = j
        self._refresh_layers(); self._schedule_preview()

    def _del_layer(self):
        if self.sel_layer is None: return
        self.cfg['layers'].pop(self.sel_layer)
        self.sel_layer = min(self.sel_layer, len(self.cfg['layers']) - 1) if self.cfg['layers'] else None
        self._refresh_layers(); self._schedule_preview()

    def _dup_layer(self):
        if self.sel_layer is None: return
        l = copy.deepcopy(self.cfg['layers'][self.sel_layer])
        l['count'] = max(2, int(l.get('count', 8)) // 2)
        if l.get('kind') == 'sway':
            l['xMin'] = -7.5; l['xMax'] = 7.5
            l['y'] = float(l.get('y', -5.28)) + (0.18 if l.get('pivot') != 'top' else -0.18)
        self.cfg['layers'].append(l); self.sel_layer = len(self.cfg['layers']) - 1
        self._refresh_layers(); self._schedule_preview()

    # ---------- 预览 ----------
    def _schedule_preview(self):
        if self._preview_job:
            try: self.after_cancel(self._preview_job)
            except Exception: pass
        self._preview_job = self.after(140, self._update_preview)

    def _update_preview(self):
        self._preview_job = None
        self._sync_cfg_meta()
        try:
            im = fast_preview(self.cfg, (660, 372))
            self._preview_photo = photo_from_pil(im, key=None)
            self.preview_lbl.configure(image=self._preview_photo)
        except Exception as e:
            pass

    def _sync_cfg_meta(self):
        self.cfg['name'] = (self.name_var.get() or '我的场景').strip()
        try: self.cfg['bgScroll'] = round(float(self.bg_scroll_var.get()), 3)
        except Exception: self.cfg['bgScroll'] = 0.6
        self.cfg['bgBreathing'] = bool(self.breath_var.get())
        self.cfg['terrain'] = self.terr_map.get(self.terr_var.get(), self.cfg.get('terrain', 'official_default'))

    # ---------- 素材导入 / 生成 ----------
    def _pick_category(self, default='floaters'):
        top = tk.Toplevel(self); top.title('选择素材分类'); top.configure(bg=C['panel']); center_window(top, 360, 280, self)
        top.transient(self); top.grab_set()
        tk.Label(top, text='把素材放到哪个分类？', font=F_H2, bg=C['panel'], fg=C['text']).pack(pady=(14, 8))
        var = tk.StringVar(value=default)
        for k, label in CATS[1:]:
            if k == 'terrains': continue
            ttk.Radiobutton(top, text=label, value=k, variable=var, style='Panel.TRadiobutton').pack(anchor='w', padx=30, pady=3)
        res = {'v': None}
        def ok():
            res['v'] = var.get(); top.destroy()
        ttk.Button(top, text='确定', style='Accent.TButton', command=ok).pack(pady=12)
        self.wait_window(top)
        return res['v']

    def _import_image(self):
        files = filedialog.askopenfilenames(parent=self, title='选择素材图片（可多选）', filetypes=[('图片', '*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif'), ('所有文件', '*.*')])
        if not files: return
        cat = self._pick_category('floaters')
        if not cat: return
        n = 0
        for fp in files:
            try:
                e = SM.import_material(cat, fp, os.path.splitext(os.path.basename(fp))[0])
                n += 1
            except Exception as ex:
                messagebox.showerror('导入失败', os.path.basename(fp) + ': ' + str(ex), parent=self)
        _mat_cache.clear()
        self._refresh_mats()
        messagebox.showinfo('导入完成', '已加入素材库（%d 个，分类：%s）' % (n, CAT_NAME.get(cat, cat)), parent=self)

    def _gen_material(self):
        win = tk.Toplevel(self); win.title('程序生成素材'); win.configure(bg=C['panel']); center_window(win, 420, 360, self)
        win.transient(self); win.grab_set()
        tk.Label(win, text='✨ 按需求生成贴图素材', font=F_H2, bg=C['panel'], fg=C['text']).pack(pady=(14, 4))
        tk.Label(win, text='选择想要的图案、分类与颜色，立即生成透明底贴图并加入素材库', font=F_SMALL, bg=C['panel'], fg=C['sub']).pack()
        frm = tk.Frame(win, bg=C['panel']); frm.pack(pady=10)
        tk.Label(frm, text='图案', font=font(10), bg=C['panel'], fg=C['text'], width=8, anchor='e').grid(row=0, column=0, pady=6)
        kinds = ['泡沫气泡', '四芒星', '柔光圆斑', '花瓣', '秋叶', '齿轮', '雪花', '羽毛', '爱心', '音符', '雨丝', '光柱']
        kv = tk.StringVar(value='四芒星'); ttk.Combobox(frm, textvariable=kv, values=kinds, state='readonly', width=18).grid(row=0, column=1, sticky='w')
        tk.Label(frm, text='分类', font=font(10), bg=C['panel'], fg=C['text'], width=8, anchor='e').grid(row=1, column=0, pady=6)
        cv = tk.StringVar(value='floaters'); ttk.Combobox(frm, textvariable=cv, values=[l for k, l in CATS[3:]], state='readonly', width=18).grid(row=1, column=1, sticky='w')
        label_to_cat = {l: k for k, l in CATS[3:]}
        tk.Label(frm, text='名称', font=font(10), bg=C['panel'], fg=C['text'], width=8, anchor='e').grid(row=2, column=0, pady=6)
        nv = tk.StringVar(value='自制素材'); ttk.Entry(frm, textvariable=nv, width=20).grid(row=2, column=1, sticky='w')
        tk.Label(frm, text='主色', font=font(10), bg=C['panel'], fg=C['text'], width=8, anchor='e').grid(row=3, column=0, pady=6)
        color = {'v': '#ffd9e6'}
        cbtn = tk.Button(frm, text='点击选色', bg=color['v'], width=12, relief='flat', command=lambda: _pick_col())
        cbtn.grid(row=3, column=1, sticky='w')
        def _pick_col():
            c = colorchooser.askcolor(color=color['v'], parent=win)[1]
            if c:
                color['v'] = c; cbtn.configure(bg=c)
        def go():
            kind = kv.get(); cat = label_to_cat.get(cv.get(), 'floaters'); name = nv.get().strip() or kind
            try:
                im = render_procedural_icon(kind, color['v'])
                td = tempfile.mkdtemp(prefix='nsw_mat_')
                fp = os.path.join(td, 'gen_%s.png' % kind)
                im.save(fp)
                e = SM.import_material(cat, fp, name)
                _mat_cache.clear(); self._refresh_mats()
                win.destroy()
                messagebox.showinfo('已生成', '「%s」已生成并加入素材库 → %s，可在左侧列表点击添加' % (name, CAT_NAME.get(cat, cat)), parent=self)
            except Exception as ex:
                messagebox.showerror('生成失败', str(ex), parent=win)
        ttk.Button(win, text='生成并加入素材库', style='Accent.TButton', command=go).pack(pady=10)

    def _save(self):
        self._sync_cfg_meta()
        if not self.cfg.get('background'):
            messagebox.showwarning('缺少大背景', '请先在左侧点选一个「大背景」素材。', parent=self); return
        if not self.cfg.get('layers'):
            if not messagebox.askyesno('场景很空', '当前没有任何物件/粒子图层，只保留大背景与跑道，仍要保存吗？', parent=self):
                return
        try:
            sc = SM.save_user_scene(self.cfg)
        except Exception as ex:
            messagebox.showerror('保存失败', str(ex), parent=self); return
        if self.on_save_cb:
            try:
                self.on_save_cb(sc)
            except Exception as ex:
                messagebox.showerror('应用失败', str(ex), parent=self)
        self.destroy()


def hex_to_rgb(h):
    h = h.strip().lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return (255, 210, 230)


def render_procedural_icon(kind, hexcol='#ffd9e6', S=256):
    """程序生成透明底贴图。"""
    col = hex_to_rgb(hexcol); R, G, B = col
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    cx, cy = S // 2, S // 2
    if kind == '泡沫气泡':
        for r, a in [(96, 150), (70, 110), (40, 90)]:
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(R, G, B, 28), outline=(min(255, R + 30), min(255, G + 30), min(255, B + 30), a), width=6)
        d.ellipse([cx - 58, cy - 66, cx - 26, cy - 36], fill=(255, 255, 255, 190))
        d.ellipse([cx + 20, cy + 26, cx + 40, cy + 46], fill=(255, 255, 255, 130))
    elif kind == '四芒星':
        pts = []
        for i in range(8):
            ang = i * math.pi / 4 - math.pi / 2
            rad = 108 if i % 2 == 0 else 26
            pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        glow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(glow).polygon(pts, fill=(R, G, B, 180)); glow = glow.filter(ImageFilter.GaussianBlur(10))
        im.alpha_composite(glow); d = ImageDraw.Draw(im)
        d.polygon(pts, fill=(255, 255, 255, 245))
        pts2 = [(cx + (p[0] - cx) * 0.62, cy + (p[1] - cy) * 0.62) for p in pts]
        d.polygon(pts2, fill=(R, G, B, 235))
    elif kind == '柔光圆斑':
        for r in range(105, 0, -3):
            a = int(150 * (1 - r / 110.0) ** 1.6)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(R, G, B, a))
    elif kind in ('花瓣',):
        for ang in (0, 72, 144, 216, 288):
            pet = Image.new('RGBA', (S, S), (0, 0, 0, 0))
            pd = ImageDraw.Draw(pet)
            pd.ellipse([cx - 28, cy - 108, cx + 28, cy - 12], fill=(R, G, B, 235))
            pet = pet.rotate(ang, resample=Image.BICUBIC, center=(cx, cy))
            im.alpha_composite(pet)
        d = ImageDraw.Draw(im); d.ellipse([cx - 18, cy - 18, cx + 18, cy + 18], fill=(255, 236, 170, 240))
    elif kind == '秋叶':
        d.polygon([(cx, 18), (cx + 60, 90), (cx + 32, 110), (cx + 44, 190), (cx, 236), (cx - 44, 190), (cx - 32, 110), (cx - 60, 90)], fill=(R, G, B, 240))
        d.line([(cx, 24), (cx, 232)], fill=(min(255, R - 40), min(255, G - 40), min(255, B - 40), 255), width=5)
        for k in range(3):
            y = 70 + k * 44
            d.line([(cx, y + 20), (cx + 42, y)], fill=(R, G, B, 220), width=3); d.line([(cx, y + 20), (cx - 42, y)], fill=(R, G, B, 220), width=3)
    elif kind == '齿轮':
        for i in range(12):
            ang = i * math.pi / 6
            x = cx + 88 * math.cos(ang); y = cy + 88 * math.sin(ang)
            rr = 22
            d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=(R, G, B, 240))
        d.ellipse([cx - 82, cy - 82, cx + 82, cy + 82], fill=(R, G, B, 240))
        d.ellipse([cx - 62, cy - 62, cx + 62, cy + 62], fill=(min(255, R + 25), min(255, G + 25), min(255, B + 25), 240))
        d.ellipse([cx - 32, cy - 32, cx + 32, cy + 32], fill=(0, 0, 0, 0))
    elif kind == '雪花':
        for i in range(6):
            ang = i * math.pi / 3
            x1 = cx + 104 * math.cos(ang); y1 = cy + 104 * math.sin(ang)
            d.line([(cx, cy), (x1, y1)], fill=(R, G, B, 240), width=9)
            for t in (0.55, 0.78):
                bx = cx + 104 * t * math.cos(ang); by = cy + 104 * t * math.sin(ang)
                for da in (0.6, -0.6):
                    d.line([(bx, by), (bx + 26 * math.cos(ang + da), by + 26 * math.sin(ang + da))], fill=(R, G, B, 230), width=6)
    elif kind == '羽毛':
        d.ellipse([cx - 36, cy - 108, cx + 36, cy + 100], fill=(R, G, B, 235))
        d.line([(cx, cy - 106), (cx, cy + 120)], fill=(min(255, R - 30), min(255, G - 30), min(255, B - 30), 245), width=5)
        for k in range(7):
            y = cy - 70 + k * 24
            d.line([(cx, y), (cx + 28, y - 14)], fill=(255, 255, 255, 150), width=3); d.line([(cx, y), (cx - 28, y - 14)], fill=(255, 255, 255, 150), width=3)
    elif kind == '爱心':
        pts = []
        for i in range(60):
            t = i * 2 * math.pi / 60
            x = 16 * math.sin(t) ** 3; y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
            pts.append((cx + x * 5.4, cy - y * 5.4))
        d.polygon(pts, fill=(R, G, B, 240))
        d.ellipse([cx - 58, cy - 62, cx - 28, cy - 36], fill=(255, 255, 255, 150))
    elif kind == '音符':
        d.ellipse([cx - 70, cy + 30, cx - 10, cy + 92], fill=(R, G, B, 240))
        d.rectangle([cx - 22, cy - 100, cx - 8, cy + 64], fill=(R, G, B, 240))
        d.polygon([(cx - 8, cy - 100), (cx + 78, cy - 68), (cx + 78, cy - 30), (cx - 8, cy - 62)], fill=(R, G, B, 240))
    elif kind == '雨丝':
        for dx in (-70, -20, 35, 80):
            d.line([(cx + dx, 16), (cx + dx - 34, 240)], fill=(R, G, B, 170), width=9)
    elif kind == '光柱':
        d.polygon([(cx - 40, 0), (cx + 50, 0), (cx + 118, 256), (cx - 112, 256)], fill=(R, G, B, 95))
        d.polygon([(cx - 14, 0), (cx + 24, 0), (cx + 60, 256), (cx - 58, 256)], fill=(R, G, B, 130))
        im = im.filter(ImageFilter.GaussianBlur(2))
    return im