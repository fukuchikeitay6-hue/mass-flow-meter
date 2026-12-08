"""実機に接続せず、DAQ失敗時の後処理とGUI状態を検証する。"""
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication

# mainの読み込み時も実ドライバーには依存しない。
daq = types.ModuleType('nidaqmx')
daq.Task = MagicMock()
constants = types.ModuleType('nidaqmx.constants')
constants.LineGrouping = types.SimpleNamespace(CHAN_PER_LINE=0)
spec = importlib.util.spec_from_file_location('flow_app', Path(__file__).parents[1] / 'main.py')
main = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'nidaqmx': daq, 'nidaqmx.constants': constants}):
    spec.loader.exec_module(main)


class DeviceTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {'nidaqmx': daq, 'nidaqmx.constants': constants})
        modules.start()
        self.addCleanup(modules.stop)
        daq.Task.reset_mock(side_effect=True)
        self.tasks = [MagicMock() for _ in range(3)]
        daq.Task.side_effect = self.tasks

    def test_normal_lifecycle(self):
        meter = main.FlowMeter()
        meter.close()
        self.tasks[1].write.assert_called_once_with(0, auto_start=True)
        self.tasks[2].write.assert_called_once_with(False, auto_start=True)
        meter.clear()
        meter.clear()
        for task in self.tasks:
            task.close.assert_called_once()

    def test_first_task_failure(self):
        daq.Task.side_effect = RuntimeError('first task')
        with self.assertRaisesRegex(RuntimeError, 'first task'):
            main.FlowMeter()

    def test_initialization_and_cleanup_errors_preserved(self):
        self.tasks[2].do_channels.add_do_chan.side_effect = RuntimeError('register')
        self.tasks[1].close.side_effect = RuntimeError('release')
        with self.assertRaises(RuntimeError) as raised:
            main.FlowMeter()
        self.assertIn('register', str(raised.exception))
        self.assertIn('release', str(raised.exception))
        for task in self.tasks:
            task.close.assert_called_once()

    def test_stop_attempts_both_outputs(self):
        meter = main.FlowMeter()
        for task in self.tasks[1:]:
            task.write.side_effect = RuntimeError('write failed')
        with self.assertRaises(RuntimeError) as raised:
            meter.close()
        self.assertIn('ゼロ設定', str(raised.exception))
        self.assertIn('弁の閉指令', str(raised.exception))
        for task in self.tasks[1:]:
            task.write.assert_called_once()

    def test_release_continues_and_can_retry(self):
        meter = main.FlowMeter()
        self.tasks[1].close.side_effect = RuntimeError('release')
        with self.assertRaises(RuntimeError):
            meter.clear()
        for task in self.tasks:
            task.close.assert_called_once()
        self.tasks[1].close.side_effect = None
        meter.clear()
        self.assertIsNone(meter.ao_task)
        self.assertEqual(self.tasks[0].close.call_count, 1)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.device = MagicMock()
        self.device.read.return_value = 1.25
        self.errors = patch.object(main.MainWindow, 'showError').start()
        self.factory = patch.object(main, 'FlowMeter', return_value=self.device).start()
        self.window = main.MainWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.device.close.side_effect = None
        self.device.clear.side_effect = None
        self.window.close()
        patch.stopall()

    def test_normal_start_set_stop(self):
        self.factory.assert_called_once_with(deviceName='Dev14')
        self.assertIs(self.window.flowMeter, self.device)
        self.assertNotIn('シミュレーション', self.window.windowTitle())
        self.window.flowRateInput.setValue(2)
        self.window.startFlow()
        self.device.write.assert_called_with(2)
        self.assertTrue(self.window.running)
        self.window.flowRateInput.setValue(3)
        self.device.write.assert_called_with(3)
        self.window.updateFlowRate()
        self.assertEqual(self.window.flowRateOutput.text(), '1.25')
        self.window.stopFlow()
        self.assertFalse(self.window.running)
        self.assertTrue(self.window.timer.isActive())
        self.assertTrue(self.window.startButton.isEnabled())

    def test_read_failure_not_repeated(self):
        self.device.read.side_effect = RuntimeError('read')
        self.window.updateFlowRate()
        self.window.updateFlowRate()
        self.errors.assert_called_once()
        self.assertFalse(self.window.timer.isActive())
        self.assertFalse(self.window.startButton.isEnabled())
        self.assertFalse(self.window.flowRateInput.isEnabled())
        self.assertEqual(self.window.flowRateOutput.text(), '—')
        self.device.close.assert_called_once()

    def test_start_failure(self):
        self.device.write.side_effect = RuntimeError('write')
        self.window.startFlow()
        self.assertFalse(self.window.running)
        self.assertTrue(self.window.failed)
        self.device.close.assert_called_once()

    def test_setting_failure(self):
        self.window.startFlow()
        self.device.write.side_effect = RuntimeError('setting')
        self.window.setFlowRate(2)
        self.assertTrue(self.window.failed)
        self.assertFalse(self.window.running)
        self.errors.assert_called_once()

    def test_failed_stop_can_retry_without_restart(self):
        self.window.startFlow()
        self.device.close.side_effect = RuntimeError('stop')
        self.window.stopFlow()
        self.assertIn('停止未確認', self.window.statusLabel.text())
        self.assertTrue(self.window.stopButton.isEnabled())
        self.device.close.assert_called_once()
        self.device.close.side_effect = None
        self.window.stopFlow()
        self.assertFalse(self.window.stopButton.isEnabled())
        self.assertFalse(self.window.startButton.isEnabled())
        self.assertFalse(self.window.timer.isActive())

    def test_exit_releases_even_when_stop_fails(self):
        self.device.close.side_effect = RuntimeError('stop')
        self.device.clear.side_effect = RuntimeError('release')
        self.window.close()
        self.device.clear.assert_called_once()
        self.errors.assert_called_once()
        message = self.errors.call_args.args[0]
        self.assertIn('stop', message)
        self.assertIn('release', message)
        self.assertFalse(self.window.isVisible())

    def test_connection_failure_uses_mock(self):
        self.window.close()
        self.factory.side_effect = RuntimeError('connect')
        self.window = main.MainWindow()
        self.window.show()
        self.app.processEvents()
        self.assertIsInstance(self.window.flowMeter, main.FlowMeterMock)
        self.assertTrue(self.window.startButton.isEnabled())
        self.assertTrue(self.window.flowRateInput.isEnabled())
        self.assertTrue(self.window.timer.isActive())
        self.assertFalse(self.window.failed)
        self.assertIn('シミュレーション', self.window.windowTitle())
        self.window.flowRateInput.setValue(2)
        self.window.startFlow()
        self.assertEqual(self.window.flowMeter.flowRateSet, 2)
        self.window.updateFlowRate()
        self.assertGreaterEqual(float(self.window.flowRateOutput.text()), 2)
        self.window.stopFlow()
        self.assertEqual(self.window.flowMeter.flowRateSet, 0)
        self.window.close()
        self.errors.assert_called_once()


if __name__ == '__main__':
    unittest.main()
