import math
from pathlib import Path
import time
from datetime import datetime

import cv2 as cv

from mumu import DeviceError, Stopped
from vision import WIDTH, HEIGHT, RESULT, QUEUE_POINT


TARGET = (1410, 980)
MOKONG_STATION = (1407, 980)
DRY_ROUNDS_BEFORE_SWITCH = 5
LINE_SWITCH_COOLDOWN = 90


class WorkflowError(RuntimeError):
    pass


class ScreenPending(WorkflowError):
    """A missing HUD is not a failed camera adjustment."""


class Player:
    def __init__(self, name, device, vision, write, diagnostics, resume=False):
        self.name, self.dev, self.v = name, device, vision
        self.write = write
        self.diagnostics = Path(diagnostics)
        self.resume = resume
        self.frame = None
        self.prepared = False
        self.ready_at = 0
        self.pending_since = None
        self.result_seen = False
        self.rolled = 0
        self.fallback_index = 0
        self.spirit_misses = 0
        self.navigation_deadline = None
        self.startup_deadline = None
        self.map_misses = 0
        self.previous_coords = None
        self.mobile_layout = True
        self.alignment_misses = 0
        self.nudges = 0
        self.world_misses = 0
        self.side_station = '墨攻' in name
        self.station = MOKONG_STATION if self.side_station else TARGET
        self.position_misses = 0
        self.lines = None
        self.line = None
        self.line_requested = None
        self.line_deadline = 0
        self.line_check_at = 0
        self.line_misses = 0
        self.dry_rounds = 0
        self.next_line_switch = 0
        self.recent_lines = []

    def log(self, message):
        self.write(f'[{self.name}] {message}')

    def sleep(self, seconds):
        if self.dev.stop.wait(seconds):
            raise Stopped()

    def capture(self):
        self.frame = self.dev.shot()
        return self.frame

    def awake(self):
        frame = self.capture()
        for _ in range(3):
            if not self.v.idle(frame):
                break
            self.log("检测到休眠，点击屏幕中央唤醒")
            self.dev.tap(935, 530)
            self.wait(lambda f: not self.v.idle(f), 2.1)
            frame = self.frame
            if not self.v.idle(frame):
                self.sleep(.25)
                frame = self.capture()
        return frame

    def wait(self, predicate, seconds, interval=.22):
        deadline = time.monotonic() + seconds
        while True:
            signal = predicate(self.capture())
            if signal:
                return signal
            if time.monotonic() >= deadline:
                return None
            self.sleep(interval)

    def near(self, coords):
        tolerance = 1 if self.side_station else 11
        return bool(coords) and len(coords) == 2 and all(
            abs(value - target) <= tolerance for value, target in zip(coords, self.station)
        )

    def map_number(self, track, index, value):
        x, y, scale = track
        def at(dx, dy):
            return round(x + dx * scale), round(y + dy * scale)

        self.dev.tap(*at((-188, -118)[index], 0))
        key = self.wait(lambda f: self.v.find(
            f, 'assets/keypad', (*at(-63, -140), *at(65, -41)), .78,
            (scale, scale * .94, scale * 1.06)), 3)
        if not key:
            raise WorkflowError('坐标数字键盘未出现')
        # The confirmed bottom-right key anchors the 3-column keypad.
        kx, ky, ks = key
        def digit(col, row):
            return round(kx + 89 * (col - 2) * ks), round(ky + 89 * (row - 3) * ks)
        points = [digit(0, 3)] * 8
        for number in str(value):
            n = int(number)
            points.append(digit((n - 1) % 3, 2 - (n - 1) // 3) if n else digit(1, 3))
        self.dev.taps([*points, digit(2, 3)])
        self.sleep(.30)

    def mobile_map_numbers(self, frame):
        return self.v.numbers(frame, (101, 953, 329, 995), single_line=True)

    def require_tingen_map(self):
        area = self.v.mobile_map_area(self.frame)
        if not any(name in area for name in ('廷根', '庭根', '延根')):
            label = '俱乐部' if '俱乐部' in area else (area or '无法识别')
            raise WorkflowError(f'当前地图「{label}」不是廷根，请回到廷根主画面后重试')

    def confirm_map_station(self):
        close = self.v.mobile_map_close(self.frame)
        if not close:
            raise WorkflowError('地图坐标已匹配，但未识别到地图关闭按钮')
        self.dev.tap(*close)
        coords = self.wait(lambda f: self.near(self.v.coords(f, self.mobile_layout)), 3)
        if coords:
            self.log('关图后已确认角色在目标站位附近')
            self.map_misses = 0
            return
        self.map_misses += 1
        if self.map_misses >= 3:
            raise WorkflowError('地图坐标与目标一致，但关图后无法确认角色已到达')
        self.log('地图坐标已匹配，角色位置尚未确认，稍后重新检查')
        self.ready_at = time.monotonic() + 2
        return False

    def enter_mobile_target(self):
        original = self.mobile_map_numbers(self.frame)
        if len(original) != 3:
            raise WorkflowError(f'无法识别地图初始坐标 {original}')
        for index, expected in enumerate(self.station):
            if original[index] == expected:
                continue
            field_x = 131 if index == 0 else 128 + 18 * (len(str(original[0])) + 1)
            self.dev.tap(field_x, 973)
            key = self.wait(lambda f: self.v.find(
                f, 'assets/mobile_delete', (125, 843, 301, 925), .78, (1, .95, 1.05)), 2.5)
            if not key:
                raise WorkflowError('手机触控数字键盘未出现')
            kx, ky, scale = key
            def cell(col, row):
                return round(kx + 98 * col * scale), round(ky + 98 * (row - 3) * scale)
            points = [cell(0, 3)] * len(str(original[index]))
            for digit in str(expected):
                n = int(digit)
                points.append(cell((n - 1) % 3, 2 - (n - 1) // 3) if n else cell(1, 3))
            self.dev.taps([*points, cell(2, 3)])
            self.sleep(.35)
            original[index] = expected
            values = self.mobile_map_numbers(self.capture())
            if values[:2] != original[:2]:
                raise WorkflowError(f'手机地图坐标回读为 {values}，应为 {original}')
        return self.v.track(self.frame)

    def navigate(self):
        frame = self.awake()
        if self.v.dice(frame):
            self.roll()
            return False
        if self.v.result(frame):
            self.log('关闭上次安魂成功的结算页')
            self.dev.tap(935, 925)
            self.sleep(.45)
            frame = self.capture()
        if self.v.panel(frame):
            if self.interact_panel():
                return False
            frame = self.frame
        if self.v.hud_overlay(frame):
            close = self.v.find(frame, 'assets/mobile_panel_close', (1680, 0, 1810, 115), .76)
            if close:
                self.dev.tap(*close)
                self.wait(self.v.mobile, 2.3)
                frame = self.frame
        if self.v.idle(frame):
            self.ready_at = time.monotonic() + 3
            return False
        map_open = self.mobile_layout and bool(self.v.mobile_map(frame))
        if not map_open and not self.v.world(frame) and not self.v.coords(frame, self.mobile_layout):
            now = time.monotonic()
            if self.startup_deadline is None:
                self.startup_deadline = now + 35
                self.log('等待过场结束并返回游戏主画面')
            if now < self.startup_deadline:
                self.ready_at = now + 2
                return False
            raise WorkflowError('请先让角色停在游戏主画面')
        self.startup_deadline = None
        if self.v.panel(frame) or self.v.dice(frame) or self.v.hud_overlay(frame):
            raise WorkflowError('请先让角色停在游戏主画面')
        if self.resume:
            if self.near(self.v.coords(frame, self.mobile_layout)) or (
                not self.side_station and self.v.scene(frame) is not None
            ):
                self.log('已在目标区域，跳过地图追踪')
                return
            raise WorkflowError('无法确认当前位置，请关闭“已到场”后重试')
        if self.near(self.v.coords(frame, self.mobile_layout)):
            self.log('当前坐标已在目标附近')
            return
        self.log(f'打开廷根地图并输入 {self.station[0]},{self.station[1]}')
        if not map_open:
            self.dev.tap(*((1602, 106) if self.mobile_layout else (1753, 109)))
        if self.mobile_layout:
            if not map_open and not self.wait(self.v.mobile_map, 5):
                self.map_misses += 1
                if self.map_misses >= 3:
                    raise WorkflowError('多次未识别到手机版地图')
                self.log('地图暂未打开，等主画面恢复后重试')
                self.ready_at = time.monotonic() + 3
                return False
            self.require_tingen_map()
            if self.near(tuple(self.mobile_map_numbers(self.frame)[:2])):
                return self.confirm_map_station()
            track = self.enter_mobile_target()
            if not track:
                if self.near(tuple(self.mobile_map_numbers(self.frame)[:2])):
                    return self.confirm_map_station()
                raise WorkflowError('输入坐标后未找到追踪按钮')
            self.map_misses = 0
            self.dev.tap(*track)
            self.navigation_deadline = time.monotonic() + 150
            self.ready_at = time.monotonic() + 3
            self.log('追踪已点击，等待自动寻路')
            return False
        track = self.wait(self.v.track, 6)
        if not track:
            raise WorkflowError('地图没有出现「追踪」，请确认当前角色在廷根')
        x, y, scale = track
        numbers_box = (max(0, round(x - 225 * scale)), max(0, round(y - 15 * scale)),
                       round(x - 41 * scale), min(HEIGHT, round(y + 19 * scale)))
        original = self.v.numbers(self.frame, numbers_box, single_line=True)
        if len(original) != 3:
            raise WorkflowError('未能读出地图的三栏坐标')
        for index, expected in enumerate(self.station):
            if original[index] == expected:
                continue
            self.map_number(track, index, expected)
            original[index] = expected
            values = self.v.numbers(self.capture(), numbers_box, single_line=True)
            if values != original:
                raise WorkflowError(f'地图坐标回读为 {values}，应为 {original}')
        track = self.v.track(self.frame)
        if not track:
            raise WorkflowError('回读后未找到地图追踪按钮')
        self.dev.tap(*track)
        self.navigation_deadline = time.monotonic() + 150
        self.ready_at = time.monotonic() + 3
        self.log('追踪已点击，等待自动寻路')
        return False

    def arrived(self):
        frame = self.awake()
        if self.v.mobile_map(frame):
            self.require_tingen_map()
            close = self.v.mobile_map_close(frame)
            if close:
                self.dev.tap(*close)
        elif self.v.track(frame):
            close = self.v.find(frame, 'templates/map_close', (1600, 0, WIDTH, 160), .78)
            if close:
                self.dev.tap(*close)
        current = self.v.coords(frame, self.mobile_layout) if not self.v.mobile_map(frame) and not self.v.idle(frame) else None
        if self.near(current) and current == self.previous_coords:
            self.navigation_deadline = None
            self.log(f'已到达 {current[0]},{current[1]}')
            return True
        self.previous_coords = current
        if time.monotonic() >= self.navigation_deadline:
            raise WorkflowError(f'寻路超时，最后识别坐标 {current}')
        self.ready_at = time.monotonic() + 1.5
        return False

    def ensure_line(self):
        now = time.monotonic()
        switch_due = self.dry_rounds >= DRY_ROUNDS_BEFORE_SWITCH and now >= self.next_line_switch
        if self.lines is None or (not self.line_requested and not switch_due and now < self.line_check_at):
            return True
        frame = self.awake()
        if self.line and not self.line_requested and (self.v.panel(frame) or self.v.dice(frame) or self.v.result(frame)):
            return True
        if self.v.hud_overlay(frame):
            close = self.v.find(frame, 'assets/mobile_panel_close', (1680, 0, 1810, 115), .76)
            if close:
                self.dev.tap(*close)
                self.ready_at = time.monotonic() + .7
                return False
        current = self.v.current_line(frame)
        if self.line_requested:
            if current == self.line_requested and (self.v.world(frame) or self.v.coords(frame, self.mobile_layout)):
                self.sleep(.35)
                confirmation = self.capture()
                if self.v.current_line(confirmation) == current and (
                    self.v.world(confirmation) or self.v.coords(confirmation, self.mobile_layout)
                ):
                    self.lines.claim(current)
                    self.line = current
                    self.line_requested = None
                    self.dry_rounds = 0
                    self.line_check_at = time.monotonic() + 3
                    self.log(f'已切换并确认线路「{self.line}」')
                    return True
            if current == self.line_requested and time.monotonic() < self.line_deadline + 15:
                self.ready_at = time.monotonic() + 1.5
                return False
            if time.monotonic() >= self.line_deadline:
                if current == self.line and self.lines.claim(current):
                    self.line_requested = None
                    self.next_line_switch = time.monotonic() + LINE_SWITCH_COOLDOWN
                    self.log(f'切线未生效，仍在「{current}」，稍后再试')
                    return True
                raise WorkflowError(f'切换线路未确认。目标「{self.line_requested}」，当前「{current or "未知"}」')
            self.ready_at = time.monotonic() + 1.5
            return False
        if not current:
            self.line_misses += 1
            if self.line_misses >= 5:
                raise WorkflowError('未识别到右上角廷根线路，暂无法确认实例之间已分线')
            self.ready_at = time.monotonic() + 2
            return False
        self.line_misses = 0
        can_keep_current = (current == self.line and not switch_due) or self.line is None
        if can_keep_current and self.lines.reserve(current):
            if not self.v.coords(frame, self.mobile_layout) and self.v.line_options(frame):
                self.dev.tap(1659, 22)
                self.ready_at = time.monotonic() + .6
                return False
            self.lines.claim(current)
            if self.line is None:
                self.log(f'使用当前线路「{current}」')
            self.line = current
            self.line_check_at = time.monotonic() + 3
            return True
        options = self.v.line_options(frame)
        if not options:
            self.dev.tap(1659, 22)
            options = self.wait(self.v.line_options, 4)
        if not options:
            if switch_due and current == self.line:
                self.next_line_switch = time.monotonic() + LINE_SWITCH_COOLDOWN
                self.log('本次未读出线路菜单，稍后再试换线')
                self.ready_at = time.monotonic() + 2
                return False
            raise WorkflowError('打开右上角线路菜单后未读出可选线路')
        choices = sorted((item for item in options if item[0] != current),
                         key=lambda item: (item[0] != self.line, item[0] in self.recent_lines))
        choice = next((item for item in choices if self.lines.reserve(item[0])), None)
        if not choice:
            self.dev.tap(1659, 22)
            if switch_due and current == self.line:
                self.next_line_switch = time.monotonic() + LINE_SWITCH_COOLDOWN
                self.log('暂无空闲线路，稍后再试换线')
                self.ready_at = time.monotonic() + 2
                return False
            raise WorkflowError('线路列表没有与其余运行实例分开的选项')
        name, x, y = choice
        self.recent_lines = [line for line in self.recent_lines if line != current][-3:] + [current]
        self.nudges = self.alignment_misses = 0
        self.line_requested = name
        self.next_line_switch = time.monotonic() + LINE_SWITCH_COOLDOWN
        self.line_deadline = time.monotonic() + 30
        self.prepared = False
        self.previous_coords = None
        reason = f'连续 {self.dry_rounds} 轮未开始安魂' if switch_due and current == self.line else '线路需要调整'
        self.log(f'{reason}，从「{current}」切换到「{name}」')
        self.dev.tap(x, y)
        self.ready_at = time.monotonic() + 2
        return False

    def queue_world(self, frame):
        if (self.v.panel(frame) or self.v.hud_overlay(frame) or self.v.mobile_map(frame)
                or self.v.dice(frame) or self.v.result(frame) or self.v.idle(frame)):
            return False
        if self.v.world(frame):
            return True
        # The white menu/sun icons can disappear against light scenery after a line change.
        return bool(self.v.spirit(frame) and self.near(self.v.coords(frame, True))
                    and self.v.current_line(frame))

    def align_queue(self, frame):
        started = time.monotonic()
        previous_error = None
        pitch_steps = 0
        for _ in range(9):
            if not self.queue_world(frame):
                raise ScreenPending('主界面未确认，正在复查弹窗、灵视、坐标和线路')
            view = self.v.queue_view(frame)
            if view is None:
                raise WorkflowError('小地图扇形不清晰，保持镜头')
            if view.ready:
                self.nudges = 0
                self.log(f'队列校正耗时 {time.monotonic() - started:.1f} 秒，方向 {view.yaw}°，箭头向下，篮筐 {view.basket[:2]}')
                return view
            if abs(view.error) > 3:
                if previous_error is not None and abs(view.error) >= previous_error - 1:
                    raise WorkflowError('镜头未按预期转动，暂停校正')
                previous_error = abs(view.error)
                dx = max(-620, min(620, view.error * 14))
                self.log(f'小地图方向 {view.yaw}°，横向校正 {dx}')
                self.dev.swipe(1030, 332, dx, 0)
            elif (view.basket and 950 <= view.basket[0] < 1030
                  and 570 <= view.basket[1] <= 810 and self.nudges == 0):
                coords = self.v.coords(frame, True)
                if not self.near(coords):
                    raise ScreenPending('横移前未确认站位')
                self.log(f'队列偏左，短推摇杆向左一步，当前 {coords}')
                self.nudges += 1
                self.dev.step_left()
                self.sleep(.9)
                frame = self.capture()
                if not self.near(self.v.coords(frame, True)):
                    self.prepared = False
                    self.previous_coords = None
                    raise WorkflowError('横移后重新确认站位')
                continue
            elif not view.facing:
                coords = self.v.coords(frame, True)
                if not self.near(coords) or self.nudges >= 3:
                    raise WorkflowError('请微调站位并让小地图箭头朝下')
                # At the southern edge, step forward before stepping back.
                forward = coords[1] >= 981
                self.nudges += 1
                self.log(f'摇杆微调 {"W" if forward else "S"}，当前 {coords}')
                self.dev.nudge(forward)
                self.sleep(.7)
                frame = self.capture()
                if not self.near(self.v.coords(frame, True)):
                    self.prepared = False
                    self.previous_coords = None
                    raise WorkflowError('微移后重新确认站位')
                continue
            elif view.basket and not 570 <= view.basket[1] <= 810 and pitch_steps < 2:
                pitch_steps += 1
                self.dev.swipe(1030, 332, 0, 95 if view.basket[1] < 570 else -95)
            else:
                raise WorkflowError('方向已对准，未确认篮筐在队列右下方，保留视角')
            self.sleep(.26)
            frame = self.capture()
        raise WorkflowError('本次方向校正达到上限')

    def align(self):
        self.log('检查小地图扇形、人物箭头和篮筐' if self.side_station else '寻找台阶与 NPC 一排，调整视角')
        frame = self.awake()
        if self.side_station and not self.queue_world(frame):
            raise ScreenPending('主界面未确认，复查弹窗、灵视、坐标和线路')
        if self.mobile_layout:
            box = (1105, 1003, 1177, 1041)
            mount = self.v.find(frame, 'assets/mobile_dismount', box, .82, (1,)) or self.v.find(
                frame, 'assets/mobile_exit_car', box, .82, (1,))
            if mount:
                self.dev.tap(1142, 992)
                self.sleep(.5)
                frame = self.capture()
        if self.side_station:
            return self.align_queue(frame)
        transform = self.locate_view(frame)
        step = 112 if self.mobile_layout else 235
        # Scan three elevations when the stairs are outside the initial view.
        scan = [(step, 0)] * 23 + [(0, 115)] + [(step, 0)] * 18 + [(0, -230)] + [(step, 0)] * 18
        for dx, dy in scan:
            if transform is not None:
                break
            self.dev.swipe(1030, 332, dx, dy)
            self.sleep(.32)
            transform = self.locate_view(self.capture())
        if transform is None:
            raise WorkflowError('找不到台阶参照画面，可手动对准截图中的台阶后重试')
        direction_x, direction_y = (-1, -1) if self.mobile_layout else (1, 1)
        aim_x, aim_y = self.camera_aim()
        for _ in range(13):
            x, y = self.v.project(transform, *self.reference_aim())
            error_x, error_y = aim_x - x, aim_y - y
            if self.centered(transform):
                self.log('视角已对准')
                return transform
            tolerance_x, tolerance_y = 100, 150
            dx = direction_x * max(-125, min(125, round(error_x * .27))) if abs(error_x) > tolerance_x else 0
            dy = direction_y * max(-85, min(85, round(error_y * .25))) if abs(error_y) > tolerance_y else 0
            self.dev.swipe(1030, 332, dx, dy)
            self.sleep(.34)
            updated = self.locate_view(self.capture())
            if updated is None:
                self.dev.swipe(1030, 332, -dx, -dy)
                self.sleep(.32)
                transform = self.locate_view(self.capture())
                if transform is None:
                    break
                if dx:
                    direction_x *= -1
                if dy:
                    direction_y *= -1
                continue
            new_x, new_y = self.v.project(updated, *self.reference_aim())
            if dx and abs(aim_x - new_x) > abs(error_x) + 8:
                direction_x *= -1
            if dy and abs(aim_y - new_y) > abs(error_y) + 8:
                direction_y *= -1
            transform = updated
        raise WorkflowError('已找到台阶，但无法把人物稳定对准画面')

    def locate_view(self, frame):
        if self.side_station:
            return self.v.queue_view(frame)
        transform = self.v.scene(frame)
        if self.centered(transform) or not self.mobile_layout:
            return transform
        geometry = self.v.stair_geometry(frame)
        return geometry if self.centered(geometry) else transform

    def try_align(self):
        try:
            transform = self.align()
        except ScreenPending as exc:
            self.prepared = False
            self.previous_coords = None
            self.ready_at = time.monotonic() + 2
            self.log(f'{exc}，2 秒后重新检查游戏状态')
            return None
        except WorkflowError as exc:
            self.alignment_misses += 1
            if self.alignment_misses >= 3 and not self.side_station:
                raise
            self.log(f'{exc}。稍后重新尝试')
            if self.side_station and self.alignment_misses == 3:
                self.alignment_misses = 0
                self.prepared = False
                self.previous_coords = None
                self.ready_at = time.monotonic() + 15
                self.log('连续三次定位失败，15 秒后自动重新检查站位并恢复校正')
                path = self.save_diagnostic('queue')
                if path:
                    self.log(f'视角诊断截图 {path}')
                return None
            delay = 1 if self.side_station else 8
            self.ready_at = time.monotonic() + delay
            return None
        except DeviceError as exc:
            if 'Injecting to another application' not in str(exc):
                raise
            self.log('Android 暂未接受拖动，等游戏恢复后再调视角')
            self.ready_at = time.monotonic() + 8
            return None
        self.alignment_misses = 0
        return transform

    def centered(self, transform):
        if transform is None:
            return False
        if self.side_station:
            return transform.ready
        x, y = self.v.project(transform, *self.reference_aim())
        aim_x, aim_y = self.camera_aim()
        return abs(aim_x - x) <= 145 and abs(aim_y - y) <= 150

    def reference_aim(self):
        return QUEUE_POINT if self.side_station else (940, 475)

    def camera_aim(self):
        if self.side_station:
            return self.reference_aim()
        return (935, 638) if self.mobile_layout else (940, 475)

    def close_panel(self):
        if not self.v.panel(self.frame):
            return
        close = self.v.find(self.frame, 'assets/mobile_panel_close', (1680, 0, 1810, 115), .79) or self.v.find(
            self.frame, 'assets/panel_close', (1710, 0, WIDTH, 127), .76)
        if not close:
            if not self.v.panel(self.capture()):
                return
            raise WorkflowError('观察理智面板的关闭按钮未识别')
        self.dev.tap(*close)
        if not self.wait(lambda frame: not self.v.panel(frame), 2.2):
            raise WorkflowError('观察理智面板未关闭')

    def npc_candidates(self, frame, transform, before=None):
        if self.side_station:
            return [QUEUE_POINT]
        points = self.v.npc_points(frame, transform, before)
        # If outlines are faint, sample successive positions along the projected row.
        columns = [555, 645, 735, 825, 965, 1010, 1125, 1195, 1325]
        for offset in range(5):
            column = columns[(self.fallback_index + offset) % len(columns)]
            points.append(self.v.project(transform, column, 472))
        self.fallback_index += 5
        selected = []
        for point in points:
            x, y = point
            if 330 <= x <= 1490 and 300 <= y <= 810 and all(math.dist(point, p) > 35 for p in selected):
                selected.append(point)
        return selected[:7]

    def roll(self, prompt_confirmed=False):
        die = self.v.die(self.frame)
        if die:
            self.dev.tap(*die)
        else:
            # The reference shows a fixed dice area below the confirmed prompt.
            if not prompt_confirmed and not self.v.dice(self.frame):
                raise WorkflowError('骰子提示已消失')
            self.dev.tap(837, 423)
        self.rolled += 1
        self.dry_rounds = 0
        self.pending_since = time.monotonic()
        self.result_seen = False
        self.ready_at = self.pending_since + 2
        self.log(f'已点击第 {self.rolled} 次骰子，等待本实例结算')

    def visit(self):
        if self.pending_since is not None and not self.settle():
            return
        transform = None
        if self.line_requested and not self.ensure_line():
            return
        if not self.prepared:
            if self.navigation_deadline is not None and not self.arrived():
                return
            if self.navigation_deadline is None and self.previous_coords is None and self.navigate() is False:
                return
            if not self.ensure_line():
                return
            transform = self.try_align()
            if transform is None:
                return
            self.prepared = True
        elif not self.ensure_line():
            return
        before = self.frame if transform is not None else self.awake()
        if self.v.dice(before):
            self.roll()
            return
        if self.v.result(before):
            self.pending_since = time.monotonic()
            self.result_seen = False
            self.ready_at = self.pending_since
            return
        if self.v.panel(before):
            if self.interact_panel():
                return
            before = self.capture()
        if not self.v.world(before) and not self.v.coords(before, self.mobile_layout):
            self.world_misses += 1
            if self.world_misses >= 4:
                raise WorkflowError('当前画面未确认是可操作的游戏主界面')
            self.ready_at = time.monotonic() + 3
            return
        self.world_misses = 0
        if self.side_station:
            coords = self.v.coords(before, self.mobile_layout)
            if coords and coords[1] >= 800 and not self.near(coords):
                self.position_misses += 1
                if self.position_misses >= 2:
                    self.position_misses = 0
                    self.prepared = False
                    self.previous_coords = None
                    self.log(f'离开固定站位，当前 {coords}，重新追踪')
                    return
                self.ready_at = time.monotonic() + .5
                return
            self.position_misses = 0
        if transform is None:
            transform = self.locate_view(before)
        if self.side_station and self.centered(transform):
            self.alignment_misses = self.nudges = 0
        if not self.centered(transform):
            transform = self.try_align()
            if transform is None:
                return
            before = self.frame
        spirit = self.v.find(before, 'assets/mobile_spirit', (630, 950, 713, 1020), .72)
        if not spirit:
            self.spirit_misses += 1
            if self.spirit_misses >= 6:
                raise WorkflowError('连续未识别到灵视图标，请检查触屏布局和技能冷却状态')
            self.ready_at = time.monotonic() + 4
            return
        self.spirit_misses = 0
        self.dev.tap(*spirit)
        opened = time.monotonic()
        self.ready_at = opened + 13
        if not self.wait(lambda frame: self.v.spirit_active(before, frame), 3.7):
            if self.side_station and self.queue_world(self.frame):
                self.log('灵视变色较弱，检查近处 NPC 是否可观察')
            else:
                self.log('未确认灵视已开启，稍后重试')
                return
        attempted = False
        for x, y in self.npc_candidates(self.frame, transform, before):
            if time.monotonic() - opened > 9.2:
                break
            if not self.v.world(self.frame) and not self.v.coords(self.frame, self.mobile_layout):
                break
            self.dev.tap(x, y)
            attempted = True
            if not self.wait(self.v.panel, .95):
                continue
            if self.interact_panel():
                return
        self.log('固定点暂不可安魂，等待下一位 NPC' if self.side_station else '本轮暂无可安魂的 NPC')
        if attempted:
            self.record_dry_round()

    def record_dry_round(self):
        self.dry_rounds += 1
        self.log(f'连续未开始安魂 {self.dry_rounds} 轮')

    def interact_panel(self):
        action = self.wait(self.v.panel_action, 2.1)
        if not action:
            action = self.v.panel_action(self.frame, read_text=True)
        if not action:
            if self.v.panel(self.frame):
                self.close_panel()
            self.capture()
            return False
        for attempt in range(2):
            self.dev.tap(*action)
            if self.wait(lambda frame: not self.v.panel(frame), 2.0):
                self.log('已点击安魂并确认面板退出，等待掷骰或结算')
                self.wait_for_ritual()
                return True
            action = self.v.panel_action(self.frame, read_text=True)
            if not action:
                break
        self.log('已看到安魂按钮，但游戏尚未响应，保留面板供下轮确认')
        self.ready_at = time.monotonic() + 2
        return True

    def ritual_screen(self, frame):
        if self.v.result(frame):
            return 'result'
        if self.v.dice(frame):
            return 'dice'
        return None

    def wait_for_ritual(self):
        screen = self.wait(self.ritual_screen, 34, .10)
        if screen == 'dice':
            self.roll()
            return
        if screen == 'result':
            self.dry_rounds = 0
            self.pending_since = time.monotonic()
            self.result_seen = False
            self.ready_at = self.pending_since
            self.log('游戏直接显示安魂结算')
            return
        if self.v.panel(self.frame):
            if self.v.panel_action(self.frame, read_text=True):
                self.log('安魂面板仍有按钮，下轮重新确认')
                return
            self.close_panel()
        elif not self.v.world(self.frame) and not (
            self.v.current_line(self.frame) and self.v.coords(self.frame, self.mobile_layout)
        ):
            hint = self.v.text(self.frame, (590, 60, 1290, 244))
            if '点击骰子' in hint:
                self.roll(prompt_confirmed=True)
                return
            raise WorkflowError('点击安魂后进入了未知画面')
        self.log('这个 NPC 未进入掷骰或结算，下一轮换目标')
        self.record_dry_round()

    def settle(self):
        frame = self.awake()
        result = self.v.result(frame)
        text = '' if result else self.v.text(frame, RESULT)
        failure = any(word in text for word in ('安魂失败', '检定失败', '净化失败'))
        success = result or any(word in text for word in ('安魂成功', '检定成功', '净化成功'))
        if not self.v.dice(frame) and (success or failure):
            self.dry_rounds = 0
            if not self.result_seen:
                self.log('已识别安魂成功' if success else '已识别安魂失败')
                self.result_seen = True
                self.pending_since = time.monotonic()
            self.dev.tap(938, 942)
            self.sleep(.5)
            frame = self.capture()
        if not self.v.dice(frame) and self.v.panel(frame):
            self.close_panel()
            frame = self.capture()
        elapsed = time.monotonic() - self.pending_since
        if (self.result_seen or elapsed >= 10) and not self.v.dice(frame) and not self.v.result(frame) and (
            self.v.world(frame) or (self.v.current_line(frame) and self.v.coords(frame, self.mobile_layout))
        ):
            self.pending_since = None
            self.ready_at = time.monotonic() + 1.5
            return False
        if elapsed > 36:
            raise WorkflowError('骰子点击后仍未回到主画面，请检查结算状态')
        self.ready_at = time.monotonic() + 2
        return False

    def save_diagnostic(self, number):
        if self.frame is None:
            return None
        try:
            self.diagnostics.mkdir(parents=True, exist_ok=True)
            moment = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            path = self.diagnostics / f'{moment}-{number}.png'
            cv.imencode('.png', self.frame)[1].tofile(path)
            return path
        except (OSError, cv.error):
            return None


def run_player(player, index):
    while True:
        player.sleep(max(.15, player.ready_at - time.monotonic()))
        try:
            player.visit()
        except (DeviceError, WorkflowError) as exc:
            path = player.save_diagnostic(index)
            player.log(f'已暂停此实例。{exc}')
            if path:
                player.log(f'诊断截图 {path}')
            return
