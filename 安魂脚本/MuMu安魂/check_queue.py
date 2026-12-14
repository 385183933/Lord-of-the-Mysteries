"""Replay the 20.49.51.02 desktop recording without connecting to MuMu."""
import sys

import cv2 as cv

from vision import HEIGHT, WIDTH, Vision


def check_recording(path):
    movie = cv.VideoCapture(path)
    if not movie.isOpened() or (movie.get(3), movie.get(4)) != (2560, 1440):
        raise ValueError('请提供原始 2560×1440 桌面录像')
    vision = Vision()
    try:
        for second in (16, 18, 20, 22, 24, 26, 30, 46, 48, 50, 52, 54, 56, 58, 60, 70):
            movie.set(cv.CAP_PROP_POS_FRAMES, round(second * movie.get(cv.CAP_PROP_FPS)))
            ok, desktop = movie.read()
            if not ok:
                raise ValueError(f'无法读取第 {second} 秒')
            frame = cv.resize(desktop[203:1103, 588:2188], (WIDTH, HEIGHT))
            view = vision.queue_view(frame)
            expected = second in (26, 30, 50, 56, 58, 60, 70)
            if view is None or view.ready != expected:
                raise AssertionError(f'{second}s 视角识别异常')
            print(second, view.yaw, view.facing, view.basket, view.ready)
    finally:
        movie.release()


if __name__ == '__main__':
    check_recording(sys.argv[1])
