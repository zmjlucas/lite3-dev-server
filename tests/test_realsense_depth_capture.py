"""Exercise the RealSense capture boundary using a controlled device frameset."""
import argparse
import io
import struct
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import camera
from src.camera import LatestFrame, realsense_frames


class Array:
    def __init__(self, label, data=b'', shape=(2, 2)):
        self.label, self.data, self.shape = label, data, shape

    def astype(self, dtype, copy=False):
        if dtype != '<u2':
            raise ValueError('Depth must use little-endian 16-bit samples')
        return self

    def tobytes(self):
        return self.data


class Frame:
    def __init__(self, array):
        self.array = array

    def get_data(self):
        return self.array


class Frameset:
    def __init__(self, color, depth):
        self.color, self.depth = Frame(color), Frame(depth)

    def get_color_frame(self):
        return self.color

    def get_depth_frame(self):
        return self.depth


class RealSenseDepthTests(unittest.TestCase):
    def test_automatic_realsense_selection_pins_sdk_serial_for_retry(self):
        serials = []
        def get_info(key):
            return {'physical_port': '/sys/usb/2-7', 'serial': 'sdk-serial-1'}[key]
        device = SimpleNamespace(get_info=get_info,
                                 first_depth_sensor=lambda: SimpleNamespace(get_depth_scale=lambda: .001))
        config = SimpleNamespace(enable_stream=lambda *args: None,
                                 enable_device=lambda value: serials.append(value))
        raw = Frameset(Array('rgb'), Array('depth', b'\x01\x00' * 4))
        pipeline = SimpleNamespace(start=lambda config: SimpleNamespace(get_device=lambda: device),
                                   wait_for_frames=lambda timeout: raw, stop=lambda: None)
        rs = SimpleNamespace(config=lambda: config, pipeline=lambda: pipeline,
                             stream=SimpleNamespace(color='color', depth='depth'),
                             format=SimpleNamespace(bgr8='bgr8', z16='z16'),
                             camera_info=SimpleNamespace(physical_port='physical_port', serial_number='serial'),
                             align=lambda stream: SimpleNamespace(process=lambda frames: frames))
        cv2 = SimpleNamespace(IMWRITE_JPEG_QUALITY=1,
                              imencode=lambda ext, image, options: (True, Array('encoded', b'jpeg')))
        numpy = SimpleNamespace(asanyarray=lambda data: data)
        options = argparse.Namespace(serial=None, width=2, height=2, fps=15,
                                     depth=False, quality=70, camera_sources=[])
        with patch.dict(sys.modules, {'pyrealsense2': rs, 'cv2': cv2, 'numpy': numpy}), \
                patch.object(camera, 'discover_sources', return_value=[]):
            for _ in range(2):
                stream = realsense_frames(options, LatestFrame('realsense'), threading.Event())
                next(stream)
                stream.close()
        self.assertEqual(serials, ['sdk-serial-1'])

    def test_identity_recovers_when_discovery_lags_behind_first_frames(self):
        clock = [0.0]
        device = SimpleNamespace(get_info=lambda key: '/sys/usb/2-7',
                                 first_depth_sensor=lambda: SimpleNamespace(get_depth_scale=lambda: .001))
        config = SimpleNamespace(enable_stream=lambda *args: None)
        raw = Frameset(Array('rgb'), Array('depth', b'\x01\x00' * 4))
        pipeline = SimpleNamespace(start=lambda config: SimpleNamespace(get_device=lambda: device),
                                   wait_for_frames=lambda timeout: raw, stop=lambda: None)
        rs = SimpleNamespace(config=lambda: config, pipeline=lambda: pipeline,
                             stream=SimpleNamespace(color='color', depth='depth'),
                             format=SimpleNamespace(bgr8='bgr8', z16='z16'),
                             camera_info=SimpleNamespace(physical_port='physical_port'),
                             align=lambda stream: SimpleNamespace(process=lambda frames: frames))
        cv2 = SimpleNamespace(IMWRITE_JPEG_QUALITY=1,
                              imencode=lambda ext, image, options: (True, Array('encoded', b'jpeg')))
        numpy = SimpleNamespace(asanyarray=lambda data: data)
        options = argparse.Namespace(serial=None, width=2, height=2, fps=15,
                                     depth=False, quality=70, camera_sources=[])
        frames = LatestFrame('realsense')
        discovered = [{'id': 'front', 'kind': 'd435i', 'usb_path': '/sys/usb/2-7'}]
        with patch.dict(sys.modules, {'pyrealsense2': rs, 'cv2': cv2, 'numpy': numpy}), \
                patch.object(camera, 'time', SimpleNamespace(monotonic=lambda: clock[0])), \
                patch.object(camera, 'discover_sources', side_effect=[[], discovered]):
            stream = realsense_frames(options, frames, threading.Event())
            frames.publish(*next(stream))
            self.assertIsNone(frames.snapshot()[0]['source_id'])
            clock[0] = 3.0
            next(stream)
            self.assertEqual(frames.snapshot()[0]['source_id'], 'front')
            stream.close()

    def test_rgb_and_aligned_depth_are_captured_together_even_without_preview(self):
        data = struct.pack('<4H', 0, 1200, 2500, 3000)
        for preview_depth, resolution in ((False, (2, 2)), (True, (2, 2)), (False, (1920, 1080))):
            with self.subTest(preview_depth=preview_depth, resolution=resolution):
                enabled = []
                stopped = []
                aligned = Frameset(Array('aligned-color'), Array('aligned-depth', data))
                raw = Frameset(Array('unaligned-color'), Array('unaligned-depth', b'incorrect'))
                device = SimpleNamespace(get_info=lambda key: '/sys/usb/2-7',
                                         first_depth_sensor=lambda: SimpleNamespace(get_depth_scale=lambda: .001))
                config = SimpleNamespace(enable_stream=lambda *args: enabled.append(args),
                                         enable_device=lambda serial: None)
                def start(config):
                    if ('depth', 1920, 1080, 'z16', 15) in enabled:
                        raise RuntimeError('Unsupported depth resolution')
                    return SimpleNamespace(get_device=lambda: device)
                pipeline = SimpleNamespace(start=start, wait_for_frames=lambda timeout: raw,
                                           stop=lambda: stopped.append(True))
                rs = SimpleNamespace(config=lambda: config, pipeline=lambda: pipeline,
                                     stream=SimpleNamespace(color='color', depth='depth'),
                                     format=SimpleNamespace(bgr8='bgr8', z16='z16'),
                                     camera_info=SimpleNamespace(physical_port='physical_port'),
                                     align=lambda stream: SimpleNamespace(process=lambda frames: aligned),
                                     colorizer=lambda: SimpleNamespace(colorize=lambda depth: Frame(Array('depth-preview'))))
                cv2 = SimpleNamespace(IMWRITE_JPEG_QUALITY=1, COLOR_RGB2BGR=2,
                                      cvtColor=lambda array, conversion: array,
                                      imencode=lambda ext, image, options: (True, Array('encoded', image.label.encode())))
                numpy = SimpleNamespace(asanyarray=lambda data: data,
                                        hstack=lambda images: Array('+'.join(image.label for image in images)))
                options = argparse.Namespace(serial=None, width=resolution[0], height=resolution[1], fps=15,
                                             depth=preview_depth, quality=70, camera_sources=[])
                frames = LatestFrame('realsense')
                with patch.dict(sys.modules, {'pyrealsense2': rs, 'cv2': cv2, 'numpy': numpy}):
                    stream = realsense_frames(options, frames, threading.Event())
                    preview, image, depth = next(stream)
                    stream.close()
                self.assertEqual(image, b'aligned-color')
                self.assertEqual(depth, (data, 2, 2, .001))
                self.assertEqual(preview, b'aligned-color+depth-preview' if preview_depth else b'aligned-color')
                self.assertIn(('depth', 0, 0, 'z16', 15), enabled)
                self.assertEqual(stopped, [True])

    def test_rgb_preview_remains_available_when_depth_cannot_start(self):
        enabled = []
        device = SimpleNamespace(get_info=lambda key: '/sys/usb/2-7')
        def disable_stream(kind):
            enabled[:] = [entry for entry in enabled if entry[0] != kind]
        config = SimpleNamespace(enable_stream=lambda *args: enabled.append(args),
                                 disable_stream=disable_stream)
        def start(config):
            if any(entry[0] == 'depth' for entry in enabled):
                raise RuntimeError('Depth stream unavailable')
            return SimpleNamespace(get_device=lambda: device)
        frameset = Frameset(Array('rgb'), Array('unused'))
        pipeline = SimpleNamespace(start=start, wait_for_frames=lambda timeout: frameset, stop=lambda: None)
        rs = SimpleNamespace(config=lambda: config, pipeline=lambda: pipeline,
                             stream=SimpleNamespace(color='color', depth='depth'),
                             format=SimpleNamespace(bgr8='bgr8', z16='z16'),
                             camera_info=SimpleNamespace(physical_port='physical_port'))
        cv2 = SimpleNamespace(IMWRITE_JPEG_QUALITY=1,
                              imencode=lambda ext, image, options: (True, Array('encoded', image.label.encode())))
        numpy = SimpleNamespace(asanyarray=lambda data: data)
        options = argparse.Namespace(serial=None, width=1920, height=1080, fps=15,
                                     depth=False, quality=70, camera_sources=[])
        with patch.dict(sys.modules, {'pyrealsense2': rs, 'cv2': cv2, 'numpy': numpy}), \
                patch('sys.stderr', new_callable=io.StringIO):
            stream = realsense_frames(options, LatestFrame('realsense'), threading.Event())
            self.assertEqual(next(stream), (b'rgb', b'rgb', None))
            stream.close()


if __name__ == '__main__':
    unittest.main()
