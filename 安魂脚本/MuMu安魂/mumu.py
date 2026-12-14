from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import xml.etree.ElementTree as ET

import cv2 as cv
import numpy as np

from vision import WIDTH, HEIGHT


class DeviceError(RuntimeError):
    pass


class Stopped(Exception):
    pass


def command(path, *args, timeout=10):
    try:
        output = subprocess.run(
            [str(path), *map(str, args)], capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DeviceError(f'{Path(path).name} 无法完成 {args[0]}：{exc}') from exc
    if output.returncode:
        message = decode(output.stderr or output.stdout).strip()
        raise DeviceError(message or f'{Path(path).name} 返回 {output.returncode}')
    return output.stdout


def decode(data):
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('gb18030', errors='replace')


def find_manager():
    known = shutil.which('MuMuManager.exe')
    if known:
        return known
    script = "(Get-Process MuMuNxMain -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Path)"
    shell = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + script
    try:
        running = decode(command('powershell.exe', '-NoProfile', '-Command', shell, timeout=5)).strip()
        if running and (candidate := Path(running).with_name('MuMuManager.exe')).is_file():
            return str(candidate)
    except DeviceError:
        pass
    for env in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        base = Path(os.environ.get(env, 'C:/Program Files'))
        for folder in ('Netease/MuMuPlayer', 'MuMu Player 12', 'MuMuPlayer'):
            candidate = base / folder / 'nx_main' / 'MuMuManager.exe'
            if candidate.is_file():
                return str(candidate)
    return ''


@dataclass(frozen=True)
class Instance:
    index: str
    name: str
    running: bool
    endpoint: str = ''


class Hub:
    def __init__(self, manager):
        self.manager = Path(manager)
        if not self.manager.is_file():
            raise DeviceError('请选择 MuMu 安装目录 nx_main 下的 MuMuManager.exe')
        self.adb = self.manager.with_name('adb.exe')
        if not self.adb.is_file():
            raise DeviceError('MuMuManager.exe 同目录缺少 adb.exe')

    def instances(self):
        raw = decode(command(self.manager, 'info', '-v', 'all'))
        try:
            info = json.loads(raw)
            return [
                Instance(str(row['index']), row.get('name') or key, bool(row.get('is_android_started')),
                         str(row.get('adb_host_ip') or '') + ':' + str(row['adb_port'])
                         if row.get('adb_port') else '')
                for key, row in info.items() if isinstance(row, dict) and 'index' in row
            ]
        except (ValueError, AttributeError) as exc:
            raise DeviceError('无法读取 MuMu 实例清单') from exc

    def devices(self):
        raw = decode(command(self.adb, 'devices'))
        return {line.split()[0] for line in raw.splitlines() if line.endswith('\tdevice')}

    def configured_endpoint(self, index):
        if not index.isdecimal():
            return ''
        slots = self.manager.parent.parent / 'vms'
        for file in slots.glob(f'MuMuPlayer-*-{index}/MuMuPlayer-*-{index}.nemu'):
            try:
                entries = ET.parse(file).iter()
                for entry in entries:
                    if entry.tag.rsplit('}', 1)[-1] == 'Forwarding' and entry.get('name') == 'ADB_PORT':
                        port = entry.get('hostport', '')
                        if entry.get('hostip') == '127.0.0.1' and port.isdecimal():
                            return '127.0.0.1:' + port
            except (OSError, ET.ParseError):
                continue
        return ''

    def connect(self, instance, stop):
        before = self.devices()
        if stop.is_set():
            raise Stopped()
        raw = decode(command(self.manager, 'adb', '-v', instance.index, '-c', 'connect'))
        after = self.devices()
        reported = re.findall(r'(?:127\.0\.0\.1|localhost):\d+', raw)
        known = reported or [instance.endpoint or self.configured_endpoint(instance.index)]
        endpoints = {('127.0.0.1' + value if value.startswith(':') else value) for value in known if value}
        for value in list(endpoints):
            endpoints.add(value.replace('localhost:', '127.0.0.1:'))
            endpoints.add(value.replace('127.0.0.1:', 'localhost:'))
        matches = endpoints & after
        if not matches and not endpoints:
            matches = {s for s in after - before if re.fullmatch(r'(?:127\.0\.0\.1|localhost):\d+', s)}
        if not matches and len({s.split(':')[-1] for s in endpoints}) == 1 and not stop.is_set():
            endpoint = next((s for s in endpoints if s.startswith('127.0.0.1:')), '')
            if endpoint and re.fullmatch(r'127\.0\.0\.1:\d+', endpoint):
                command(self.adb, 'connect', endpoint)
                matches = self.devices() & endpoints
        if len({s.split(':')[-1] for s in matches}) != 1:
            snippet = ' '.join(raw.split())[:220]
            raise DeviceError(f'实例 {instance.index} 未确认 ADB 连接。请检查 MuMu 实例的 ADB 调试设置。{snippet}')
        return Android(self.adb, sorted(matches)[0], stop)


class Android:
    def __init__(self, adb, serial, stop):
        self.adb, self.serial, self.stop = adb, serial, stop
        self.size = None
        self.raw_capture = True

    def run(self, *args):
        if self.stop.is_set():
            raise Stopped()
        return command(self.adb, '-s', self.serial, *args, timeout=6)

    @staticmethod
    def decode_screen(data):
        # Local MuMu returns an Android RGBA buffer with a 12 or 16 byte header.
        if len(data) < 12:
            return None
        width, height, fmt = struct.unpack_from('<III', data)
        offset = len(data) - width * height * 4
        if not width or not height or fmt not in (1, 2) or offset not in (12, 16):
            return None
        pixels = np.frombuffer(data, np.uint8, offset=offset).reshape(height, width, 4)
        return cv.cvtColor(pixels, cv.COLOR_RGBA2BGR)

    def shot(self):
        image = None
        if self.raw_capture:
            try:
                image = self.decode_screen(self.run('exec-out', 'screencap'))
            except DeviceError:
                pass
            self.raw_capture = image is not None
        if image is None:
            data = self.run('exec-out', 'screencap', '-p')
            image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR) if data else None
        if image is None:
            raise DeviceError('ADB 截图失败')
        height, width = image.shape[:2]
        if not 1.67 <= width / height <= 1.87:
            raise DeviceError(f'当前画面为 {width}×{height}，请将实例设为横屏 16:9')
        self.size = width, height
        return cv.resize(image, (WIDTH, HEIGHT), interpolation=cv.INTER_AREA)

    def point(self, x, y):
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise DeviceError('识别点超出游戏画面')
        width, height = self.size
        return min(width - 1, round(x * width / WIDTH)), min(height - 1, round(y * height / HEIGHT))

    def tap(self, x, y, *_):
        self.run('shell', 'input', 'tap', *self.point(x, y))

    def taps(self, points):
        # One ADB shell invocation keeps the in-game numeric keypad responsive.
        clicks = [self.point(*point) for point in points]
        if self.stop.is_set():
            raise Stopped()
        self.run('shell', ' && '.join(f'input tap {x} {y}' for x, y in clicks))

    def swipe(self, x, y, dx, dy):
        self.run('shell', 'input', 'swipe', *self.point(x, y), *self.point(x + dx, y + dy), 320)

    def nudge(self, forward):
        end = 684 if forward else 944
        self.run('shell', 'input', 'swipe', *self.point(220, 814), *self.point(220, end), 245)

    def step_left(self):
        self.run('shell', 'input', 'swipe', *self.point(220, 814), *self.point(90, 814), 235)
