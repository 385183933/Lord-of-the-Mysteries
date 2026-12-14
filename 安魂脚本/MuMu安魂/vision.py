from pathlib import Path
import re

import cv2 as cv
import numpy as np


ROOT = Path(__file__).resolve().parent
WIDTH, HEIGHT = 1870, 1060
FULL = (0, 0, WIDTH, HEIGHT)
COORDS = (1670, 169, 1835, 222)
MOBILE_COORDS = (1548, 190, 1669, 220)
HUD = (1080, 0, 1650, 115)
PANEL = (1330, 0, WIDTH, 112)
BUTTON = (1430, 928, WIDTH, HEIGHT)
SPIRIT = (738, 892, 963, 1022)
RESULT = (610, 170, 1260, 640)
LINE_HEADER = (1533, 3, 1671, 36)
LINE_MENU = (1520, 32, 1694, 341)
QUEUE_POINT = (1007, 476)


class QueueView:
    def __init__(self, yaw, facing, basket):
        self.yaw, self.facing, self.basket = yaw, facing, basket

    @property
    def error(self):
        return (14 - self.yaw + 180) % 360 - 180

    @property
    def ready(self):
        return (abs(self.error) <= 3 and self.facing and self.basket is not None
                and 1030 <= self.basket[0] <= 1160 and 570 <= self.basket[1] <= 810)



def read_image(path):
    return cv.imdecode(np.fromfile(path, np.uint8), cv.IMREAD_COLOR)


def crop(frame, box):
    x, y, right, bottom = box
    return frame[y:bottom, x:right]


class Vision:
    def __init__(self):
        cv.setNumThreads(2)
        self.templates = {}
        self.sift = cv.SIFT_create(nfeatures=1150)
        self.matcher = cv.BFMatcher()
        self.scenes = []
        for name, origin, center, scale in (
            ('mobile_stairs', (270, 143), (935, 638), 1.36),
            ('mobile_stairs_alt', (290, 143), (935, 610), 1.36),
            ('stairs', (393, 189), (940, 475), 1),
        ):
            scene = read_image(ROOT / 'assets' / f'{name}.png')
            points, desc = self.sift.detectAndCompute(scene, None)
            normalized = (np.float32([point.pt for point in points]) + origin - center) / scale + (940, 475)
            self.scenes.append((normalized, desc))
        self.ocr = None

    def find(self, frame, name, box=FULL, threshold=.74, scales=(1, .92, 1.08, .82, 1.2)):
        area = crop(frame, box)
        if area.size == 0:
            return None
        gray = cv.cvtColor(area, cv.COLOR_BGR2GRAY)
        if name not in self.templates:
            self.templates[name] = cv.cvtColor(read_image(ROOT / f'{name}.png'), cv.COLOR_BGR2GRAY)
        best = threshold
        hit = None
        for scale in scales:
            template = cv.resize(self.templates[name], None, fx=scale, fy=scale)
            height, width = template.shape
            if width > gray.shape[1] or height > gray.shape[0]:
                continue
            _, score, _, point = cv.minMaxLoc(cv.matchTemplate(gray, template, cv.TM_CCOEFF_NORMED))
            if score >= best:
                best = score
                hit = (box[0] + point[0] + width // 2, box[1] + point[1] + height // 2, scale)
        return hit

    def text(self, frame, box, single_line=False):
        rows = self.ocr_rows(frame, box, single_line)
        if single_line:
            return rows[0][0] if rows and rows[0][1] >= .8 else ''
        rows.sort(key=lambda row: min(point[0] for point in row[0]))
        return ' '.join(row[1] for row in rows)

    def ocr_rows(self, frame, box, single_line=False):
        area = crop(frame, box)
        if area.size == 0:
            return []
        if self.ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self.ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        area = cv.resize(area, None, fx=2, fy=2, interpolation=cv.INTER_CUBIC)
        rows, _ = self.ocr(area, use_cls=False, use_det=not single_line)
        return rows or []

    @staticmethod
    def line_name(text):
        match = re.search(r'(?:廷根|延根|庭根)([\u4e00-\u9fff]{1,6}?牌)', re.sub(r'\s+', '', text))
        return match[1] if match else None

    def current_line(self, frame):
        return self.line_name(self.text(frame, LINE_HEADER, single_line=True))

    def line_options(self, frame):
        options = []
        for bounds, text, confidence in self.ocr_rows(frame, LINE_MENU):
            name = self.line_name(text)
            if name and confidence >= .78:
                x = LINE_MENU[0] + round(sum(point[0] for point in bounds) / 8)
                y = LINE_MENU[1] + round(sum(point[1] for point in bounds) / 8)
                options.append((name, x, y))
        options.sort(key=lambda row: row[2])
        return options if len({row[0] for row in options}) >= 2 else []

    def numbers(self, frame, box, single_line=False):
        return [int(value) for value in re.findall(r'-?\d+', self.text(frame, box, single_line))]

    def coords(self, frame, mobile=None):
        if mobile is None:
            mobile = bool(self.mobile(frame))
        box = MOBILE_COORDS if mobile else COORDS
        if mobile:
            narrow = self.text(frame, (1553, 194, 1658, 219), single_line=True)
            pair = re.fullmatch(r'\s*(\d{3,4})[\s,，-]+(\d{3,4})\s*', narrow)
            if pair:
                return int(pair[1]), int(pair[2])
        values = self.numbers(frame, box, single_line=mobile)
        if len(values) == 2 and all(0 <= n < 5000 for n in values):
            return tuple(values)
        if mobile:
            values = self.numbers(frame, (1515, 184, 1685, 226))
            if len(values) == 2 and all(0 <= n < 5000 for n in values):
                return tuple(values)
        return None

    def mobile(self, frame):
        box = (1650, 0, 1810, 120)
        return self.find(frame, 'assets/mobile_hud', box, .78) or self.find(
            frame, 'assets/mobile_hud_alt', box, .78) or self.find(
            frame, 'assets/mobile_sun', (1635, 126, 1713, 201), .74)

    def world(self, frame):
        return self.mobile(frame) or self.find(frame, 'assets/world_hud', HUD, .76) or self.find(
            frame, 'templates/hud_main', (1210, 925, WIDTH, HEIGHT), .8)

    def idle(self, frame):
        return self.find(frame, 'assets/loading', (780, 930, 1110, 1030), .76)

    def hud_overlay(self, frame):
        return self.find(frame, 'assets/mobile_bag', (1637, 149, 1790, 235), .74) or self.find(
            frame, 'assets/mobile_menu', (1660, 688, 1810, 795), .77)

    def mobile_map(self, frame):
        return self.find(frame, 'assets/mobile_map', (55, 37, 207, 125), .8)

    def mobile_map_area(self, frame):
        box = (96, 895, 285, 951)
        title = self.text(frame, box, single_line=True)
        return title or self.text(frame, box).replace(' ', '')

    def mobile_map_close(self, frame):
        box = (1660, 28, 1800, 133)
        return self.find(frame, 'assets/mobile_map_close', box, .79) or self.find(
            frame, 'assets/mobile_map_close_light', box, .79)

    def spirit(self, frame):
        return self.find(frame, 'assets/mobile_spirit', (585, 920, 755, 1050), .72) or self.find(
            frame, 'assets/spirit', SPIRIT, .72)

    def panel(self, frame):
        return self.find(frame, 'assets/mobile_observe', (1220, 0, 1490, 106), .77) or self.find(
            frame, 'assets/observe', PANEL, .77) or self.find(
            frame, 'templates/panel_observe', PANEL, .8)

    def anhun(self, frame):
        return self.find(frame, 'assets/mobile_anhun', (1350, 940, 1660, 1050), .8) or self.find(
            frame, 'assets/anhun', BUTTON, .78) or self.find(
            frame, 'templates/btn_anhund', BUTTON, .8)

    def panel_action(self, frame, read_text=False):
        if not self.panel(frame):
            return None
        hit = self.anhun(frame)
        if hit:
            return hit
        x0, y0 = 1348, 955
        footer = cv.cvtColor(crop(frame, (x0, y0, 1665, 1040)), cv.COLOR_BGR2HSV)
        gold = cv.inRange(footer, (13, 50, 130), (42, 255, 255))
        _, _, stats, _ = cv.connectedComponentsWithStats(gold)
        for x, y, width, height, area in stats[1:]:
            if 190 <= width <= 280 and 40 <= height <= 66 and area >= .82 * width * height:
                return x0 + x + width // 2, y0 + y + height // 2
        if not read_text:
            return None
        box = (1355, 956, 1638, 1033)
        for bounds, text, confidence in self.ocr_rows(frame, box):
            if text.replace(' ', '') == '安魂' and confidence >= .75:
                x = box[0] + round(sum(point[0] for point in bounds) / 8)
                y = box[1] + round(sum(point[1] for point in bounds) / 8)
                return x, y
        return None

    def dice(self, frame):
        return self.find(frame, 'assets/mobile_dice_hint', (755, 118, 1115, 232), .81) or self.find(
            frame, 'assets/dice_hint', (710, 90, 1165, 236), .76) or self.find(
            frame, 'templates/dice_hint', (710, 90, 1165, 236), .8)

    def die(self, frame):
        box = (690, 320, 1140, 625)
        return self.find(frame, 'assets/mobile_die', box, .71) or self.find(frame, 'assets/die', box, .68)

    def result(self, frame):
        return self.find(frame, 'assets/mobile_result_ok', RESULT, .77) or self.find(
            frame, 'templates/result_ok', RESULT, .78)

    def track(self, frame):
        return self.find(frame, 'assets/track', (0, 365, WIDTH, HEIGHT), .82)

    def scene(self, frame):
        box = (160, 125, 1650, 720)
        area = crop(frame, box)
        points, desc = self.sift.detectAndCompute(area, None)
        if desc is None or len(desc) < 2:
            return None
        references = self.scenes
        for ref_points, ref_desc in references:
            transform = self.match_scene(points, desc, box, ref_points, ref_desc)
            if transform is not None:
                return transform
        return None

    def queue_view(self, frame):
        # The gold fan rotates with the camera. The bright arrow rotates with the avatar.
        # Sample outside the arrow and inside the map rim, clockwise from north.
        angles = np.deg2rad(np.arange(360))[:, None]
        radius = np.arange(18, 48)
        rows = 115 - np.rint(np.cos(angles) * radius).astype(int)
        cols = 1605 + np.rint(np.sin(angles) * radius).astype(int)
        pixels = frame[rows, cols].astype(np.float32)
        gold = np.clip(pixels[:, :, 2] - pixels[:, :, 0] - 12, 0, 52).mean(1)
        scores = np.convolve(np.pad(gold, 17, mode='wrap'), np.ones(35) / 35, 'valid')
        yaw = int(scores.argmax())
        if scores[yaw] < 14 or scores[yaw] - np.median(scores) < 10:
            return None
        facing = bool(self.find(frame, 'assets/face_down', (1593, 98, 1618, 132), .79, (1,)))
        basket = None
        if abs(yaw - 14) <= 5:
            box = (840, 305, 1380, 947)
            basket = self.find(frame, 'assets/basket', box, .72, (1, .92, .84, 1.08, 1.16))
            if not basket:
                basket = self.find(frame, 'assets/basket2', box, .74)
        return QueueView(yaw, facing, basket)

    def match_scene(self, points, desc, box, ref_points, ref_desc):
        pairs = self.matcher.knnMatch(ref_desc, desc, k=2)
        good = [a for a, b in pairs if a.distance < .72 * b.distance]
        if len(good) < 11:
            return None
        origin = np.float32([ref_points[m.queryIdx] for m in good])
        seen = np.float32([points[m.trainIdx].pt for m in good]) + (box[0], box[1])
        transform, inliers = cv.estimateAffinePartial2D(origin, seen, ransacReprojThreshold=5)
        if transform is None or inliers.sum() < 10 or inliers.mean() < .43:
            return None
        matched = origin[inliers.ravel() == 1]
        scale = np.hypot(*transform[0, :2])
        angle = abs(np.degrees(np.arctan2(transform[1, 0], transform[0, 0])))
        if np.ptp(matched[:, 0]) < 145 or np.ptp(matched[:, 1]) < 25:
            return None
        if not (.52 < scale < 2.08 and angle < 14):
            return None
        return transform

    def stair_geometry(self, frame):
        # Closely spaced long stair edges remain visible when weather changes their texture.
        box = (140, 250, 1700, 733)
        gray = cv.cvtColor(crop(frame, box), cv.COLOR_BGR2GRAY)
        lines = cv.HoughLinesP(cv.Canny(gray, 48, 110), 1, np.pi / 180, 70,
                               minLineLength=270, maxLineGap=33)
        if lines is None:
            return None
        probe_x = 710
        levels = []
        for x1, y1, x2, y2 in lines[:, 0]:
            if abs(x2 - x1) > 325 and abs(y2 - y1) < abs(x2 - x1) * .060 and min(x1, x2) < probe_x < max(x1, x2):
                levels.append(y1 + (probe_x - x1) * (y2 - y1) / (x2 - x1))
        if len({int(level / 12) for level in levels}) < 11 or np.ptp(levels) < 155:
            return None
        row_y = float(np.percentile(levels, 90)) + box[1] + 95
        scale = 1.36
        return np.array([[scale, 0, 935 - 940 * scale], [0, scale, row_y - 475 * scale]])

    @staticmethod
    def project(transform, x, y):
        return tuple(round(value) for value in transform @ (x, y, 1))

    def npc_points(self, frame, transform, before=None):
        x1, y1 = self.project(transform, 565, 380)
        x2, y2 = self.project(transform, 1355, 560)
        x1, y1, x2, y2 = max(100, x1), max(180, y1), min(1510, x2), min(815, y2)
        if x2 - x1 < 80 or y2 - y1 < 60:
            return []
        hsv = cv.cvtColor(crop(frame, (x1, y1, x2, y2)), cv.COLOR_BGR2HSV)
        # Red spirit-vision outlines take priority over regular NPCs.
        red = cv.inRange(hsv, (0, 98, 65), (13, 255, 255)) | cv.inRange(hsv, (167, 98, 65), (179, 255, 255))
        if before is not None:
            baseline = cv.cvtColor(crop(before, (x1, y1, x2, y2)), cv.COLOR_BGR2HSV)
            old_red = cv.inRange(baseline, (0, 98, 65), (13, 255, 255)) | cv.inRange(
                baseline, (167, 98, 65), (179, 255, 255))
            red &= ~cv.dilate(old_red, np.ones((5, 5), np.uint8))
        red = cv.morphologyEx(red, cv.MORPH_CLOSE, np.ones((9, 5), np.uint8))
        count, _, stats, _ = cv.connectedComponentsWithStats(red)
        candidates = []
        for left, top, width, height, area in stats[1:count]:
            if 5 <= width <= 120 and 24 <= height <= 215 and area >= 80:
                candidates.append((int(area), (x1 + left + width // 2, y1 + top + height // 2)))
        return [point for _, point in sorted(candidates, reverse=True)]

    def spirit_active(self, before, after):
        box = (350, 240, 1380, 850)
        first = cv.cvtColor(crop(before, box), cv.COLOR_BGR2HSV)
        second = cv.cvtColor(crop(after, box), cv.COLOR_BGR2HSV)
        first_blue = cv.inRange(first, (91, 52, 37), (135, 255, 255)).mean() / 255
        second_blue = cv.inRange(second, (91, 52, 37), (135, 255, 255)).mean() / 255
        if second_blue - first_blue > .048 or first[:, :, 1].mean() - second[:, :, 1].mean() > 20:
            return True
        sky = (245, 130, 925, 310)
        initial_saturation = cv.cvtColor(crop(before, sky), cv.COLOR_BGR2HSV)[:, :, 1].mean()
        active_saturation = cv.cvtColor(crop(after, sky), cv.COLOR_BGR2HSV)[:, :, 1].mean()
        return initial_saturation - active_saturation > 22
