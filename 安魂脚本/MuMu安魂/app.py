import hashlib
import logging
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from mumu import DeviceError, Hub, Stopped, find_manager
from run_locks import LinePool, try_lock
from vision import Vision
from workflow import Player, run_player


DATA = Path(os.environ['LOCALAPPDATA']) / 'MuMuAnhun'


def build_id():
    digest = hashlib.sha256()
    for name in ('app.py', 'mumu.py', 'vision.py', 'workflow.py', 'run_locks.py'):
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()[:8]


BUILD = build_id()
TITLE = f'MuMu 安魂 · {BUILD}'


class App(tk.Tk):
    def __init__(self, start_on_refresh=False):
        super().__init__()
        self.title(TITLE)
        self.geometry('800x625')
        self.minsize(680, 490)
        self.option_add('*Font', ('Microsoft YaHei UI', 10))
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.manager = tk.StringVar(value=find_manager())
        self.resume = tk.BooleanVar()
        self.status = tk.StringVar(value='准备就绪')
        self.rows = {}
        self.busy = False
        self.closing = False
        self.start_on_refresh = start_on_refresh
        self.build()
        self.after(5000, self.check_version)
        self.after(75, self.receive)
        self.protocol('WM_DELETE_WINDOW', self.close)
        if self.manager.get():
            self.refresh()

    def build(self):
        page = ttk.Frame(self, padding=18)
        page.pack(fill='both', expand=True)
        ttk.Label(page, text='廷根 · 自动安魂', font=('Microsoft YaHei UI', 18, 'bold')).pack(anchor='w')
        ttk.Label(page, text='每个窗口操作一个 MuMu 实例。可打开多个窗口同时运行。').pack(anchor='w', pady=(3, 12))
        bar = ttk.Frame(page)
        bar.pack(fill='x')
        ttk.Label(bar, text='MuMu 管理器').pack(side='left')
        self.entry = ttk.Entry(bar, textvariable=self.manager)
        self.entry.pack(side='left', fill='x', expand=True, padx=8)
        self.browse_button = ttk.Button(bar, text='浏览', command=self.browse)
        self.browse_button.pack(side='left')
        self.refresh_button = ttk.Button(bar, text='刷新实例', command=self.refresh)
        self.refresh_button.pack(side='left', padx=(8, 0))

        list_area = ttk.Frame(page)
        list_area.pack(fill='x', pady=12)
        self.table = ttk.Treeview(list_area, columns=('id', 'name', 'status'), show='headings',
                                  selectmode='browse', height=5)
        for key, label, width in [('id', '实例编号', 75), ('name', '实例名称', 350), ('status', 'Android', 135)]:
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key == 'name')
        list_scroll = ttk.Scrollbar(list_area, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=list_scroll.set)
        list_scroll.pack(side='right', fill='y')
        self.table.pack(fill='x')
        controls = ttk.Frame(page)
        controls.pack(fill='x', pady=(0, 10))
        self.start_button = ttk.Button(controls, text='开始循环', command=lambda: self.start(False))
        self.start_button.pack(side='left')
        self.stop_button = ttk.Button(controls, text='停止', command=self.stop_work, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        self.check_button = ttk.Button(controls, text='只检查识别', command=lambda: self.start(True))
        self.check_button.pack(side='left')
        self.resume_button = ttk.Checkbutton(controls, text='已到场，跳过地图追踪', variable=self.resume)
        self.resume_button.pack(side='left', padx=12)

        ttk.Label(page, textvariable=self.status).pack(anchor='w', pady=(0, 5))
        log_area = ttk.Frame(page)
        log_area.pack(fill='both', expand=True)
        self.logview = tk.Text(log_area, wrap='word', state='disabled', relief='solid', borderwidth=1,
                               highlightthickness=0, padx=10, pady=8, height=8)
        scroll = ttk.Scrollbar(log_area, orient='vertical', command=self.logview.yview)
        self.logview.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.logview.pack(fill='both', expand=True)
        ttk.Button(page, text='打开日志目录', command=lambda: os.startfile(DATA)).pack(anchor='e', pady=(8, 0))

    def check_version(self, schedule=True):
        try:
            stale = BUILD != build_id()
        except OSError:
            stale = True
        if stale:
            self.title(f'{TITLE} · 请重新打开脚本')
            self.log('检测到脚本文件更新。请停止并关闭本窗口，重新打开启动.cmd 加载新版。')
        elif schedule:
            self.after(5000, self.check_version)
        return stale

    def browse(self):
        selected = filedialog.askopenfilename(filetypes=[('MuMu 管理器', 'MuMuManager.exe')])
        if selected:
            self.manager.set(selected)
            self.refresh()

    def log(self, message):
        logging.info(message)
        self.events.put(('log', message))

    def set_busy(self, value, can_stop=True):
        self.busy = value
        for widget in (self.start_button, self.check_button, self.refresh_button,
                       self.browse_button, self.entry, self.resume_button):
            widget.configure(state='disabled' if value else 'normal')
        self.stop_button.configure(state='normal' if value and can_stop else 'disabled')
        self.table.configure(selectmode='none' if value else 'browse')

    def background(self, action, *args, can_stop=True):
        self.stop.clear()
        self.set_busy(True, can_stop)

        def run():
            status = '已结束'
            try:
                status = action(*args)
            except Stopped:
                status = '已停止'
                self.log(status)
            except DeviceError as exc:
                status = '操作未完成'
                self.log(str(exc))
            except Exception as exc:
                status = '发生错误'
                logging.exception('后台任务发生错误')
                self.log(f'{status}：{exc}')
            finally:
                self.events.put(('done', status))

        threading.Thread(target=run, daemon=True).start()

    def refresh(self):
        self.status.set('正在读取 MuMu 实例')
        self.background(self.fetch, self.manager.get().strip(), can_stop=False)

    def fetch(self, manager):
        rows = Hub(manager).instances()
        self.events.put(('instances', rows))
        count = sum(row.running for row in rows)
        self.log(f'发现 {len(rows)} 个实例，{count} 个已启动 Android')
        return f'{count} 个实例可选' if count else '启动实例并进入游戏后刷新'

    def start(self, inspect):
        if self.check_version(schedule=False):
            self.status.set('版本已更新，请重新打开启动.cmd')
            return
        selected = self.table.selection()
        row = self.rows[selected[0]] if len(selected) == 1 else None
        if not row or not row.running:
            self.log('请选择一个已启动 Android 的实例')
            return
        self.title(f'{TITLE} · {row.index} {row.name}')
        self.status.set('正在连接 ADB')
        self.background(self.work, self.manager.get().strip(), row, self.resume.get(), inspect)

    def work(self, manager, row, resume, inspect):
        hub = Hub(manager)
        device = hub.connect(row, self.stop)
        port = device.serial.rsplit(':', 1)[-1]
        lease = try_lock(DATA / 'locks' / 'instances' / f'{port}.lock')
        if lease is None:
            self.log(f'[{row.index} {row.name}] 另一个脚本窗口已绑定这个实例')
            return '此实例正在另一个窗口运行'
        with lease:
            vision = Vision()
            name = f'{row.index} {row.name}'
            player = Player(name, device, vision, self.log, DATA / 'diagnostics', resume)
            player.log(f'版本 {BUILD}，已连接 {device.serial}')
            if inspect:
                return self.inspect_player(player, vision, row.index)
            player.lines = LinePool(DATA / 'locks' / 'tingen')
            try:
                self.events.put(('status', f'运行中 · {name}'))
                run_player(player, row.index)
            finally:
                player.lines.close()
            return '此实例已暂停，请查看日志'

    def inspect_player(self, player, vision, index):
        frame = player.capture()
        flags = [label for label, check in (
            ('主画面', vision.world), ('地图追踪', vision.track),
            ('观察理智', vision.panel), ('安魂按钮', vision.anhun), ('骰子', vision.dice),
            ('安魂结算', vision.result), ('休息画面', vision.idle)) if check(frame) is not None]
        if '主画面' in flags:
            view = player.locate_view(frame)
            if player.centered(view):
                flags.append('目标视角')
            if player.side_station:
                if view is None:
                    player.log('未识别到小地图扇形')
                else:
                    facing = '向下' if view.facing else '未确认向下'
                    basket = view.basket[:2] if view.basket else '未识别'
                    player.log(f'镜头 {view.yaw}°，人物箭头{facing}，篮筐 {basket}')
        coords = vision.coords(frame) if '主画面' in flags else None
        player.log(f'识别到 {", ".join(flags) or "未知界面"}' + (f'，坐标 {coords}' if coords else ''))
        line = vision.current_line(frame) if '主画面' in flags else None
        if line:
            player.log(f'当前线路「{line}」')
        path = player.save_diagnostic(index)
        if path:
            player.log(f'检查截图 {path}')
        return '识别检查完成'

    def receive(self):
        while True:
            try:
                event, value = self.events.get_nowait()
            except queue.Empty:
                break
            if event == 'log':
                self.logview.configure(state='normal')
                self.logview.insert('end', value + '\n')
                if int(self.logview.index('end').split('.')[0]) > 700:
                    self.logview.delete('1.0', '101.0')
                self.logview.see('end')
                self.logview.configure(state='disabled')
            if event == 'instances':
                self.table.delete(*self.table.get_children())
                self.rows = {row.index: row for row in value}
                for row in value:
                    self.table.insert('', 'end', iid=row.index, values=(
                        row.index, row.name, '已启动' if row.running else '未启动'))
                running = [row.index for row in value if row.running]
                if self.start_on_refresh and '--instance' in sys.argv:
                    index = sys.argv[sys.argv.index('--instance') + 1:][:1]
                    if index and index[0] in running:
                        self.table.selection_set(index[0])
                    else:
                        self.start_on_refresh = False
                        self.log('指定实例未启动')
                elif len(running) == 1:
                    self.table.selection_set(running[0])
            if event in ('status', 'done'):
                self.status.set(value)
            if event == 'done':
                if self.closing:
                    self.destroy()
                    return
                self.set_busy(False)
                if self.start_on_refresh and self.table.selection():
                    self.start_on_refresh = False
                    self.after_idle(lambda: self.start(False))
        self.after(75, self.receive)

    def stop_work(self):
        self.stop.set()
        self.stop_button.configure(state='disabled')
        self.status.set('正在停止')

    def close(self):
        if self.busy:
            self.closing = True
            self.stop_work()
        else:
            self.destroy()


if __name__ == '__main__':
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=DATA / 'run.log', level=logging.INFO, encoding='utf-8',
                        format='%(asctime)s %(message)s')
    App(start_on_refresh='--start' in sys.argv[1:]).mainloop()
