"""无边框悬浮窗共用的背景取色逻辑：采样窗口四周全透明边距的主色并换算配套文字色"""

import colorsys
import logging
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen

# 采样边距（像素）：窗口四周保留的全透明区域宽度，固定 20px 保证有足够采样点
SAMPLE_MARGIN = 20

# 取色耗时日志开关：排查采样性能时手动改为 True。
# 常态关闭是因为 log_api 调试开关会把整个包的 logger 提到 DEBUG，
# 这条日志会在每秒刷新时刷屏，盖掉真正的 API 日志。
SAMPLE_TIMING_LOG = False

# 单轮刷新允许的最大采样点数，超出则按比例放大步长
MAX_SAMPLES = 10000

# 取色刷新间隔（毫秒）
SAMPLE_INTERVAL_MS = 1000

logger = logging.getLogger(__name__)


class BackgroundSampler:
    """背景取色混入类

    宿主窗口须满足三点：布局四周留 SAMPLE_MARGIN 全透明边距；有 self._dragging
    标记（拖拽中不抓屏）；实现 _apply_color_scheme() 把采样结果（bg_color /
    text_color / hint_color / is_dark）写到自己的子控件上。
    采样节奏由宿主在 showEvent / hideEvent 里调 start_sampling / stop_sampling 决定，
    窗口隐藏后不再抓屏。
    """

    def init_sampling(self, show_sample_border: bool = False) -> None:
        """初始化取色状态与刷新定时器，由宿主在 __init__ 中调用"""
        self.show_sample_border = show_sample_border
        self.is_dark = True
        self.bg_color = (240, 240, 240)  # 默认浅灰色
        self.hue = 210.0  # 默认蓝色调
        self.sat = 0.3
        self.light = 0.5
        self.text_color = "white"
        self.hint_color = "rgba(255,255,255,180)"

        self._color_timer = QTimer(self)
        self._color_timer.setInterval(SAMPLE_INTERVAL_MS)
        self._color_timer.timeout.connect(self._sample_and_update)

    def start_sampling(self) -> None:
        """立即取色一次，随后每秒刷新"""
        if not self._color_timer.isActive():
            self._sample_and_update()
            self._color_timer.start()

    def stop_sampling(self) -> None:
        self._color_timer.stop()

    def sync_debug_config(self, show_sample_border: bool) -> None:
        """按设置页的调试开关决定是否绘制采样区边界"""
        self.show_sample_border = show_sample_border
        self.update()

    def paint_sample_border(self, painter) -> None:
        """调试模式下绘制采样区边界指示线，供宿主 paintEvent 调用"""
        cr = self.layout().contentsRect()
        if cr.width() <= 0 or cr.height() <= 0:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 外边缘：实线（窗口外框 = 采样区外边界）
        outer_pen = QPen(QColor(100, 100, 100, 120), 1, Qt.PenStyle.SolidLine)
        painter.setPen(outer_pen)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        # 内边缘：虚线（控件起始位置 = 采样区内边界）
        inner_pen = QPen(QColor(100, 100, 100, 100), 1, Qt.PenStyle.DashLine)
        painter.setPen(inner_pen)
        painter.drawRect(cr.adjusted(0, 0, -1, -1))

    # ── 采样实现 ─────────────────────────────────────────

    def _sample_and_update(self) -> None:
        """从窗口四周的全透明边距区域采样背景色，更新配色方案"""
        if self._dragging:
            return
        t0 = time.perf_counter()
        screen = self.screen()
        if screen is None:
            return
        geo = self.frameGeometry()
        if geo.width() == 0 or geo.height() == 0:
            return

        t1 = time.perf_counter()
        # 直接抓取窗口区域，避免抓取整个屏幕再裁剪
        pixmap = screen.grabWindow(0, geo.x(), geo.y(), geo.width(), geo.height())
        t2 = time.perf_counter()

        if pixmap.isNull():
            logger.warning("grabWindow 返回空 pixmap")
            return

        img = pixmap.toImage()
        t3 = time.perf_counter()

        r, g, b = self._sample_border_colors(img)
        t4 = time.perf_counter()

        # 直接使用采样到的 RGB 值，避免 HSL 转换带来的颜色偏差
        self.bg_color = (r, g, b)
        self.hue, self.sat, self.light = self._rgb_to_hsl(r, g, b)
        self.is_dark = self.light < 0.5
        if self.is_dark:
            self.text_color = "white"
            self.hint_color = "rgba(255,255,255,180)"
        else:
            self.text_color = "#1a1a1a"
            self.hint_color = "rgba(0,0,0,140)"
        self._apply_color_scheme()
        t5 = time.perf_counter()

        if SAMPLE_TIMING_LOG:
            logger.debug(
                "取色耗时: 总计 %.1fms | grabWindow %.1fms | 边缘采样 %.1fms | 配色 %.1fms | "
                "RGB(%d,%d,%d) HSL(%.0f,%.2f,%.2f) dark=%s",
                (t5 - t0) * 1000,
                (t2 - t1) * 1000,
                (t4 - t3) * 1000,
                (t5 - t4) * 1000,
                r,
                g,
                b,
                self.hue,
                self.sat,
                self.light,
                self.is_dark,
            )

    def _sample_border_colors(self, img) -> tuple[int, int, int]:
        """从布局边距区域（全透明）采样背景主色调

        利用 layout().contentsRect() 确定控件起始位置，
        仅从边距范围内采样，避开子控件的半透明区域。
        自动调整采样步长，控制总采样点数不超过 1 万。
        按频率取前 70% 的数据进行平均，过滤异常颜色。
        """
        w, h = img.width(), img.height()
        if w == 0 or h == 0:
            return (128, 128, 128)

        cr = self.layout().contentsRect()
        # 边距宽度（图片坐标）
        ml = cr.left()
        mr = w - cr.right()
        mt = cr.top()
        mb = h - cr.bottom()

        # 四个不重叠的边距矩形: (x1, y1, x2, y2)
        rects = [
            (0, 0, w, mt),  # 上边距
            (0, h - mb, w, h),  # 下边距
            (0, mt, ml, h - mb),  # 左边距（排除上下角）
            (w - mr, mt, w, h - mb),  # 右边距（排除上下角）
        ]

        # 预估总采样点数（step=1 时）
        total_pixels = sum((rx2 - rx1) * (ry2 - ry1) for rx1, ry1, rx2, ry2 in rects)

        # 自动调整 step，控制采样点数不超过 1 万
        step = 1
        if total_pixels > MAX_SAMPLES:
            step = max(1, int((total_pixels / MAX_SAMPLES) ** 0.5))

        # 采样所有像素，统计颜色频率
        color_freq: dict[tuple[int, int, int], int] = {}
        total_count = 0
        for rx1, ry1, rx2, ry2 in rects:
            for y in range(ry1, ry2, step):
                for x in range(rx1, rx2, step):
                    if 0 <= x < w and 0 <= y < h:
                        c = QColor(img.pixel(x, y))
                        rgb = (c.red(), c.green(), c.blue())
                        color_freq[rgb] = color_freq.get(rgb, 0) + 1
                        total_count += 1

        if total_count == 0:
            return (128, 128, 128)

        # 按频率降序排序
        sorted_colors = sorted(color_freq.items(), key=lambda x: x[1], reverse=True)

        # 取前 70% 的数据（按频率累加）
        target_count = int(total_count * 0.7)
        r_sum = g_sum = b_sum = count = 0
        for rgb, freq in sorted_colors:
            if count >= target_count:
                break
            r_sum += rgb[0] * freq
            g_sum += rgb[1] * freq
            b_sum += rgb[2] * freq
            count += freq

        if count == 0:
            return (128, 128, 128)
        return (r_sum // count, g_sum // count, b_sum // count)

    @staticmethod
    def _rgb_to_hsl(r: int, g: int, b: int) -> tuple[float, float, float]:
        """RGB → (H: 0-360, S: 0-1, L: 0-1)"""
        h, light, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        return (h * 360.0, s, light)
