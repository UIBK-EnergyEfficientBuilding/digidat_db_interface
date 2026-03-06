# gui.py
import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from matplotlib.backend_bases import Event
from matplotlib.backends.backend_qt import NavigationToolbar2QT as NavigationToolbar
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.dates import AutoDateLocator, DateFormatter
from matplotlib.figure import Figure
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..datahandler import filter_holidays_from_measurements, mean_of_multiple_devices
from ..dataloader import (
    get_measurements_by_device_nr,
    get_measurements_by_room_id,
    get_measurements_by_sensor_name,
)

VIENNA_TZ = ZoneInfo("Europe/Vienna")


def apply_dark_palette(app: QApplication) -> None:
    """
    Apply a dark Fusion palette to the application.
    """
    app.setStyle("Fusion")
    dark = QtGui.QPalette()
    # (colors omitted for brevity—same as before)
    dark.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(53, 53, 53))
    dark.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(255, 255, 255))
    dark.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor(35, 35, 35))
    dark.setColor(QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor(53, 53, 53))
    dark.setColor(QtGui.QPalette.ColorRole.ToolTipBase, QtGui.QColor(255, 255, 220))
    dark.setColor(QtGui.QPalette.ColorRole.ToolTipText, QtGui.QColor(255, 255, 255))
    dark.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(255, 255, 255))
    dark.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor(53, 53, 53))
    dark.setColor(QtGui.QPalette.ColorRole.ButtonText, QtGui.QColor(255, 255, 255))
    dark.setColor(QtGui.QPalette.ColorRole.BrightText, QtGui.QColor(255, 0, 0))
    dark.setColor(QtGui.QPalette.ColorRole.Highlight, QtGui.QColor(12, 124, 138))
    dark.setColor(QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor(255, 255, 255))
    app.setPalette(dark)


class MeasurementLoader(QMainWindow):
    """Main window for loading and plotting DIGIdat measurements."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Measurement Loader")
        self.resize(600, 500)

        # All available measurement columns
        self.column_names = [
            "BME680_temp_celsius",
            "BME680_rh_percent",
            "BME680_co2eq_ppm",
            "BME680_iaq_calc",
            "BME680_absPress_pa",
            "BME680_voceq_ppm",
            "BME680_confidence",
            "SCD30_co2_ppm",
            "SCD30_tempSens_celsius",
            "SCD30_rhSens_percent",
            "SPS30_pm1p0_ugm3",
            "SPS30_pm2p5_ugm3",
            "SPS30_pm10_ugm3",
            "BME680_rh_percent_corr",
            "SCD30_co2_ppm_corr",
        ]
        self._init_ui()

    def _init_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # — Load Parameters —
        params_box = QGroupBox("Load Parameters")
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        form.setFormAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["Sensor Name", "Device Number", "Room Number"])
        self.mode_combo.currentTextChanged.connect(self._update_id_label)
        form.addRow("Mode:", self.mode_combo)

        self.id_label = QLabel("Sensor Name:")
        self.id_entry = QtWidgets.QLineEdit()
        self.id_entry.setPlaceholderText("e.g. DIGIdat_MSHO_8")
        form.addRow(self.id_label, self.id_entry)

        now = dt.datetime.now(tz=VIENNA_TZ)
        self.start_dt = QDateTimeEdit(
            now - dt.timedelta(weeks=1), calendarPopup=True
        )  # type: ignore

        self.start_dt.setDisplayFormat("dd.MM.yyyy HH:mm")
        form.addRow("Start:", self.start_dt)

        self.end_dt = QDateTimeEdit(now, calendarPopup=True)  # type: ignore
        self.end_dt.setDisplayFormat("dd.MM.yyyy HH:mm")
        form.addRow("End:", self.end_dt)

        self.filter_checkbox = QCheckBox("Filter Holidays and Weekends")
        form.addRow("Filter:", self.filter_checkbox)

        params_box.setLayout(form)
        main_layout.addWidget(params_box)

        # — Variable Selection —
        vars_box = QGroupBox("Select Variables")
        grid = QGridLayout()
        self.column_buttons = {}
        for i, name in enumerate(self.column_names):
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setStyleSheet("""
                QPushButton:checked {
                    background-color: #bcbc21;  /* orange tone */
                    color: #000000;              
                }
            """)
            grid.addWidget(btn, i // 3, i % 3)
            self.column_buttons[name] = btn
        vars_box.setLayout(grid)
        main_layout.addWidget(vars_box)

        # — Load Button —
        self.load_btn = QPushButton(" Load and Plot")
        self.load_btn.setFixedHeight(40)
        self.load_btn.setIcon(QtGui.QIcon.fromTheme("view-refresh"))
        self.load_btn.clicked.connect(self.on_load)
        hbox = QHBoxLayout()
        hbox.addStretch()
        hbox.addWidget(self.load_btn)
        hbox.addStretch()
        main_layout.addLayout(hbox)

    def _update_id_label(self, text: str) -> None:
        if text == "Sensor Name":
            self.id_label.setText("Sensor Name:")
        elif text == "Device Number":
            self.id_label.setText("Device Number:")
        else:
            self.id_label.setText("Room Number:")

    def _reset_load_button(self) -> None:
        """Reset the load button back to its normal, enabled state."""
        self.load_btn.setEnabled(True)
        self.load_btn.setText(" Load and Plot")
        self.load_btn.setIcon(QtGui.QIcon.fromTheme("view-refresh"))

    def on_load(self) -> None:
        ident = self.id_entry.text().strip()
        if not ident:
            QMessageBox.warning(self, "Input Error", "Identifier cannot be empty.")
            return

        selected = [n for n, btn in self.column_buttons.items() if btn.isChecked()]
        if not selected:
            QMessageBox.warning(self, "Input Error", "Select at least one variable.")
            return

        # disable and show loading state
        self.load_btn.setEnabled(False)
        self.load_btn.setText(" Loading…")
        QtWidgets.QApplication.processEvents()

        # Build timestamps
        ts_from = pd.Timestamp(self.start_dt.dateTime().toPyDateTime(), tz=VIENNA_TZ)
        ts_to = pd.Timestamp(self.end_dt.dateTime().toPyDateTime(), tz=VIENNA_TZ)

        df: pd.DataFrame | list[pd.DataFrame]

        # Fetch data via our new API
        try:
            mode = self.mode_combo.currentText()
            if mode == "Sensor Name":
                df = get_measurements_by_sensor_name(
                    sensor_name=ident,
                    from_timestamp=ts_from,
                    to_timestamp=ts_to,
                    column_names=selected,
                )
            elif mode == "Device Number":
                df = get_measurements_by_device_nr(
                    device_nr=ident,
                    from_timestamp=ts_from,
                    to_timestamp=ts_to,
                    column_names=selected,
                )
            else:  # Room Number
                frames = get_measurements_by_room_id(
                    room_id=ident,
                    from_timestamp=ts_from,
                    to_timestamp=ts_to,
                    column_names=selected,
                )
                df = mean_of_multiple_devices(frames)

            if self.filter_checkbox.isChecked():
                df = filter_holidays_from_measurements(df)

            if isinstance(df, list):
                df = df[0]

        except Exception as e:
            self._reset_load_button()
            QMessageBox.critical(self, "Load Error", str(e))
            return

        if df.empty:
            QMessageBox.information(self, "No Data", "No measurements returned.")
        else:
            self._show_plot(df, ident)

        self._reset_load_button()

    def _show_plot(self, df: pd.DataFrame, ident: str) -> None:
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(f"Plot: {ident}")
        dialog.resize(1000, 600)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        face = dialog.palette().window().color().name()
        text_col = dialog.palette().color(QtGui.QPalette.ColorRole.WindowText).name()

        fig = Figure(dpi=100, facecolor=face, edgecolor=face)
        fig.patch.set_linewidth(0)
        ax = fig.add_subplot(111, facecolor=face)

        # Plot each series except DeviceNr/SiteID
        for col in df.columns:
            if col in ("DeviceNr", "SiteID"):
                continue
            ax.scatter(df.index, df[col], s=2, alpha=0.8, label=col)

        # Mark device changes
        if "DeviceNr" in df.columns:
            prev = df["DeviceNr"].shift()
            for ts in df.index[df["DeviceNr"].ne(prev)]:
                if pd.isna(prev.loc[ts]):
                    continue
                y_min, y_max = ax.get_ylim()
                ax.axvline(ts, linestyle="--", linewidth=1, color=text_col)
                ax.text(
                    ts,
                    y_max * 0.98,
                    f"{int(prev.loc[ts])} ",
                    ha="right",
                    va="top",
                    color=text_col,
                )
                ax.text(
                    ts,
                    y_max * 0.98,
                    f" {int(df['DeviceNr'].loc[ts])}",
                    ha="left",
                    va="top",
                    color=text_col,
                )

        if "SiteID" in df.columns:
            prev = df["SiteID"].shift()
            for ts in df.index[df["SiteID"].ne(prev)]:
                if pd.isna(prev.loc[ts]):
                    continue
                y_min, y_max = ax.get_ylim()
                ax.axvline(ts, linestyle="--", linewidth=1, color=text_col)
                ax.text(
                    ts,
                    y_min * 1.03,
                    f"{prev.loc[ts]} ",
                    ha="right",
                    va="bottom",
                    color=text_col,
                )
                ax.text(
                    ts,
                    y_min * 1.03,
                    f" {df['SiteID'].loc[ts]}",
                    ha="left",
                    va="bottom",
                    color=text_col,
                )

        ax.set_xlabel("Time", color=text_col)
        ax.set_ylabel("Value", color=text_col)

        locator = AutoDateLocator()
        formatter = DateFormatter("%d %b %H:%M")
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(formatter)
        for lbl in ax.get_xticklabels():
            lbl.set_rotation(30)
            lbl.set_ha("right")  # type: ignore
            lbl.set_color(text_col)

        for spine in ax.spines.values():
            spine.set_color(text_col)
        ax.tick_params(axis="y", colors=text_col)
        ax.tick_params(axis="x", colors=text_col)

        ax.grid(True, linestyle="--", alpha=0.5)
        legend = ax.legend(loc="upper left", frameon=True)
        legend.get_frame().set_alpha(0.9)

        fig.tight_layout()

        canvas = FigureCanvas(fig)
        canvas.setWindowFlags(
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.WindowMinimizeButtonHint
            | QtCore.Qt.WindowType.WindowMaximizeButtonHint
            | QtCore.Qt.WindowType.WindowCloseButtonHint
        )
        toolbar = NavigationToolbar(canvas, dialog)

        def on_resize(event: Event) -> Any:
            # re-compute tight layout and redraw
            fig.tight_layout()
            canvas.draw_idle()

        # connect the callback
        canvas.mpl_connect("resize_event", on_resize)

        layout.addWidget(toolbar)
        layout.addWidget(canvas)

        dialog.setWindowFlag(QtCore.Qt.WindowType.WindowMinimizeButtonHint, True)
        dialog.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)
        dialog.setWindowFlag(QtCore.Qt.WindowType.Window, True)

        dialog.show()


def main() -> None:
    app = QApplication([])
    if app.palette().color(QtGui.QPalette.ColorRole.Window).valueF() < 0.5:
        apply_dark_palette(app)
    win = MeasurementLoader()
    win.show()
    app.exec()
