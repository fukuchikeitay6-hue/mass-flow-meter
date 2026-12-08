import sys
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QPushButton, QVBoxLayout, QHBoxLayout, QDoubleSpinBox, QLabel, QFormLayout, QMessageBox
from PyQt6.QtCore import QTimer, Qt

import random

class FlowMeterMock:
    def __init__(self):
        self.flowRateSet:float = 0.0
        self.valveOpen = False

    def read(self) -> float:
        return self.flowRateSet + random.random()

    def write(self, value:float) -> None:
        self.flowRateSet = value

    def writeDegital(self, value:bool) -> None:
        self.setValveOpen(value)

    def setValveOpen(self, value: bool) -> None:
        self.valveOpen = value

    def close(self) -> None:
        self.flowRateSet = 0.0
        self.valveOpen = False

    def clear(self) -> None:
        """モックには解放するDAQタスクがない。"""
        pass

class FlowMeter:
    def __init__(self, deviceName: str = "Dev14"):
        import nidaqmx
        from nidaqmx.constants import LineGrouping

        self.ai_task = None
        self.ao_task = None
        self.do_task = None
        try:
            self.ai_task = nidaqmx.Task()
            self.ai_task.ai_channels.add_ai_voltage_chan(f"{deviceName}/ai0")
            self.ao_task = nidaqmx.Task()
            self.ao_task.ao_channels.add_ao_voltage_chan(f"{deviceName}/ao0")
            self.do_task = nidaqmx.Task()
            self.do_task.do_channels.add_do_chan(
                f"{deviceName}/port0/line0",
                line_grouping=LineGrouping.CHAN_PER_LINE,
            )
        except Exception as error:
            try:
                self.clear()
            except Exception as cleanup_error:
                raise RuntimeError(
                    f"接続に失敗しました: {error}\n後処理にも失敗しました: {cleanup_error}"
                ) from error
            raise

    def read(self) -> float:
        """アナログ入力チャンネルから電圧 [V] を1サンプル読み込む。"""
        return self.ai_task.read()

    def write(self, voltage: float) -> None:
        """アナログ出力チャンネルに電圧 [V] を書き込む。"""
        self.ao_task.write(voltage, auto_start=True)

    def setValveOpen(self, value: bool) -> None:
        """デジタル出力をHIGH（True）またはLOW（False）に設定する。"""
        self.do_task.write(value, auto_start=True)

    def close(self) -> None:
        """両方の停止指令を試み、失敗内容をまとめて通知する。"""
        errors = []
        for label, task, value in (
            ("アナログ出力のゼロ設定", self.ao_task, 0),
            ("弁の閉指令", self.do_task, False),
        ):
            if task is not None:
                try:
                    task.write(value, auto_start=True)
                except Exception as error:
                    errors.append(f"{label}: {error}")
        if errors:
            raise RuntimeError("\n".join(errors))

    def clear(self) -> None:
        """一部が失敗しても全タスクの解放を試みる。"""
        errors = []
        for name in ("ao_task", "do_task", "ai_task"):
            task = getattr(self, name)
            if task is not None:
                try:
                    task.close()
                except Exception as error:
                    errors.append(f"{name}の解放: {error}")
                else:
                    setattr(self, name, None)
        if errors:
            raise RuntimeError("\n".join(errors))

class MainWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setWindowTitle("水素ガス流量計")
        self.running = False
        self.failed = False
        self.closing = False
        self.flowMeter = None
        self.createWidget()
        self.startButton.setEnabled(False)
        self.flowRateInput.setEnabled(False)
        self.statusLabel.setText("接続中")
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.updateFlowRate)
        # イベントループ開始後に接続し、失敗時も画面上で通知する。
        QTimer.singleShot(0, self.connectDevice)

    def connectDevice(self):
        if self.closing:
            return
        try:
            self.flowMeter = FlowMeter(deviceName="Dev14")
        except Exception as error:
            self.flowMeter = FlowMeterMock()
            self.setWindowTitle("水素ガス流量計（シミュレーション）")
            self.showError(
                f"機器への接続に失敗しました。モックに切り替えて動作します。\n{error}"
            )
        self.statusLabel.setText("停止中")
        self.startButton.setEnabled(True)
        self.flowRateInput.setEnabled(True)
        self.timer.start()

    def createWidget(self):
        """
        - スタートストップボタン
        - 流量設定
        - 実流量表示
        """
        cw = QWidget()
        self.setCentralWidget(cw)
        layout = QVBoxLayout()
        cw.setLayout(layout)

        buttonLayout = QHBoxLayout()
        layout.addLayout(buttonLayout)
        indicatorLayout = QFormLayout()
        layout.addLayout(indicatorLayout)

        # --- ボタン ---
        self.startButton = QPushButton("start")
        self.startButton.clicked.connect(self.startFlow)
        self.startButton.setDefault(True)
        buttonLayout.addWidget(self.startButton)
        self.stopButton = QPushButton("stop")
        self.stopButton.clicked.connect(self.stopFlow)
        self.stopButton.setEnabled(False)
        buttonLayout.addWidget(self.stopButton)

        # --- 流量設定 ---
        self.flowRateInput = QDoubleSpinBox()
        self.flowRateInput.setRange(0, 5)
        self.flowRateInput.setSingleStep(0.1)
        self.flowRateInput.setValue(1.0)
        self.flowRateInput.valueChanged.connect(self.setFlowRate)
        indicatorLayout.addRow("設定流量: ", self.flowRateInput)

        # --- 流量表示 ---
        self.flowRateOutput = QLabel("—")
        indicatorLayout.addRow("測定流量: ", self.flowRateOutput)
        self.statusLabel = QLabel("停止中")
        indicatorLayout.addRow("状態: ", self.statusLabel)


    def startFlow(self):
        if self.failed or self.closing or self.flowMeter is None:
            return
        try:
            self.flowMeter.write(self.flowRateInput.value())
        except Exception as error:
            self.handleError("運転開始", error)
            return
        self.running = True
        self.startButton.setEnabled(False)
        self.stopButton.setEnabled(True)
        self.statusLabel.setText("運転中")

    def stopFlow(self):
        if self.closing or self.flowMeter is None:
            return
        try:
            self.flowMeter.close()
        except Exception as error:
            # close() は両方の停止指令を試行済み。ここでは自動再試行しない。
            self.handleError("停止", error, stop_failed=True)
            return
        self.running = False
        self.stopButton.setEnabled(False)
        self.startButton.setEnabled(not self.failed)
        self.statusLabel.setText(
            "エラー（停止指令送信済み・再起動が必要）" if self.failed else "停止中"
        )

    def getFlowRate(self) -> float:
        """DAQからのアナログ信号の取得 -> 流量への変換"""
        if self.flowMeter is None:
            self.showError("機器に接続されていません")
            return 0.0
        return self.flowMeter.read()

    def setFlowRate(self, value: float):
        if not self.running or self.failed or self.closing:
            return
        if self.flowMeter is None:
            self.showError("機器に接続されていません")
            return
        try:
            self.flowMeter.write(value)
        except Exception as error:
            self.handleError("設定変更", error)

    def updateFlowRate(self):
        if self.failed or self.closing or self.flowMeter is None:
            return
        if self.flowMeter is None:
            self.showError("機器に接続されていません")
            return
        try:
            flowRate = self.getFlowRate()
            self.flowRateOutput.setText(f"{flowRate:.2f}")
        except Exception as error:
            self.handleError("計測", error)

    def handleError(self, operation, error, *, stop_failed=False):
        self.timer.stop()
        self.failed = True
        self.running = False
        self.startButton.setEnabled(False)
        self.flowRateInput.setEnabled(False)
        self.flowRateOutput.setText("—")
        messages = [f"{operation}に失敗しました: {error}"]
        if not stop_failed and self.flowMeter is not None:
            try:
                self.flowMeter.close()
            except Exception as cleanup_error:
                stop_failed = True
                messages.append(f"停止指令にも失敗しました: {cleanup_error}")
        self.stopButton.setEnabled(stop_failed)
        self.statusLabel.setText(
            "エラー（停止未確認）" if stop_failed
            else "エラー（停止指令送信済み・再起動が必要）"
        )
        self.showError("\n".join(messages))

    def closeEvent(self, event):
        if self.closing:
            event.accept()
            return
        self.closing = True
        self.timer.stop()
        self.startButton.setEnabled(False)
        self.stopButton.setEnabled(False)
        self.flowRateInput.setEnabled(False)
        errors = []
        if self.flowMeter is not None:
            for label, action in (
                ("停止指令（停止未確認）", self.flowMeter.close),
                ("タスク解放", self.flowMeter.clear),
            ):
                try:
                    action()
                except Exception as error:
                    errors.append(f"{label}: {error}")
        if errors:
            self.showError("終了処理に失敗しました。\n" + "\n".join(errors))
        event.accept()

    def showError(self, error: str):
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Critical)
        dialog.setWindowTitle("機器エラー")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(error)
        dialog.exec()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
