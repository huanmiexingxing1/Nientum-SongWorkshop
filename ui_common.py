# -*- coding: utf-8 -*-
"""界面公共工具：主题、字体、图片缓存、后台任务"""
import os, sys, threading, queue, time, traceback
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageDraw, ImageTk, ImageFilter

# 配色
C = {
    'bg': '#f5f1ea', 'panel': '#fffdf9', 'panel2': '#faf6ef', 'line': '#e6dfd3',
    'text': '#2e2a33', 'sub': '#7d7585', 'accent': '#c94f6d', 'accent2': '#2f8f85',
    'accent_soft': '#fde6ec', 'teal_soft': '#e0f1ee', 'gold': '#e7a93b',
    'sel': '#fff1f4', 'ok': '#2e9b6a', 'warn': '#d07a2a', 'err': '#c0392b',
}
FONT = 'Microsoft YaHei UI'
F_TITLE = (FONT, 20, 'bold')
F_H2 = (FONT, 13, 'bold')
F_BODY = (FONT, 10)
F_SMALL = (FONT, 9)
F_TINY = (FONT, 8)

_photo_cache = {}


def apply_style(root):
    st = ttk.Style(root)
    try:
        st.theme_use('clam')
    except Exception:
        pass
    root.configure(bg=C['bg'])
    st.configure('TFrame', background=C['bg'])
    st.configure('Panel.TFrame', background=C['panel'], relief='flat')
    st.configure('TLabel', background=C['bg'], foreground=C['text'], font=F_BODY)
    st.configure('Panel.TLabel', background=C['panel'], foreground=C['text'], font=F_BODY)
    st.configure('Sub.TLabel', background=C['panel'], foreground=C['sub'], font=F_SMALL)
    st.configure('H2.TLabel', background=C['panel'], foreground=C['text'], font=F_H2)
    st.configure('TButton', font=F_BODY, padding=(12, 6), background=C['panel2'], foreground=C['text'], bordercolor=C['line'], focuscolor=C['panel2'])
    st.map('TButton', background=[('active', '#efe8dc')], foreground=[('disabled', '#b8b0bc')])
    st.configure('Accent.TButton', font=(FONT, 10, 'bold'), padding=(14, 7), background=C['accent'], foreground='#ffffff', bordercolor=C['accent'])
    st.map('Accent.TButton', background=[('active', '#b53f5c'), ('disabled', '#e3b9c4')], foreground=[('disabled', '#ffffff')])
    st.configure('Teal.TButton', font=(FONT, 10, 'bold'), padding=(14, 7), background=C['accent2'], foreground='#ffffff', bordercolor=C['accent2'])
    st.map('Teal.TButton', background=[('active', '#25786f'), ('disabled', '#b3d4cf')], foreground=[('disabled', '#ffffff')])
    st.configure('Danger.TButton', foreground=C['err'])
    st.configure('TNotebook', background=C['bg'], bordercolor=C['line'])
    st.configure('TNotebook.Tab', font=F_BODY, padding=(14, 6), background=C['panel2'], foreground=C['sub'])
    st.map('TNotebook.Tab', background=[('selected', C['panel'])], foreground=[('selected', C['text'])])
    st.configure('TRadiobutton', background=C['panel'], foreground=C['text'], font=F_BODY)
    st.configure('Panel.TRadiobutton', background=C['panel'], foreground=C['text'], font=F_BODY)
    st.configure('TCheckbutton', background=C['panel'], foreground=C['text'], font=F_BODY)
    st.configure('TEntry', fieldbackground='#ffffff', foreground=C['text'], padding=5)
    st.configure('TCombobox', fieldbackground='#ffffff', foreground=C['text'], padding=4)
    st.configure('Horizontal.TScale', background=C['panel'], troughcolor='#e5ded2')
    st.configure('TProgressbar', background=C['accent'], troughcolor=C['panel2'])


def font(size=10, bold=False):
    return (FONT, size, 'bold' if bold else 'normal')


def photo_from_pil(im, size=None, circle=False, key=None):
    """PIL → ImageTk。带缓存，避免 GC。"""
    if key and key in _photo_cache:
        return _photo_cache[key]
    if size:
        im = im.copy()
        im.thumbnail(size, Image.LANCZOS)
    tkp = ImageTk.PhotoImage(im)
    if key:
        _photo_cache[key] = tkp
    return tkp


def load_pix(path, size=None, circle=False, key=None, bg=(255, 255, 255)):
    """加载图片为 ImageTk，可裁成圆形（唱片封面用）。"""
    if key and key in _photo_cache:
        return _photo_cache[key]
    if not path or not os.path.exists(path):
        im = Image.new('RGB', size or (200, 200), (235, 230, 222))
        d = ImageDraw.Draw(im)
        d.text((10, 10), 'No Image', fill=(150, 140, 130))
        return photo_from_pil(im, None, False, key)
    im = Image.open(path).convert('RGB')
    if size:
        w, h = im.size
        target_ratio = size[0] / float(size[1])
        ratio = w / float(h)
        if ratio > target_ratio:
            nw = int(h * target_ratio); im = im.crop(((w - nw) // 2, 0, (w + nw) // 2, h))
        else:
            nh = int(w / target_ratio); im = im.crop((0, (h - nh) // 2, w, (h + nh) // 2))
        im = im.resize(size, Image.LANCZOS)
        if circle:
            S = 3
            big = im.resize((size[0] * S, size[1] * S), Image.LANCZOS)
            mask = Image.new('L', big.size, 0)
            ImageDraw.Draw(mask).ellipse([0, 0, big.size[0] - 1, big.size[1] - 1], fill=255)
            bgim = Image.new('RGB', big.size, bg)
            bgim.paste(big, (0, 0), mask)
            im = bgim.resize(size, Image.LANCZOS)
    else:
        im = im.copy()
    tkp = ImageTk.PhotoImage(im)
    if key:
        _photo_cache[key] = tkp
    return tkp


def clear_photo_cache(prefix=''):
    if not prefix:
        _photo_cache.clear()
        return
    for k in list(_photo_cache.keys()):
        if k.startswith(prefix):
            _photo_cache.pop(k, None)


def center_window(win, w, h, parent=None):
    win.update_idletasks()
    sw = win.winfo_screenwidth(); sh = win.winfo_screenheight()
    x = (sw - w) // 2; y = max(20, (sh - h) // 2 - 20)
    win.geometry('%dx%d+%d+%d' % (w, h, x, y))


def scroll_frame(parent, bg=None):
    """返回 (outer, inner) 滚动画布容器。"""
    bg = bg or C['panel']
    outer = tk.Frame(parent, bg=C['bg'], highlightthickness=0)
    cv = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    vs = ttk.Scrollbar(outer, orient='vertical', command=cv.yview)
    cv.configure(yscrollcommand=vs.set)
    vs.pack(side='right', fill='y')
    cv.pack(side='left', fill='both', expand=True)
    inner = tk.Frame(cv, bg=bg)
    win = cv.create_window((0, 0), window=inner, anchor='nw')
    inner.bind('<Configure>', lambda e: cv.configure(scrollregion=cv.bbox('all')))
    cv.bind('<Configure>', lambda e: cv.itemconfig(win, width=e.width))

    def on_wheel(e):
        delta = -1 if getattr(e, 'delta', 0) > 0 else 1
        if getattr(e, 'num', None) == 4: delta = -1
        if getattr(e, 'num', None) == 5: delta = 1
        cv.yview_scroll(delta, 'units')
    cv.bind('<Enter>', lambda e: cv.bind_all('<MouseWheel>', on_wheel))
    cv.bind('<Leave>', lambda e: cv.unbind_all('<MouseWheel>'))
    outer.canvas = cv
    outer.inner = inner
    return outer, inner


class TaskRunner:
    """后台线程 + 队列 → 在 UI 线程回调（on_log / on_done / on_error）。"""
    def __init__(self, widget):
        self.widget = widget
        self.q = queue.Queue()
        self.busy = False
        self._poll()

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == 'log':
                    cb = getattr(self, 'on_log', None)
                    if cb:
                        cb(payload)
                elif kind == 'progress':
                    cb = getattr(self, 'on_progress', None)
                    if cb:
                        cb(payload)
                elif kind == 'done':
                    self.busy = False
                    cb = getattr(self, 'on_done', None)
                    if cb:
                        cb(payload)
                elif kind == 'error':
                    self.busy = False
                    cb = getattr(self, 'on_error', None)
                    if cb:
                        cb(payload)
        except queue.Empty:
            pass
        try:
            if self.widget.winfo_exists():
                self.widget.after(70, self._poll)
        except Exception:
            pass

    def run(self, fn, on_log=None, on_done=None, on_error=None, progress=None):
        if self.busy:
            messagebox.showinfo('请稍候', '当前有任务正在运行，请等待完成。', parent=self.widget)
            return False
        self.busy = True
        self.on_log = on_log
        self.on_done = on_done
        self.on_error = on_error
        self.on_progress = progress

        def log(*args):
            txt = ' '.join(str(a) for a in args)
            self.q.put(('log', txt))

        def work():
            try:
                res = fn(log)
                self.q.put(('done', res))
            except Exception as e:
                tb = traceback.format_exc()
                self.q.put(('error', (str(e), tb)))
        threading.Thread(target=work, daemon=True).start()
        return True


def run_async_dialog(widget, title, fn, on_done=None, width=560, height=360):
    """简单的阻塞式进度弹窗（后台跑 fn(log)，完成后回调 on_done）。"""
    top = tk.Toplevel(widget)
    top.title(title)
    top.configure(bg=C['panel'])
    center_window(top, width, height, widget)
    top.transient(widget)
    top.grab_set()
    tk.Label(top, text=title, font=F_H2, bg=C['panel'], fg=C['text']).pack(anchor='w', padx=18, pady=(14, 6))
    txt = tk.Text(top, height=10, bg='#fbf8f2', fg=C['text'], font=font(9), relief='flat', wrap='word', padx=10, pady=8)
    txt.pack(fill='both', expand=True, padx=18, pady=6)
    pb = ttk.Progressbar(top, mode='indeterminate')
    pb.pack(fill='x', padx=18, pady=(0, 8))
    pb.start(12)
    btn_row = tk.Frame(top, bg=C['panel']); btn_row.pack(fill='x', padx=18, pady=(0, 12))
    okbtn = ttk.Button(btn_row, text='完成', style='Accent.TButton', state='disabled')
    okbtn.pack(side='right')

    def log(s):
        try:
            txt.insert('end', str(s) + '\n'); txt.see('end')
        except Exception:
            pass
    tr = TaskRunner(top)

    def finish(res):
        pb.stop(); okbtn.configure(state='normal')
        if on_done:
            try:
                on_done(res, top)
            except Exception as e:
                messagebox.showerror('错误', str(e), parent=top)

    def fail(err):
        pb.stop(); okbtn.configure(state='normal')
        msg, tb = err
        txt.insert('end', '\n❌ ' + msg + '\n' + tb + '\n'); txt.see('end')
        messagebox.showerror(title + '失败', msg, parent=top)

    def close():
        if tr.busy:
            if not messagebox.askyesno('任务进行中', '任务还在运行，确定要关闭窗口吗？（后台会继续运行）', parent=top):
                return
        top.destroy()
    okbtn.configure(command=close)
    top.protocol('WM_DELETE_WINDOW', close)
    tr.run(fn, on_log=log, on_done=finish, on_error=fail)
    return top