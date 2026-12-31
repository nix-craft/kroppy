# -*- coding: iso-8859-1 -*-

"""
The main window of krop

Copyright (C) 2010-2025 Armin Straub, http://arminstraub.com
"""

"""
This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 3 of the License, or
(at your option) any later version.
"""

import sys
from os.path import abspath, basename, exists, expanduser, splitext
from shutil import which

from krop.qt import *
from krop.config import PYQT6

if PYQT6:
    from krop.mainwindowui_qt6 import Ui_MainWindow
else:
    from krop.mainwindowui_qt5 import Ui_MainWindow

from krop.viewerselections import ViewerSelections, aspectRatioFromStr
from krop.vieweritem import ViewerItem
from krop.pdfcropper import PdfFile, PdfCropper, PdfEncryptedError, optimizePdfGhostscript
from krop.autotrim import autoTrimMargins
from krop.copiertrim import copierTrimMargins
from krop.activitylog import log
from krop.skipregion import skip_rect, EDGES
from krop.filedialog import configure_qt_open_dialog, qt_file_dialog_requested, use_native_file_dialog


class AspectRatioType:
    def __init__(self, name, width, height):
        self.name = name
        self.width = width
        self.height = height

class AspectRatioTypeManager:

    def __init__(self):
        self.types = []
        self.defaultsUsed = False

    def __iter__(self):
        return iter(self.types)

    def addType(self, name, width, height):
        self.types.append(AspectRatioType(name, width, height))

    def getType(self, index):
        if index >= len(self.types):
            return None
        return self.types[index]

    def addDefaults(self):
        pass

    def settingsCaption(self):
        pass
  
    def saveTypes(self, settings):
        c = self.settingsCaption()
        # if the defaults have been used, we still write them to the config
        # file, making it easier for the user to edit/add, but we append
        # Defaults to the caption so that these get automatically overriden by
        # future versions of krop (which may have updated defaults)
        if self.defaultsUsed:
            c += "Defaults"
        settings.beginWriteArray(c)
        for i in range(len(self.types)):
            t = self.types[i]
            settings.setArrayIndex(i)
            settings.setValue("Name", t.name)
            settings.setValue("Width", t.width)
            settings.setValue("Height", t.height)
        settings.endArray()
  
    def loadTypes(self, settings):
        count = settings.beginReadArray(self.settingsCaption())
        for i in range(count):
            settings.setArrayIndex(i)
            name = settings.value("Name")
            width = float(settings.value("Width"))
            height = float(settings.value("Height"))
            self.addType(name, width, height)
        settings.endArray()
        if count==0:
            self.defaultsUsed = True
            self.addDefaults()

class SelAspectRatioTypeManager(AspectRatioTypeManager):

    def settingsCaption(self):
        return "SelAspectRatios"

    def addDefaults(self):
        self.addType("Flexible aspect ratio", 0, 0)
        self.addType("A4/A5 etc.", 1, 1.414)
        self.addType("A4/A5 etc. (landscape)", 1.414, 1)
        self.addType("Letter", 8.5, 11)
        self.addType("Letter (landscape)", 11, 8.5)
        self.addType("Legal", 8.5, 14)
        self.addType("Legal (landscape)", 14, 8.5)

class DeviceTypeManager(AspectRatioTypeManager):

    def settingsCaption(self):
        return "DeviceTypes"

    def addDefaults(self):
        self.addType("No fitting", 0, 0)
        self.addType("4:3 eReader", 4, 3)
        self.addType("4:3 eReader (widescreen)", 3, 4)
        self.addType("Nook 1st Ed.", 600, 730)
        self.addType("Nook 1st Ed. (widescreen)", 730, 600)


class MainWindow(QMainWindow):

    fileName = None

    def __init__(self):
        QMainWindow.__init__(self)
        self.forceQtFileDialog = False

        self.selAspectRatioTypes = SelAspectRatioTypeManager()
        self.deviceTypes = DeviceTypeManager()

        self._viewer = ViewerItem(self)

        self.ui=Ui_MainWindow()
        self.ui.setupUi(self)
        self.setWindowTitle("kroppy")
        help_menu = self.menuBar().addMenu(self.tr("&Help"))
        about = QAction(self.tr("About kroppy"), self)
        menu_role = getattr(QAction, "MenuRole", None)
        about_role = getattr(menu_role, "AboutRole", None) if menu_role else getattr(QAction, "AboutRole", None)
        if about_role is not None:
            about.setMenuRole(about_role)
        about.triggered.connect(self.slotAbout)
        help_menu.addAction(about)
        changelog = QAction(self.tr("View Changelog"), self)
        no_role = getattr(menu_role, "NoRole", None) if menu_role else getattr(QAction, "NoRole", None)
        if no_role is not None:
            changelog.setMenuRole(no_role)
        changelog.triggered.connect(self.slotChangelog)
        help_menu.addAction(changelog)
        settings_menu = self.menuBar().addMenu(self.tr("&Settings"))
        log_prefs = QAction(self.tr("Run log..."), self)
        log_prefs.triggered.connect(self.slotLogPreferences)
        settings_menu.addAction(log_prefs)
        self.actionVerboseLog = QAction(self.tr("Verbose analysis log"), self)
        self.actionVerboseLog.setObjectName("actionVerboseLog")
        self.actionVerboseLog.setCheckable(True)
        self.actionVerboseLog.setToolTip(self.tr(
            "Write every analysis job, measurement, and scheduler decision to the run log. "
            "You can also pass --log-level verbose or set KROPPY_LOG_LEVEL=verbose."))
        self.actionVerboseLog.toggled.connect(self.slotVerboseLog)
        settings_menu.addAction(self.actionVerboseLog)
        self.syncVerboseLogAction()
        self._analysis_job = None
        self._analysis_jobs = []
        from krop.analyzepanel import AnalysisPanel
        self.analysisPanel = AnalysisPanel(self)
        self.analysisPanel.page_requested.connect(self.slotShowAnalysisPage)
        self.analysisPanel.focus_changed.connect(self._refocusAnalysis)
        self.analysisPanel.threshold_changed.connect(self._reanalyze)
        self.analysisPanel.highlight_requested.connect(self._showImageHighlight)
        self.analysisPanel.preview_changed.connect(self._updatePreview)
        self.analysisPanel.visibilityChanged.connect(self._analysisDockVisibility)
        self._preview_hold = False
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        try:
            dock_right = Qt.DockWidgetArea.RightDockWidgetArea
        except AttributeError:
            dock_right = Qt.RightDockWidgetArea
        self.addDockWidget(dock_right, self.analysisPanel)
        from krop.logpanel import LogPanel
        self.logPanel = LogPanel(self)
        try:
            dock_bottom = Qt.DockWidgetArea.BottomDockWidgetArea
        except AttributeError:
            dock_bottom = Qt.BottomDockWidgetArea
        self.addDockWidget(dock_bottom, self.logPanel)
        view_menu = self.menuBar().addMenu(self.tr("&View"))
        self.actionAnalysis = QAction(self.tr("Analysis"), self)
        self.actionAnalysis.setCheckable(True)
        self.actionAnalysis.setChecked(False)
        self.actionAnalysis.toggled.connect(self.analysisPanel.setVisible)
        self.analysisPanel.visibilityChanged.connect(self.actionAnalysis.setChecked)
        view_menu.addAction(self.actionAnalysis)
        self.actionLog = QAction(self.tr("Log"), self)
        self.actionLog.setObjectName("actionLog")
        self.actionLog.setCheckable(True)
        self.actionLog.setChecked(False)
        self.actionLog.setShortcut(self.tr("Ctrl+Shift+L"))
        self.actionLog.setToolTip(self.tr(
            "Show or hide the run log panel. New lines appear as they are written. "
            "Shortcut: Ctrl+Shift+L."))
        self.actionLog.setStatusTip(self.actionLog.toolTip())
        self.actionLog.toggled.connect(self.logPanel.setVisible)
        self.logPanel.visibilityChanged.connect(self.actionLog.setChecked)
        view_menu.addAction(self.actionLog)
        self.addAction(self.actionLog)
        self.analysisPanel.hide()
        self.logPanel.hide()

        # these options are awkwardly named and possibly confusing, so they are
        # not shown by default
        self.ui.labelAllowedChanges.hide()
        self.ui.editAllowedChanges.hide()
        self.ui.labelSensitivity.hide()
        self.ui.editSensitivity.hide()

        # self.ui.tabWidget.

        # http://standards.freedesktop.org/icon-naming-spec/icon-naming-spec-latest.html
        self.setWindowIcon(QIcon.fromTheme('edit-cut'))
        self.ui.actionOpenFile.setIcon(QIcon.fromTheme('document-open'))
        self.ui.actionKrop.setIcon(QIcon.fromTheme('face-smile'))
        self.ui.actionZoomIn.setIcon(QIcon.fromTheme('zoom-in'))
        self.ui.actionZoomOut.setIcon(QIcon.fromTheme('zoom-out'))
        self.ui.actionFitInView.setIcon(QIcon.fromTheme('zoom-fit-best'))
        self.ui.actionPreviousPage.setIcon(QIcon.fromTheme('go-previous'))
        self.ui.actionNextPage.setIcon(QIcon.fromTheme('go-next'))
        self.ui.actionFirstPage.setIcon(QIcon.fromTheme('go-first'))
        self.ui.actionLastPage.setIcon(QIcon.fromTheme('go-last'))
        self.ui.actionTrimMargins.setIcon(QIcon.fromTheme('transform-crop'))
        self.ui.actionTrimMarginsAll.setIcon(QIcon.fromTheme('transform-crop'))
        # self.ui.actionTrimMarginsAll.setIcon(QIcon.fromTheme('select-rectangular'))
        # self.ui.actionTrimMarginsAll.setIcon(QIcon.fromTheme('edit-guides'))
        self.ui.actionNewSelection.setIcon(QIcon.fromTheme('select-rectangular'))
        # self.ui.actionNewSelection.setIcon(QIcon.fromTheme('draw-rectangle'))
        self.ui.actionDeleteSelection.setIcon(QIcon.fromTheme('edit-delete'))

        if QIcon.hasThemeIcon('document-open'):
            self.ui.buttonFileSelect.setIcon(QIcon.fromTheme('document-open'))
        else:
            self.ui.buttonFileSelect.setText('...')
            self.ui.buttonFileSelect.setAutoRaise(False)

        if QIcon.hasThemeIcon('go-first') and QIcon.hasThemeIcon('go-previous') \
                and QIcon.hasThemeIcon('go-next') and QIcon.hasThemeIcon('go-last'):
            self.ui.buttonFirst.setIcon(QIcon.fromTheme('go-first'))
            self.ui.buttonPrevious.setIcon(QIcon.fromTheme('go-previous'))
            self.ui.buttonNext.setIcon(QIcon.fromTheme('go-next'))
            self.ui.buttonLast.setIcon(QIcon.fromTheme('go-last'))
        else:
            self.ui.buttonFirst.setText('<<')
            self.ui.buttonPrevious.setText('<')
            self.ui.buttonNext.setText('>')
            self.ui.buttonLast.setText('>>')
            self.ui.buttonFirst.setFlat(False)
            self.ui.buttonPrevious.setFlat(False)
            self.ui.buttonNext.setFlat(False)
            self.ui.buttonLast.setFlat(False)

        # we need to add the action to a widget in order for keyboard shortcuts to work
        self.addAction(self.ui.actionNewSelection)
        self.addAction(self.ui.actionNewSelectionGrid)
        self.addAction(self.ui.actionDeleteSelection)
        self.addAction(self.ui.actionFirstPage)
        self.addAction(self.ui.actionLastPage)

        self.ui.actionOpenFile.triggered.connect(self.slotOpenFile)
        self.ui.actionSelectFile.triggered.connect(self.slotSelectFile)
        self.ui.actionKrop.triggered.connect(self.slotKrop)
        self.ui.actionZoomIn.triggered.connect(self.slotZoomIn)
        self.ui.actionZoomOut.triggered.connect(self.slotZoomOut)
        self.ui.actionFitInView.toggled.connect(self.slotFitInView)
        self.ui.actionPreviousPage.triggered.connect(self.slotPreviousPage)
        self.ui.actionNextPage.triggered.connect(self.slotNextPage)
        self.ui.actionFirstPage.triggered.connect(self.slotFirstPage)
        self.ui.actionLastPage.triggered.connect(self.slotLastPage)
        self.ui.actionDeleteSelection.triggered.connect(self.slotDeleteSelection)
        self.ui.actionNewSelection.triggered.connect(self.slotNewSelection)
        self.ui.actionNewSelectionGrid.triggered.connect(self.slotNewSelectionGrid)
        self.ui.actionTrimMargins.triggered.connect(self.slotTrimMargins)
        self.ui.actionTrimMarginsAll.triggered.connect(self.slotTrimMarginsAll)
        # [trim-all-pages patch] "Trim Margins on all pages" (individual mode)
        self.actionTrimMarginsEveryPage = QAction(self.tr("Trim Margins on all pages"), self)
        self.actionTrimMarginsEveryPage.setObjectName("actionTrimMarginsEveryPage")
        self.actionTrimMarginsEveryPage.setIcon(QIcon.fromTheme('transform-crop'))
        self.actionTrimMarginsEveryPage.setShortcut(self.tr("Ctrl+Shift+T"))
        self.actionTrimMarginsEveryPage.triggered.connect(self.slotTrimMarginsEveryPage)
        self._has_trimmed = False
        _acts = self.ui.toolBar.actions()
        _i = _acts.index(self.ui.actionTrimMarginsAll)
        if _i + 1 < len(_acts):
            self.ui.toolBar.insertAction(_acts[_i+1], self.actionTrimMarginsEveryPage)
        else:
            self.ui.toolBar.addAction(self.actionTrimMarginsEveryPage)
        self.updateTrimEveryPageAction()
        # [copier-trim patch] copier-aware trim + dust filter on the toolbar
        self.checkCopierTrim = QCheckBox(self.tr("Copier trim"), self)
        self.checkCopierTrim.setToolTip(self.tr("Skip the black scanner edge and the white gap, then trim to the page content"))
        self.spinDust = QSpinBox(self)
        self.spinDust.setRange(0, 500)
        self.spinDust.setPrefix(self.tr("Dust "))
        self.spinDust.setSuffix(" px")
        self.spinDust.setToolTip(self.tr("Copier trim: rows/columns with fewer dark pixels than this (in kroppy's preview) count as blank"))
        _s = QSettings()
        self.checkCopierTrim.setChecked(_s.value("Trim/CopierTrim", "true") == "true")
        self.spinDust.setValue(int(_s.value("Trim/Dust", "4")))
        self.checkCopierTrim.toggled.connect(lambda v: QSettings().setValue("Trim/CopierTrim", "true" if v else "false"))
        self.checkCopierTrim.toggled.connect(self._forget_trim_memory)
        self.spinDust.valueChanged.connect(lambda v: QSettings().setValue("Trim/Dust", str(v)))
        self.spinDust.valueChanged.connect(self._forget_trim_memory)
        self.ui.toolBar.addWidget(self.checkCopierTrim)
        self.ui.toolBar.addWidget(self.spinDust)
        self.checkDedup = QCheckBox(self.tr("Merge identical images"), self.ui.tabBasic)
        self.checkDedup.setObjectName("dedupImages")
        self.checkDedup.setToolTip(self.tr(
            "On save, merge byte-identical images into one object. Off by default."))
        self.checkDedup.setChecked(QSettings().value("Save/DedupImages", "false") == "true")
        self.checkDedup.toggled.connect(
            lambda v: QSettings().setValue("Save/DedupImages", "true" if v else "false"))
        basic = getattr(self.ui, "verticalLayout_4", None)
        hard = getattr(self.ui, "checkHardCrop", None)
        index = basic.indexOf(hard) if basic is not None and hard is not None else -1
        if basic is not None and index >= 0:
            basic.insertWidget(index + 1, self.checkDedup)
            # Leave room for the next group-box title so it does not overlap.
            basic.insertSpacing(index + 2, 12)
        elif basic is not None:
            basic.addWidget(self.checkDedup)
        self.checkRecoverCrops = QCheckBox(
            self.tr("Show existing crop boxes as editable selections (open at full page size)"),
            self.ui.tabAdvanced)
        self.checkRecoverCrops.setObjectName("recoverCrops")
        self.checkRecoverCrops.setToolTip(self.tr(
            "When opening a PDF already cropped by kroppy, expand it to the original "
            "page size and show the crop boxes as selections. This is the same option "
            "as on the Open dialog. The system file dialog cannot show that checkbox, "
            "so it is also here."))
        self.checkRecoverCrops.setChecked(self.recoverCrops)
        self.checkRecoverCrops.toggled.connect(self._on_recover_crops_toggled)
        advanced = getattr(self.ui, "verticalLayout_5", None)
        if advanced is not None:
            # Sit above the expanding spacer at the bottom of the Advanced tab.
            index = max(0, advanced.count() - 1)
            advanced.insertWidget(index, self.checkRecoverCrops)
        else:
            self.ui.tabAdvanced.layout().addWidget(self.checkRecoverCrops)
        self._setup_cleanup_controls()
        from krop.textgroups import setup_text_groups
        setup_text_groups(self)
        # [skip-region patch] minimum white gap that counts as a break between regions
        self.spinMinGap = QSpinBox(self)
        self.spinMinGap.setRange(1, 500)
        self.spinMinGap.setPrefix(self.tr("Min gap "))
        self.spinMinGap.setSuffix(" px")
        self.spinMinGap.setToolTip(self.tr("Skip region: white space must be at least this many rows/columns "
            "(in kroppy's preview) to count as a break; smaller gaps are skipped as part of the same region"))
        self.spinMinGap.setValue(int(_s.value("Skip/MinGap", "1")))
        self.spinMinGap.valueChanged.connect(lambda v: QSettings().setValue("Skip/MinGap", str(v)))
        self.ui.toolBar.addWidget(self.spinMinGap)
        self.ui.documentView.customContextMenuRequested.connect(self.slotContextMenu)
        self.ui.editCurrentPage.textEdited.connect(self.slotCurrentPageEdited)
        self.ui.radioSelAll.toggled.connect(self.slotSelectionMode)
        self.ui.radioSelEvenOdd.toggled.connect(self.slotSelectionMode)
        self.ui.radioSelIndividual.toggled.connect(self.slotSelectionMode)
        #  self.ui.editSelExceptions.editingFinished.connect(self.slotSelExceptionsChanged)
        self.ui.editSelExceptions.textEdited.connect(self.slotSelExceptionsEdited)
        self.ui.comboSelAspectRatioType.currentIndexChanged.connect(self.slotSelAspectRatioTypeChanged)
        self.ui.editSelAspectRatio.editingFinished.connect(self.slotSelAspectRatioChanged)
        self.ui.comboDistributeDevice.currentIndexChanged.connect(self.slotDeviceTypeChanged)
        self.ui.editDistributeAspectRatio.editingFinished.connect(self.slotDistributeAspectRatioChanged)
        self.ui.splitter.splitterMoved.connect(self.slotSplitterMoved)
        self.ui.comboRotation.currentIndexChanged.connect(self._forget_trim_memory)
        self.checkRecrop = QCheckBox(self.tr("Re-detect margins (ignore remembered crops)"), self.ui.groupTrimMargins)
        self.checkRecrop.setObjectName("checkRecropFromBeginning")
        self.checkRecrop.setToolTip(self.tr(
            "Search every page's content again instead of reusing the last trim; turns itself off after the next trim."))
        self.checkRecrop.toggled.connect(lambda _v: self._update_trim_labels())
        self.ui.gridLayout_3.addWidget(self.checkRecrop, 4, 0, 1, 2)
        self.checkMaintainOrientation = QCheckBox(self.tr("Maintain orientation"), self.ui.groupTrimMargins)
        self.checkMaintainOrientation.setObjectName("checkMaintainOrientation")
        self.checkMaintainOrientation.setToolTip(self.tr(
            "If a portrait page's crop comes out wider than it is tall, add white space on the more open side "
            "(top or bottom) so it stays portrait. A landscape page that comes out taller than it is wide grows "
            "left or right the same way."))
        saved_orient = QSettings().value("Trim/MaintainOrientation", "false")
        self.checkMaintainOrientation.setChecked(str(saved_orient) == "true")
        self.checkMaintainOrientation.toggled.connect(
            lambda on: QSettings().setValue("Trim/MaintainOrientation", "true" if on else "false"))
        # Own row, so the Trim Margins grid is not three columns wide.
        self.ui.gridLayout_3.addWidget(self.checkMaintainOrientation, 5, 0, 1, 2)

        self.pdfScene = QGraphicsScene(self.ui.documentView)
        self.pdfScene.setBackgroundBrush(self.pdfScene.palette().dark())
        self.pdfScene.addItem(self.viewer)

        self.readSettings()

        # populate combobox with aspect ratio types
        for t in self.selAspectRatioTypes:
            self.ui.comboSelAspectRatioType.addItem(t.name)
        self.ui.comboSelAspectRatioType.addItem("Custom")
        # populate combobox with device types
        for t in self.deviceTypes:
            self.ui.comboDistributeDevice.addItem(t.name)
        self.ui.comboDistributeDevice.addItem("Custom")

        # disable Ghostscript option if gs is not available
        if not which('gs'):
            self.ui.checkGhostscript.setChecked(False)
            self.ui.checkGhostscript.setEnabled(False)

        self.ui.documentView.setScene(self.pdfScene)
        try:
            smooth = QPainter.RenderHint.SmoothPixmapTransform
        except AttributeError:
            smooth = QPainter.SmoothPixmapTransform
        self.ui.documentView.setRenderHint(smooth, True)
        self.ui.documentView.setFocus()
        self._setup_left_panel()


    @property
    def viewer(self):
        return self._viewer

    @property
    def selections(self):
        return self.viewer.selections

    def currentSelectionUpdated(self):
        sel = self.selections.currentSelection
        if sel:
            r = sel.boundingRect()
            self.ui.groupCurrentSel.setEnabled(True)
            index, s = sel.aspectRatioData
            self.ui.comboSelAspectRatioType.setCurrentIndex(index)
            self.ui.editSelAspectRatio.setText(s)
            if index == 0:
                w, h = int(r.width()), int(r.height())
                self.ui.editSelAspectRatio.setText("{} : {}".format(w, h))
        else:
            self.ui.comboSelAspectRatioType.setCurrentIndex(0)
            self.ui.editSelAspectRatio.setText("")
            self.ui.groupCurrentSel.setEnabled(False)

    def readSettings(self):
        settings = QSettings()
        geometry = settings.value("Window/Geometry", "")
        if geometry:
            self.restoreGeometry(geometry)
        from krop.wrapctrl import fit_window_to_screen
        fit_window_to_screen(self)
        splitter = settings.value("Window/Splitter", "")
        self._splitter_state = splitter
        self._splitter_restored = bool(splitter)
        # Restore after the left pane is wrapped in _setup_left_panel, so the
        # saved handle position matches the same splitter children.
        self.ui.actionFitInView.setChecked(settings.value("Window/FitInView", "") == "true")
        # The Analysis dock always starts closed, whatever was saved: its page
        # analysis is expensive, so it only runs once the user opens the dock.
        if settings.value("Window/Log", "") == "true":
            self.actionLog.setChecked(True)

        self.ui.checkTrimUseAllPages.setChecked(settings.value("Trim/UseAllPages", "") == "true")
        self.ui.editPadding.setText(
                settings.value("Trim/Padding", "2"))
        self.ui.editAllowedChanges.setText(
                settings.value("Trim/AllowedChanges", "0"))
        self.ui.editSensitivity.setText(
                settings.value("Trim/Sensitivity", "5"))

        self.ui.checkGhostscript.setChecked(settings.value("PDF/Optimize", "gs") == "gs")
        self.ui.checkHardCrop.setChecked(settings.value("PDF/HardCrop", "") == "true")
        self.ui.checkIncludePagesWithoutSelections.setChecked(
                settings.value("PDF/IncludePagesWithoutSelections", "") == "true")

        self.selAspectRatioTypes.loadTypes(settings)
        self.deviceTypes.loadTypes(settings)

    def writeSettings(self):
        settings = QSettings()
        settings.setValue("Window/Geometry", self.saveGeometry())
        settings.setValue("Window/Splitter", self.ui.splitter.saveState())
        settings.setValue("Window/FitInView", "true" if
                self.ui.actionFitInView.isChecked() else "false")
        settings.setValue("Window/Analysis", "true" if
                self.analysisPanel.isVisible() else "false")
        settings.setValue("Window/Log", "true" if
                self.logPanel.isVisible() else "false")

        settings.setValue("Trim/UseAllPages", "true" if
                self.ui.checkTrimUseAllPages.isChecked() else "false")
        settings.setValue("Trim/Padding",
                self.ui.editPadding.text())
        settings.setValue("Trim/AllowedChanges",
                self.ui.editAllowedChanges.text())
        settings.setValue("Trim/Sensitivity",
                self.ui.editSensitivity.text())
        box = getattr(self, "checkMaintainOrientation", None)
        if box is not None:
            settings.setValue("Trim/MaintainOrientation", "true" if box.isChecked() else "false")

        settings.setValue("PDF/Optimize", "gs" if
                self.ui.checkGhostscript.isChecked() else "no")
        settings.setValue("PDF/HardCrop", "true" if
                self.ui.checkHardCrop.isChecked() else "false")
        settings.setValue("PDF/IncludePagesWithoutSelections", "true" if
                self.ui.checkIncludePagesWithoutSelections.isChecked() else "false")

        self.selAspectRatioTypes.saveTypes(settings)
        self.deviceTypes.saveTypes(settings)

    def makeLogPreferencesDialog(self):
        """Dialog for where the run log goes and when it is deleted."""
        from krop.activitylog import user_log_dir
        settings = QSettings()
        keep = settings.value("Log/Keep", "on-error") or "on-error"
        place = settings.value("Log/Location", "beside") or "beside"
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("Run log"))
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(self.tr("When to keep the log")))
        keep_group = QButtonGroup(dlg)
        keep_buttons = {}
        for key, label in (
                ("on-error", self.tr("Delete when closing or opening a new file, if there were no errors (default)")),
                ("always", self.tr("Always keep")),
                ("off", self.tr("Off (no log)"))):
            button = QRadioButton(label)
            button.setObjectName("logKeep-" + key)
            keep_group.addButton(button)
            layout.addWidget(button)
            keep_buttons[key] = button
        keep_buttons.get(keep, keep_buttons["on-error"]).setChecked(True)
        prompt_raw = settings.value("Log/PromptDelete", False)
        prompt_on = str(prompt_raw).lower() in ("true", "1", "yes")
        prompt_box = QCheckBox(self.tr("Ask before deleting the log"))
        prompt_box.setObjectName("logPromptDelete")
        prompt_box.setChecked(prompt_on)
        layout.addWidget(prompt_box)
        layout.addWidget(QLabel(self.tr("Where to write it")))
        place_group = QButtonGroup(dlg)
        place_buttons = {}
        for key, label in (
                ("beside", self.tr("Beside the PDF")),
                ("central", self.tr("Central folder (%s)") % user_log_dir())):
            button = QRadioButton(label)
            button.setObjectName("logPlace-" + key)
            place_group.addButton(button)
            layout.addWidget(button)
            place_buttons[key] = button
        place_buttons.get(place, place_buttons["beside"]).setChecked(True)
        try:
            ok = QDialogButtonBox.StandardButton.Ok
            cancel = QDialogButtonBox.StandardButton.Cancel
        except AttributeError:
            ok = QDialogButtonBox.Ok
            cancel = QDialogButtonBox.Cancel
        buttons = QDialogButtonBox(ok | cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        dlg._keep_buttons = keep_buttons
        dlg._place_buttons = place_buttons
        dlg._prompt_box = prompt_box
        return dlg

    def applyLogPreferencesDialog(self, dlg):
        keep = "on-error"
        for key, button in dlg._keep_buttons.items():
            if button.isChecked():
                keep = key
        place = "beside"
        for key, button in dlg._place_buttons.items():
            if button.isChecked():
                place = key
        prompt = bool(getattr(dlg, "_prompt_box", None) and dlg._prompt_box.isChecked())
        settings = QSettings()
        settings.setValue("Log/Keep", keep)
        settings.setValue("Log/Location", place)
        settings.setValue("Log/PromptDelete", "true" if prompt else "false")
        settings.sync()
        from krop.activitylog import apply_preferences
        apply_preferences()

    def slotLogPreferences(self):
        dlg = self.makeLogPreferencesDialog()
        runner = getattr(dlg, "exec", None) or getattr(dlg, "exec_")
        if runner():
            self.applyLogPreferencesDialog(dlg)

    def syncVerboseLogAction(self):
        from krop.activitylog import is_verbose
        action = getattr(self, "actionVerboseLog", None)
        if action is None:
            return
        action.blockSignals(True)
        action.setChecked(is_verbose())
        action.blockSignals(False)

    def slotVerboseLog(self, checked):
        from krop.activitylog import set_level
        set_level("verbose" if checked else "info", persist=True)
        self.syncVerboseLogAction()

    def slotAbout(self):
        from krop.version import __version__
        QMessageBox.about(self, self.tr("About kroppy"),
                self.tr("<h3>kroppy %s</h3>"
                    "<p>A tool to crop PDF files.</p>") % __version__)

    def slotChangelog(self):
        from krop.changelog import load_changelog_html
        html, err = load_changelog_html()
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr("kroppy Changelog"))
        dlg.resize(640, 520)
        layout = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        if err:
            view.setPlainText(err)
        else:
            view.setHtml(html)
        layout.addWidget(view)
        try:
            close = QDialogButtonBox.StandardButton.Close
        except AttributeError:
            close = QDialogButtonBox.Close
        buttons = QDialogButtonBox(close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        layout.addWidget(buttons)
        runner = getattr(dlg, "exec", None) or getattr(dlg, "exec_")
        runner()

    def openFile(self, fileName, recoverCrops=None):
        if fileName:
            from krop.activitylog import attach_input, finish_if_different
            finish_if_different(fileName, self)
            fallback = attach_input(fileName)
            if fallback:
                from krop.activitylog import log_where
                if log_where() == "fallback":
                    self.statusBar().showMessage(self.tr(
                        "Could not write a log beside the PDF. Logging to %s") % fallback)
                else:
                    self.statusBar().showMessage(self.tr("Run log: %s") % fallback)
            log("OPEN", fileName)
            self._forget_trim_memory()
            self._has_trimmed = False
            self._update_trim_labels()
            if recoverCrops is None:
                recoverCrops = self.recoverCrops
            recovered = None
            if recoverCrops:
                try:
                    from krop.recovercrop import expandCropped
                    recovered = expandCropped(fileName)
                except Exception as e:
                    sys.stderr.write("kroppy: could not recover crop boxes: %r\n" % e)
            # Analyze the page the viewer shows. After crop recovery that is
            # the full-page copy, not the smaller CropBox of the original file.
            shown = recovered[0] if recovered else fileName
            # A newly loaded file always starts with the Analysis dock closed
            # and no page analysis; only the Analyze all button starts it.
            self.closeAnalysisForNewFile()
            self._analysis_source = shown
            self.viewer.load(shown)
            if not self.viewer.isEmpty():
                # crop from the full-page copy, but name output after the original
                self.fileName = recovered[0] if recovered else fileName
                self.originalFileName = fileName
                outputFileName = "%s-cropped.pdf" % splitext(fileName)[0]
                if recovered:
                    self.applyRecoveredCrops(recovered[1])
                self.slotFitInView(self.ui.actionFitInView.isChecked())
            else:
                self.fileName = ''
                outputFileName = ''
                self.showWarning(self.tr("Something got in our way"),
                        self.tr("The PDF file couldn't be read. "
                            "Please check the file and its permissions."))
            self.setWindowFilePath(fileName if self.fileName else '')
            try:
                from krop.pdfimage import clear_applied_cleanup, clear_file_caches
                clear_applied_cleanup()
                clear_file_caches()
            except Exception:
                pass
            try:
                from krop.textgroups import text_on_file_changed, sync_text_actions
                text_on_file_changed(self)
                sync_text_actions(self)
            except Exception:
                pass
            self.ui.actionKrop.setEnabled(not self.viewer.isEmpty())
            self.ui.actionTrimMarginsAll.setEnabled(not self.viewer.isEmpty())
            self.updateTrimEveryPageAction()
            self.ui.editFile.setText(outputFileName)
            self.updateControls()

    def applyRecoveredCrops(self, crops):
        """Show each page's previous crop as an individual, editable selection."""
        sels = self.selections
        sels.deleteSelections()
        self.ui.radioSelIndividual.setChecked(True)
        sels.selectionMode = ViewerSelections.individual
        viewer = self.viewer
        cur = viewer.currentPageIndex
        irect0, brect0 = QRectF(viewer.irect), QRectF(viewer.brect)
        pad = viewer.irect.left() if viewer.irect.width() > 0 else 5
        # Page sizes come from the page boxes, so no page is rendered here
        # (rendering every page made big files hang on open).
        viewer._suspend_analysis_follow = True
        try:
            for idx, (l, t, r, b) in enumerate(crops):
                w, h = viewer.pageImageSize(idx)
                viewer._currentPageIndex = idx
                viewer.irect = QRectF(pad, pad, w, h)
                s = sels.addSelection()
                s.pageIndex = idx
                s.rect = s.mapRectFromImage(QRectF(l*w, t*h, w*(1-l-r), h*(1-t-b)))
                s.adjustBoundingRect()
        finally:
            viewer._suspend_analysis_follow = False
            viewer.irect, viewer.brect = irect0, brect0
        viewer.currentPageIndex = cur if cur < len(crops) else 0
        sels.updateSelectionVisibility()

    @property
    def recoverCrops(self):
        return QSettings().value("Open/RecoverCrops", "true") != "false"

    def _on_recover_crops_toggled(self, checked):
        QSettings().setValue("Open/RecoverCrops", "true" if checked else "false")

    def _sync_recover_crops_box(self):
        """Keep the Advanced checkbox in line with the saved Open/RecoverCrops setting."""
        box = getattr(self, "checkRecoverCrops", None)
        if box is None:
            return
        want = self.recoverCrops
        if box.isChecked() != want:
            box.blockSignals(True)
            box.setChecked(want)
            box.blockSignals(False)

    def slotOpenFile(self):
        force_qt = self.forceQtFileDialog or qt_file_dialog_requested()
        app = QApplication.instance()
        platform_name = app.platformName() if app is not None else ""
        if use_native_file_dialog(platform_name, sys.platform, force_qt):
            # Native dialogs cannot host the recover-crop-boxes checkbox,
            # so use the last-saved preference (default: on).
            fileName = QFileDialog.getOpenFileName(self,
                    self.tr("Open PDF"), "",
                    self.tr("PDF Files (*.pdf *.PDF);;All Files (*)"))
            if isinstance(fileName, (tuple, list)):
                fileName = fileName[0] if fileName else ""
            if fileName:
                self.openFile(fileName, self.recoverCrops)
            return
        # Qt dialog so we can add the recover-crops checkbox, newest-first
        # sort, and a search box. The native macOS dialog is left alone.
        dlg = QFileDialog(self, self.tr("Open PDF"), "",
                self.tr("PDF Files (*.pdf *.PDF);;All Files (*)"))
        widgets = configure_qt_open_dialog(
            dlg,
            recover_checked=self.recoverCrops,
            recover_text=self.tr(
                "Show existing crop boxes as editable selections (open at full page size)"),
        )
        if not dlg.exec():
            return
        check = widgets["checkbox"]
        QSettings().setValue("Open/RecoverCrops", "true" if check.isChecked() else "false")
        self._sync_recover_crops_box()
        files = dlg.selectedFiles()
        if files:
            self.openFile(files[0], check.isChecked())

    def slotSelectFile(self):
        fileName = QFileDialog.getSaveFileName(self,
                self.tr("Save cropped PDF to ..."), "", self.tr("PDF Files (*.pdf *.PDF)"))
                # None, QFileDialog.DontConfirmOverwrite)
        try:
            self.ui.editFile.setText(fileName)
        except TypeError:
            # new versions of Qt return a tuple (fileName, selectedFilter)
            self.ui.editFile.setText(fileName[0])

    def showWarning(self, title, text):
        # if krop is called with parameter --go, then the main window is never
        # shown; in that case, we output the warning to the shell
        log("WARN", "%s: %s" % (title, text.replace("\n", " | ")))
        if self.isVisible():
            QMessageBox.warning(self, title, text)
        else:
            sys.stderr.write(self.tr('WARNING: ') + title + '\n' + text + '\n')

    def str2pages(self, s):
        pages = []
        intervals = [ [ n.strip() for n in i.split('-') ]
                for i in s.split(',') ]
        for i in intervals:
            a,b = i[0], i[-1]
            if a:
                if a == 'current':
                    a = self.viewer.currentPageIndex + 1
                if b == 'current':
                    b = self.viewer.currentPageIndex + 1
                if not b: b = self.viewer.numPages()
                pages.extend(range(int(a)-1,int(b))) # subtract 1 because pages are counted from 0 internally
        return pages

    def slotKrop(self):
        try:
            from krop import memlog
            memlog.begin("save", "cropping pages")
        except Exception:
            memlog = None
        try:
            return self._slotKropBody()
        finally:
            try:
                if memlog is not None:
                    memlog.end("save")
            except Exception:
                pass

    def _slotKropBody(self):
        # file names
        inputFileName = self.fileName
        outputFileName = self.ui.editFile.text()
        if outputFileName:
            outputFileName = abspath(expanduser(outputFileName))
        log("SAVE", 'output name="%s" path="%s" hard-crop=%s ghostscript=%s' % (
            basename(outputFileName) if outputFileName else "",
            outputFileName or "",
            self.ui.checkHardCrop.isChecked(),
            self.ui.checkGhostscript.isChecked()))

        # which pages
        s = self.ui.editWhichPages.text()
        if not s:
            pages = range(self.viewer.numPages())
        else:
            pages = self.str2pages(s)

        alwaysinclude = self.ui.checkIncludePagesWithoutSelections.isChecked()

        rotation = [0, 270, 90, 180][self.ui.comboRotation.currentIndex()]

        # Done when selecting filename.
        # if exists(outputFileName):
        #     self.showWarning(self.tr("Overwrite File?"),
        #             self.tr("A file named \"...\" already exists. Are you sure you want to overwrite it?"))
        #     return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        progress = self._saveProgress()
        try:
            self._saveStep(progress, self.tr("Cropping pages..."), 2)
            pdf = PdfFile()
            pdf.loadFromFile(inputFileName)
            cropper = PdfCropper()
            cropper.copyDocumentRoot(pdf)
            for nr in pages:
                c = self.viewer.cropValues(nr)
                cropper.addPageCropped(pdf, nr, c, alwaysinclude, rotation)
            if self.ui.checkGhostscript.isChecked():
                import tempfile, os
                with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as fp:
                    cropper.writeToStream(fp.file)
                    # we close the file because it depends on the platform
                    # whether it can be read a second time while still open
                    fp.close()
                    optimizePdfGhostscript(fp.name, outputFileName)
                    os.remove(fp.name)
            else:
                cropper.writeToFile(outputFileName)
            crop_rects = None
            if self.ui.checkHardCrop.isChecked():
                self._saveStep(progress, self.tr("Hard cropping images..."), 8)
                crop_rects = self.hardCropFile(outputFileName)
            self._saveStep(progress, self.tr("Encoding images..."), 15)
            self._applyChosenEncodings(outputFileName, source_pages=list(pages),
                                       progress=self._saveEncodeProgress(progress),
                                       crop_rects=crop_rects)
            self._saveStep(progress, self.tr("Text and colors..."), 95)
            from krop.textgroups import apply_at_save
            apply_at_save(self, outputFileName, source_pages=list(pages))
            self._saveStep(progress, self.tr("Done"), 100)
            from krop.activitylog import note_clean_save
            note_clean_save(outputFileName)
            self._closeSaveProgress(progress)
            QApplication.restoreOverrideCursor()
        except PdfEncryptedError as err:
            self._closeSaveProgress(progress)
            QApplication.restoreOverrideCursor()
            import traceback
            log("ERROR", traceback.format_exc().rstrip())
            self.showWarning(self.tr("PDF is encrypted"),
                    self.tr("This PDF needs to be decrypted before cropping. "
                        "You could try to do that using qpdf:"
                        "\nqpdf --password='hello' --decrypt encrypted.pdf decrypted.pdf"))
        except IOError as err:
            self._closeSaveProgress(progress)
            QApplication.restoreOverrideCursor()
            import traceback
            log("ERROR", traceback.format_exc().rstrip())
            self.showWarning(self.tr("Could not write cropped PDF"),
                    self.tr("An error occured while writing the cropped PDF. "
                        "Please make sure that you have permission to write to "
                        "the selected file."
                        "\n\nThe official error is:\n\n{0}").format(err))
        except Exception as err:
            self._closeSaveProgress(progress)
            QApplication.restoreOverrideCursor()
            import traceback
            log("ERROR", traceback.format_exc().rstrip())
            msg = str(err)
            # PyMuPDF reports a missing output path as FzErrorSystem, not IOError.
            if "cannot open file" in msg.lower() or "permission denied" in msg.lower():
                self.showWarning(self.tr("Could not write cropped PDF"),
                        self.tr("An error occured while writing the cropped PDF. "
                            "Please make sure that you have permission to write to "
                            "the selected file."
                            "\n\nThe official error is:\n\n{0}").format(err))
            else:
                self.showWarning(self.tr("Something got in our way"),
                        self.tr("The following unexpected error has occured:"
                        "\n\n{0}").format(err))
                # Not re-raised: an exception escaping a PyQt slot aborts the app.

    def _saveProgress(self):
        """Modal progress for Save: crop, hard crop, then one step per image encode.

        None when the window is hidden (kroppy --go): pumping events there would
        run the queued close/quit in the middle of the save.
        """
        if not self.isVisible():
            return None
        try:
            dlg = QProgressDialog(self.tr("Saving..."), None, 0, 100, self)
            dlg.setWindowTitle(self.tr("Saving"))
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setMinimumDuration(0)
            dlg.setAutoClose(False)
            dlg.setAutoReset(False)
            dlg.setValue(0)
            dlg.show()
            QApplication.processEvents()
            return dlg
        except Exception as err:
            log("SAVE", "progress dialog unavailable: %r" % err)
            return None

    def _saveStep(self, dlg, label, value):
        if dlg is None:
            return
        try:
            if label:
                dlg.setLabelText(label)
                log("SAVE", "progress %d%% %s" % (int(value), label))
                try:
                    from krop import memlog
                    if memlog.busy():
                        memlog.set_detail(str(label))
                        memlog.log_now("step")
                except Exception:
                    pass
            dlg.setValue(int(value))
            QApplication.processEvents()
        except Exception:
            pass

    def _saveEncodeProgress(self, dlg):
        """Callback for apply_targets_to_file: encodes fill 15-95%, install the rest."""
        def report(label, done, total):
            if dlg is None:
                return
            try:
                frac = (float(done) / float(total)) if total else 1.0
                value = 15 + int(80 * frac)
                if label and label.startswith("Installing"):
                    value = 96
                if label:
                    text = label
                    if label.startswith("Encoded"):
                        text = "%s — %d of %d images done" % (label, int(done), int(total))
                    dlg.setLabelText(text)
                dlg.setValue(min(99, value))
                QApplication.processEvents()
            except Exception:
                pass
        return report

    def _closeSaveProgress(self, dlg):
        if dlg is None:
            return
        try:
            dlg.close()
            dlg.deleteLater()
        except Exception:
            pass

    def _applyChosenEncodings(self, outputFileName, source_pages=None, progress=None, crop_rects=None):
        """After hard crop, encode each image to its Analysis target, then optionally dedup."""
        try:
            from krop.pdfimage import apply_targets_to_file
            dedup = False
            box = getattr(self, "checkDedup", None)
            if box is not None:
                dedup = bool(box.isChecked())
            plan = []
            panel = getattr(self, "analysisPanel", None)
            if panel is not None and hasattr(panel, "save_target_plan"):
                try:
                    plan = panel.save_target_plan() or []
                except Exception as err:
                    log("SAVE", "could not read Analysis targets: %r" % err)
            apply_targets_to_file(
                outputFileName, plan, source_pages=source_pages, dedup=dedup,
                progress=progress, crop_rects=crop_rects)
        except Exception as err:
            import traceback
            log("ERROR", "chosen encodings not applied: %r\n%s" % (
                err, traceback.format_exc().rstrip()))

    def _setup_cleanup_controls(self):
        """Cleanup group on the Advanced tab: despeckle, fill holes, straighten edges."""
        from krop.qt import (
            QCheckBox, QDoubleSpinBox, QFormLayout, QGroupBox,
            QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
            QPushButton, QSizePolicy, QSpinBox, QWidget,
        )
        from krop.cleanup import load_settings, save_settings

        opts = load_settings()
        only_1bit = self.tr(
            "This applies only to 1-bit pages (JBIG2 or CCITT), and only when you "
            "press Clean up this page or Clean up all pages.")
        group = QGroupBox(self.tr("Cleanup"), self.ui.tabAdvanced)
        group.setObjectName("groupCleanup")
        group.setToolTip(self.tr(
            "Clean 1-bit pages: remove stray specks, fill tiny white holes inside "
            "black areas, and straighten jagged edges. Color and gray pages are "
            "left alone. Cleanup runs only when you press Clean up this page or "
            "Clean up all pages — changing a 1-bit target does not run it. "
            "The cleaned preview is kept, and Save writes it. Changing that "
            "image's target drops the cleaned result. Sizes are in pixels at "
            "600 dpi and are scaled to each image. The fill and edge steps "
            "match the pdf-fill-solid command."))
        form = QFormLayout(group)
        try:
            grow = QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        except AttributeError:
            grow = QFormLayout.AllNonFixedFieldsGrow
        form.setFieldGrowthPolicy(grow)

        def _spin(lo, hi, value, suffix, tooltip, is_float=False, decimals=2):
            box = QDoubleSpinBox() if is_float else QSpinBox()
            if is_float:
                box.setDecimals(decimals)
                box.setSingleStep(10 ** (-decimals))
            box.setRange(lo, hi)
            box.setValue(value)
            if suffix:
                box.setSuffix(suffix)
            box.setToolTip(tooltip)
            try:
                hpol, vpol = QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
            except AttributeError:
                hpol, vpol = QSizePolicy.Minimum, QSizePolicy.Fixed
            box.setSizePolicy(hpol, vpol)
            return box

        def _label(name, text, tip):
            lab = QLabel(text)
            lab.setObjectName(name)
            lab.setToolTip(tip)
            return lab

        def _row(label, field):
            form.addRow(label, field)
            self._cleanup_tip_widgets.extend([label, field])

        self._cleanup_tip_widgets = [group]

        despeckle_tip = self.tr(
            "Turn on to remove tiny stray black specks, such as dirt or scanner noise. "
            "Off by default. %1").replace("%1", only_1bit)
        despeckle_size_tip = self.tr(
            "Largest black speck despeckle will remove, in pixels at 600 dpi, "
            "scaled to the image. Raising it removes larger spots; lowering it "
            "leaves more of them. Default is 4 px at 600 dpi. "
            "Used only when Despeckle is on. %1").replace("%1", only_1bit)
        self.checkCleanupDespeckle = QCheckBox(self.tr("Despeckle"), group)
        self.checkCleanupDespeckle.setObjectName("cleanupDespeckle")
        self.checkCleanupDespeckle.setToolTip(despeckle_tip)
        self.checkCleanupDespeckle.setChecked(opts.despeckle)
        self.spinCleanupDespeckle = _spin(
            1, 200, opts.despeckle_size, " px", despeckle_size_tip)
        self.spinCleanupDespeckle.setObjectName("cleanupDespeckleSize")
        form.addRow(self.checkCleanupDespeckle)
        self._cleanup_tip_widgets.append(self.checkCleanupDespeckle)
        _row(_label("cleanupLabelDespeckleSize", self.tr("Speck size"), despeckle_size_tip),
             self.spinCleanupDespeckle)

        fill_tip = self.tr(
            "Turn on to fill tiny white holes that sit inside a solid black area, "
            "such as dither speckles. Real gaps and counters are left alone. "
            "On by default. %1").replace("%1", only_1bit)
        self.checkCleanupFill = QCheckBox(self.tr("Fill solid holes"), group)
        self.checkCleanupFill.setObjectName("cleanupFill")
        self.checkCleanupFill.setToolTip(fill_tip)
        self.checkCleanupFill.setChecked(opts.fill)
        form.addRow(self.checkCleanupFill)
        self._cleanup_tip_widgets.append(self.checkCleanupFill)

        max_hole_tip = self.tr(
            "Largest white hole that may be filled, in pixels at 600 dpi, "
            "scaled by the square of the image dpi. Raising it fills bigger holes; "
            "lowering it keeps more of them open. Default is 16 px at 600 dpi. "
            "Used only when Fill solid holes is on. %1").replace("%1", only_1bit)
        surround_tip = self.tr(
            "How completely a hole must be enclosed by black (0 to 1) before it is filled. "
            "Raising it is stricter and fills fewer holes; lowering it fills more, "
            "including some that touch white space. Default is 0.85. "
            "Used only when Fill solid holes is on. %1").replace("%1", only_1bit)
        density_tip = self.tr(
            "How black the neighborhood around a hole must be (0 to 1) before it is filled. "
            "Raising it is stricter; lowering it fills holes in lighter areas. "
            "Default is 0.6. Used only when Fill solid holes is on. %1").replace("%1", only_1bit)
        window_tip = self.tr(
            "Size of the neighborhood used for the density check, in pixels at 600 dpi, "
            "scaled to the image. Raising it looks at a wider area; lowering it looks nearby. "
            "Default is 15 px at 600 dpi. Used only when Fill solid holes is on. %1").replace("%1", only_1bit)
        self.spinCleanupMaxHole = _spin(1, 10000, opts.max_hole, " px", max_hole_tip)
        self.spinCleanupMaxHole.setObjectName("cleanupMaxHole")
        self.spinCleanupSurround = _spin(0, 1, opts.surround, "", surround_tip,
            is_float=True, decimals=2)
        self.spinCleanupSurround.setObjectName("cleanupSurround")
        self.spinCleanupDensity = _spin(0, 1, opts.density, "", density_tip,
            is_float=True, decimals=2)
        self.spinCleanupDensity.setObjectName("cleanupDensity")
        self.spinCleanupWindow = _spin(3, 99, opts.window, " px", window_tip)
        self.spinCleanupWindow.setObjectName("cleanupWindow")
        _row(_label("cleanupLabelMaxHole", self.tr("Max hole"), max_hole_tip), self.spinCleanupMaxHole)
        _row(_label("cleanupLabelSurround", self.tr("Surround"), surround_tip), self.spinCleanupSurround)
        _row(_label("cleanupLabelDensity", self.tr("Density"), density_tip), self.spinCleanupDensity)
        _row(_label("cleanupLabelWindow", self.tr("Window"), window_tip), self.spinCleanupWindow)

        edges_tip = self.tr(
            "Turn on to straighten jagged horizontal and vertical edges: fill small "
            "white notches and optionally remove 1-pixel black bumps. "
            "Curves and corners are left alone. On by default. %1").replace("%1", only_1bit)
        self.checkCleanupEdges = QCheckBox(self.tr("Straighten edges"), group)
        self.checkCleanupEdges.setObjectName("cleanupEdges")
        self.checkCleanupEdges.setToolTip(edges_tip)
        self.checkCleanupEdges.setChecked(opts.edges)
        form.addRow(self.checkCleanupEdges)
        self._cleanup_tip_widgets.append(self.checkCleanupEdges)

        min_run_tip = self.tr(
            "Shortest stretch of a straight edge that will be cleaned, in pixels at 600 dpi, "
            "scaled to the image. Raising it only touches longer edges; lowering it "
            "also touches shorter ones. Default is 12 px at 600 dpi. "
            "Used only when Straighten edges is on. %1").replace("%1", only_1bit)
        max_notch_tip = self.tr(
            "Widest white notch on a straight edge that will be filled, in pixels. "
            "Raising it fills deeper nicks; lowering it leaves more of them. "
            "Default is 1 px. Used only when Straighten edges is on. %1").replace("%1", only_1bit)
        passes_tip = self.tr(
            "How many times to repeat edge straightening. Raising it can catch leftovers "
            "after the first pass; lowering it does less work. Default is 2. "
            "Used only when Straighten edges is on. %1").replace("%1", only_1bit)
        bumps_tip = self.tr(
            "Turn on to also remove isolated 1-pixel black bumps on straight edges. "
            "On by default. Used only when Straighten edges is on. %1").replace("%1", only_1bit)
        self.spinCleanupEdgeMinRun = _spin(2, 200, opts.edge_min_run, " px", min_run_tip)
        self.spinCleanupEdgeMinRun.setObjectName("cleanupEdgeMinRun")
        self.spinCleanupEdgeMaxNotch = _spin(1, 20, opts.edge_max_notch, " px", max_notch_tip)
        self.spinCleanupEdgeMaxNotch.setObjectName("cleanupEdgeMaxNotch")
        self.spinCleanupEdgePasses = _spin(1, 8, opts.edge_passes, "", passes_tip)
        self.spinCleanupEdgePasses.setObjectName("cleanupEdgePasses")
        self.checkCleanupBumps = QCheckBox(self.tr("Remove 1-px bumps"), group)
        self.checkCleanupBumps.setObjectName("cleanupBumps")
        self.checkCleanupBumps.setChecked(opts.edge_bumps)
        self.checkCleanupBumps.setToolTip(bumps_tip)
        _row(_label("cleanupLabelMinRun", self.tr("Min run"), min_run_tip), self.spinCleanupEdgeMinRun)
        _row(_label("cleanupLabelMaxNotch", self.tr("Max notch"), max_notch_tip), self.spinCleanupEdgeMaxNotch)
        _row(_label("cleanupLabelPasses", self.tr("Passes"), passes_tip), self.spinCleanupEdgePasses)
        form.addRow(self.checkCleanupBumps)
        self._cleanup_tip_widgets.append(self.checkCleanupBumps)

        this_tip = self.tr(
            "Run the checked cleanup steps on this page's 1-bit images "
            "(JBIG2 or CCITT) now, in order: despeckle, fill solid holes, "
            "then straighten edges. The cleaned preview is drawn on the page "
            "and kept so Save can reuse it. Changing a target only converts "
            "the image; it does not run cleanup. Pages that are not 1-bit "
            "are skipped. Changing this image's target later drops the cleaned result.")
        all_tip = self.tr(
            "Run the checked cleanup steps on every 1-bit image in the document "
            "(JBIG2 or CCITT) now, in order: despeckle, fill solid holes, "
            "then straighten edges. The cleaned preview is drawn on the page "
            "you are viewing and kept so Save can reuse it. Changing a target "
            "only converts the image; it does not run cleanup. Images that are "
            "not 1-bit are skipped. Changing an image's target later drops its cleaned result.")
        self.btnCleanupPage = QPushButton(self.tr("Clean up this page"), group)
        self.btnCleanupPage.setObjectName("cleanupThisPage")
        self.btnCleanupPage.setToolTip(this_tip)
        self.btnCleanupAll = QPushButton(self.tr("Clean up all pages"), group)
        self.btnCleanupAll.setObjectName("cleanupAllPages")
        self.btnCleanupAll.setToolTip(all_tip)
        self._cleanup_this_tip = this_tip
        self._cleanup_all_tip = all_tip
        buttons = QWidget(group)
        buttons.setObjectName("cleanupActionButtons")
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.btnCleanupPage)
        row.addWidget(self.btnCleanupAll)
        form.addRow(buttons)
        self._cleanup_tip_widgets.extend(
            [self.btnCleanupPage, self.btnCleanupAll])

        self.labelCleanupHint = QLabel(group)
        self.labelCleanupHint.setObjectName("cleanupHint")
        self.labelCleanupHint.setWordWrap(True)
        self.labelCleanupHint.setToolTip(self.tr(
            "Shown when a cleanup button cannot run: either no cleanup step "
            "is turned on, or there is no 1-bit (JBIG2/CCITT) image for it "
            "to work on. Set a 1-bit target first, for example with "
            "Target for all images = 1bpp."))
        form.addRow(self.labelCleanupHint)
        self._cleanup_tip_widgets.append(self.labelCleanupHint)

        self.barCleanupProgress = QProgressBar(group)
        self.barCleanupProgress.setObjectName("cleanupProgress")
        self.barCleanupProgress.setVisible(False)
        self.barCleanupProgress.setTextVisible(True)
        self.barCleanupProgress.setToolTip(self.tr(
            "Progress of the cleanup run that is in progress."))
        form.addRow(self.barCleanupProgress)

        self.textCleanupResults = QPlainTextEdit(group)
        self.textCleanupResults.setObjectName("cleanupResults")
        self.textCleanupResults.setReadOnly(True)
        self.textCleanupResults.setUndoRedoEnabled(False)
        self.textCleanupResults.setToolTip(self.tr(
            "Results of the last cleanup run: for each page and image, how "
            "many pixels were despeckled, filled, and straightened, and how "
            "long that image took, plus a total and any pages skipped because "
            "they were not 1-bit."))
        try:
            wrap = self.textCleanupResults.LineWrapMode.WidgetWidth
        except AttributeError:
            wrap = self.textCleanupResults.WidgetWidth
        self.textCleanupResults.setLineWrapMode(wrap)
        try:
            expanding = QSizePolicy.Policy.Expanding
        except AttributeError:
            expanding = QSizePolicy.Expanding
        self.textCleanupResults.setSizePolicy(expanding, expanding)
        metrics = self.textCleanupResults.fontMetrics()
        self.textCleanupResults.setMinimumHeight(int(metrics.lineSpacing()) * 5 + 8)
        self.textCleanupResults.setPlaceholderText(self.tr(
            "Results of the last cleanup run appear here."))
        form.addRow(self.textCleanupResults)
        self._cleanup_tip_widgets.append(self.textCleanupResults)

        self.btnCleanupPage.clicked.connect(
            lambda *_a: self._run_cleanup_action("page"))
        self.btnCleanupAll.clicked.connect(
            lambda *_a: self._run_cleanup_action("all"))
        self._cleanup_running = False
        self._cleanup_job = None
        panel = getattr(self, "analysisPanel", None)
        if panel is not None and hasattr(panel, "cleanup_job_finished"):
            panel.cleanup_job_finished.connect(self._on_cleanup_job_finished)
        if panel is not None and hasattr(panel, "cleanup_invalidated"):
            panel.cleanup_invalidated.connect(self._on_cleanup_invalidated)
        self._sync_cleanup_actions()

        self._cleanup_widgets = {
            "fill": [self.spinCleanupMaxHole, self.spinCleanupSurround,
                     self.spinCleanupDensity, self.spinCleanupWindow],
            "edges": [self.spinCleanupEdgeMinRun, self.spinCleanupEdgeMaxNotch,
                      self.spinCleanupEdgePasses, self.checkCleanupBumps],
            "despeckle": [self.spinCleanupDespeckle],
        }
        self.checkCleanupDespeckle.toggled.connect(self._on_cleanup_setting_changed)
        self.checkCleanupFill.toggled.connect(self._on_cleanup_setting_changed)
        self.checkCleanupEdges.toggled.connect(self._on_cleanup_setting_changed)
        self.checkCleanupBumps.toggled.connect(self._on_cleanup_setting_changed)
        for box in (self.spinCleanupDespeckle, self.spinCleanupMaxHole, self.spinCleanupSurround,
                    self.spinCleanupDensity, self.spinCleanupWindow, self.spinCleanupEdgeMinRun,
                    self.spinCleanupEdgeMaxNotch, self.spinCleanupEdgePasses):
            box.valueChanged.connect(self._on_cleanup_setting_changed)
        self._sync_cleanup_enabled()

        advanced = getattr(self.ui, "verticalLayout_5", None)
        if advanced is not None:
            # Above the recover-crops checkbox, itself above the expanding spacer.
            rec = getattr(self, "checkRecoverCrops", None)
            index = advanced.indexOf(rec) if rec is not None else -1
            if index >= 0:
                advanced.insertWidget(index, group)
            else:
                advanced.insertWidget(max(0, advanced.count() - 1), group)
        else:
            self.ui.tabAdvanced.layout().addWidget(group)
        self.cleanupGroup = group

    def _cleanup_settings_from_ui(self):

        from krop.cleanup import CleanupSettings
        return CleanupSettings(
            despeckle=self.checkCleanupDespeckle.isChecked(),
            despeckle_size=int(self.spinCleanupDespeckle.value()),
            fill=self.checkCleanupFill.isChecked(),
            max_hole=int(self.spinCleanupMaxHole.value()),
            surround=float(self.spinCleanupSurround.value()),
            density=float(self.spinCleanupDensity.value()),
            window=int(self.spinCleanupWindow.value()),
            edges=self.checkCleanupEdges.isChecked(),
            edge_min_run=int(self.spinCleanupEdgeMinRun.value()),
            edge_max_notch=int(self.spinCleanupEdgeMaxNotch.value()),
            edge_bumps=self.checkCleanupBumps.isChecked(),
            edge_passes=int(self.spinCleanupEdgePasses.value()),
        )

    def _sync_cleanup_enabled(self):
        widgets = getattr(self, "_cleanup_widgets", None) or {}
        for box in widgets.get("despeckle") or []:
            box.setEnabled(self.checkCleanupDespeckle.isChecked())
        for box in widgets.get("fill") or []:
            box.setEnabled(self.checkCleanupFill.isChecked())
        for box in widgets.get("edges") or []:
            box.setEnabled(self.checkCleanupEdges.isChecked())
        self._sync_cleanup_actions()

    def _on_cleanup_setting_changed(self, *_args):
        from krop.cleanup import save_settings
        self._sync_cleanup_enabled()
        try:
            save_settings(self._cleanup_settings_from_ui())
        except Exception:
            return
        # Settings are used the next time a Clean up button is pressed.
        # They do not re-encode or re-run cleanup on their own.

    def _invalidate_cleanup_previews(self):
        """Drop on-screen previews so a settings change is encoded and drawn again."""
        viewer = getattr(self, "viewer", None)
        if viewer is not None:
            try:
                viewer._ready_streams = {}
                viewer._preview_cache = {}
                viewer._preview_shown_logged = set()
                viewer.clearPreviews()
            except Exception:
                pass
        try:
            self._updatePreview()
        except Exception:
            pass

    def _cleanup_steps_on(self):
        for box in (getattr(self, "checkCleanupDespeckle", None),
                    getattr(self, "checkCleanupFill", None),
                    getattr(self, "checkCleanupEdges", None)):
            if box is not None and box.isChecked():
                return True
        return False

    def _cleanup_collect_images(self, scope):
        """Return (eligible, skipped) for a cleanup action. Never changes targets."""
        from krop.cleanup import bilevel_work_target, image_target, is_bilevel_target
        panel = getattr(self, "analysisPanel", None)
        viewer = getattr(self, "viewer", None)
        page_no = 1
        if viewer is not None:
            try:
                page_no = int(viewer.currentPageIndex) + 1
            except Exception:
                page_no = 1
        eligible = []
        skipped = []
        if panel is None or not hasattr(panel, "_iter_images"):
            return eligible, skipped
        choices = getattr(panel, "_choices", None) or {}
        seen = set()
        for im in panel._iter_images():
            xref = im.get("xref")
            if xref is None or xref in seen:
                continue
            seen.add(xref)
            try:
                im_page = int(im.get("page") or 0)
            except (TypeError, ValueError):
                im_page = 0
            if scope == "page" and im_page != page_no:
                continue
            tid = image_target(im, choices)
            if is_bilevel_target(tid, im):
                eligible.append((im, bilevel_work_target(im, tid), tid))
            else:
                skipped.append((im, tid))
        return eligible, skipped

    def _sync_cleanup_actions(self):
        """Enable or disable the cleanup buttons from current targets and steps."""
        page_btn = getattr(self, "btnCleanupPage", None)
        all_btn = getattr(self, "btnCleanupAll", None)
        hint = getattr(self, "labelCleanupHint", None)
        if page_btn is None or all_btn is None:
            return
        from krop.cleanup import HINT_NEED_ONEBIT, HINT_NEED_STEPS
        running = bool(getattr(self, "_cleanup_running", False))
        steps = self._cleanup_steps_on()
        page_ok, _page_skip = self._cleanup_collect_images("page")
        all_ok, _all_skip = self._cleanup_collect_images("all")
        can_page = (not running) and steps and bool(page_ok)
        can_all = (not running) and steps and bool(all_ok)
        page_btn.setEnabled(can_page)
        all_btn.setEnabled(can_all)
        this_tip = getattr(self, "_cleanup_this_tip", "") or page_btn.toolTip()
        all_tip = getattr(self, "_cleanup_all_tip", "") or all_btn.toolTip()
        if running:
            why = self.tr("Cleanup is running.")
            page_btn.setToolTip(why)
            all_btn.setToolTip(why)
        else:
            if not steps:
                page_why = self.tr(
                    "Nothing to do: turn on Despeckle, Fill solid holes, or Straighten edges.")
                all_why = page_why
            else:
                page_why = self.tr(
                    "Nothing to do on this page: set its images to a 1-bit target "
                    "(JBIG2/CCITT) first, e.g. Target for all images = 1bpp.")
                all_why = self.tr(
                    "Nothing to do: set images to a 1-bit target (JBIG2/CCITT) first, "
                    "e.g. Target for all images = 1bpp.")
            page_btn.setToolTip(this_tip if can_page else page_why)
            all_btn.setToolTip(all_tip if can_all else all_why)
        if hint is not None:
            if running:
                hint.setVisible(False)
            elif not steps:
                hint.setText(HINT_NEED_STEPS)
                hint.setVisible(True)
            elif not can_all:
                hint.setText(HINT_NEED_ONEBIT)
                hint.setVisible(True)
            elif not can_page:
                hint.setText(HINT_NEED_ONEBIT)
                hint.setVisible(True)
            else:
                hint.clear()
                hint.setVisible(False)

    def _run_cleanup_action(self, scope):
        """Run the checked cleanup steps on 1-bit images for this page or all pages."""
        import time
        from krop.cleanup import log_cleanup, save_settings, set_active
        from krop.activitylog import log
        if getattr(self, "_cleanup_running", False):
            return
        try:
            opts = self._cleanup_settings_from_ui()
            save_settings(opts)
            set_active(opts)
        except Exception:
            opts = None
        if not self._cleanup_steps_on():
            self._sync_cleanup_actions()
            return
        eligible, skipped = self._cleanup_collect_images(scope)
        if not eligible:
            self._sync_cleanup_actions()
            return
        self._cleanup_running = True
        self._cleanup_job = {
            "scope": "page" if scope == "page" else "all",
            "pending": set(),
            "rows": [],
            "skipped": skipped,
            "t0": time.perf_counter(),
        }
        bar = getattr(self, "barCleanupProgress", None)
        if bar is not None:
            bar.setVisible(True)
            bar.setMaximum(max(1, len(eligible)))
            bar.setValue(0)
        self._sync_cleanup_actions()

        runner = getattr(self, "_cleanup_action_runner", None)
        if runner is not None:
            for im, work_tid, _orig in eligible:
                stats = runner(im, work_tid) or {}
                self._cleanup_record(im, work_tid, stats, None)
            self._finish_cleanup_action()
            return

        panel = getattr(self, "analysisPanel", None)
        path = getattr(self, "fileName", None) or getattr(panel, "_path", None)
        if panel is None or not path:
            self._cleanup_running = False
            self._cleanup_job = None
            if bar is not None:
                bar.setVisible(False)
            self._sync_cleanup_actions()
            return
        jobs = []
        for im, work_tid, orig in eligible:
            try:
                page_index = int(im.get("page") or 1) - 1
            except (TypeError, ValueError):
                page_index = 0
            xref = int(im.get("xref"))
            # keep of an already-1-bit image is encoded as jbig2/1bpp so Save
            # can reuse the cleaned stream, without changing color/gray pages.
            if orig == "keep" and work_tid != "keep":
                try:
                    panel._choose(xref, im.get("share_key") or "", work_tid,
                                  source="cleanup", emit=False)
                    log("CLEANUP", "using %s for keep page=%s xref=%s" % (
                        work_tid, im.get("page"), xref))
                except Exception:
                    pass
            self._cleanup_job["pending"].add(xref)
            jobs.append({
                "kind": "cleanup",
                "path": path,
                "xref": xref,
                "target": work_tid,
                "page": page_index,
                "stored": int(im.get("bytes") or 0),
                "filt": im.get("filter_name") or "",
                "share": im.get("share_key") or "",
                "opts": opts,
            })
        panel.queue_cleanup_jobs(jobs)

    def _cleanup_record(self, im, work_tid, stats, error):
        job = getattr(self, "_cleanup_job", None)
        if job is None:
            return
        from krop.cleanup import log_cleanup
        page = im.get("page") if isinstance(im, dict) else None
        xref = im.get("xref") if isinstance(im, dict) else im
        row = {
            "page": page, "xref": xref, "target": work_tid,
            "despeckled": 0, "filled": 0, "straightened": 0, "ms": 0,
        }
        if error is not None:
            row["error"] = str(error)
        if stats:
            row["despeckled"] = int(stats.get("despeckled") or 0)
            row["filled"] = int(stats.get("filled") or 0)
            row["straightened"] = int(stats.get("straightened") or 0)
            row["ms"] = float(stats.get("ms") or 0)
            try:
                log_cleanup(page, xref, stats)
            except Exception:
                pass
        job["rows"].append(row)

    def _on_cleanup_job_finished(self, payload, result, error):
        job = getattr(self, "_cleanup_job", None)
        if job is None or not getattr(self, "_cleanup_running", False):
            return
        payload = payload or {}
        xref = payload.get("xref")
        pending = job.get("pending") or set()
        if xref in pending:
            pending.discard(xref)
        from krop.pdfimage import cached_encoded
        stats = None
        if error is None:
            try:
                encoded = cached_encoded(
                    payload.get("path"), xref, payload.get("target"))
                if encoded:
                    stats = encoded.get("cleanup") or {}
            except Exception:
                stats = None
            if not stats and isinstance(result, dict):
                stats = result.get("cleanup") or {}
        im = {"page": int(payload.get("page") or 0) + 1, "xref": xref}
        panel = getattr(self, "analysisPanel", None)
        if panel is not None and hasattr(panel, "_find_image"):
            found = panel._find_image(xref)
            if found:
                im = found
        self._cleanup_record(im, payload.get("target"), stats, error)
        bar = getattr(self, "barCleanupProgress", None)
        if bar is not None:
            done = bar.maximum() - len(pending)
            bar.setValue(max(0, done))
        if not pending:
            self._finish_cleanup_action()

    def _finish_cleanup_action(self):
        import time
        from krop.cleanup import format_action_results
        from krop.activitylog import log
        job = getattr(self, "_cleanup_job", None) or {}
        wall = (time.perf_counter() - float(job.get("t0") or time.perf_counter())) * 1000.0
        text = format_action_results(
            job.get("scope") or "page", job.get("rows") or [],
            job.get("skipped") or [], wall)
        results = getattr(self, "textCleanupResults", None)
        if results is not None:
            results.setPlainText(text)
        try:
            log("CLEANUP", "action scope=%s pages=%s cleaned=%s skipped=%s wall=%.0fms" % (
                job.get("scope") or "page",
                len(job.get("rows") or []) + len(job.get("skipped") or []),
                len(job.get("rows") or []),
                len(job.get("skipped") or []),
                wall,
            ))
        except Exception:
            pass
        self._cleanup_running = False
        self._cleanup_job = None
        bar = getattr(self, "barCleanupProgress", None)
        if bar is not None:
            bar.setVisible(False)
        self._sync_cleanup_actions()
        try:
            self._updatePreview()
        except Exception:
            pass

    def _on_cleanup_invalidated(self, info):
        """A cleaned result was dropped because the image's target changed."""
        info = info or {}
        page = info.get("page")
        xref = info.get("xref")
        new_target = info.get("new_target") or "another target"
        line = "Cleanup result for page %s xref %s was cleared because the target changed to %s." % (
            page if page is not None else "?", xref if xref is not None else "?", new_target)
        results = getattr(self, "textCleanupResults", None)
        if results is not None:
            results.appendPlainText(line)
        hint = getattr(self, "labelCleanupHint", None)
        if hint is not None:
            hint.setText(line)
            hint.setVisible(True)
        try:
            from krop.activitylog import log
            log("CLEANUP", "invalidated page=%s xref=%s target=%s" % (page, xref, new_target))
        except Exception:
            pass
        try:
            self._updatePreview()
        except Exception:
            pass

    def hardCropFile(self, outputFileName):

        """Physically crop embedded images to the visible box. Never fails the save."""
        try:
            from krop.hardcrop import hardcrop_file
            stats = hardcrop_file(outputFileName)
            return (stats or {}).get("image_crops") or []
        except Exception as err:
            log("HARD", "hard crop failed: %r" % err)
            sys.stderr.write("kroppy: hard crop failed (%s); output left as cropped by kroppy\n" % err)
            return []

    def slotZoomIn(self):
        self.ui.actionFitInView.setChecked(False)
        self.ui.documentView.scale(1.2, 1.2)

    def slotZoomOut(self):
        self.ui.actionFitInView.setChecked(False)
        self.ui.documentView.scale(1/1.2, 1/1.2)

    def slotFitInView(self, checked):
        if checked:
            self.ui.documentView.fitInView(self.pdfScene.sceneRect(),
                    Qt.AspectRatioMode.KeepAspectRatio)

    def _setup_left_panel(self):
        """Default the left settings tabs to their text plus a small margin, and allow shrinking."""
        from krop.wrapctrl import (
            LeftPane, enable_group_shrink, enable_wrapping,
            preferred_left_panel_width, protect_wheel_widgets,
            wrap_tab_pages_for_scroll,
        )
        tab = self.ui.tabWidget
        try:
            Preferred = QSizePolicy.Policy.Preferred
            Expanding = QSizePolicy.Policy.Expanding
            Ignored = QSizePolicy.Policy.Ignored
        except AttributeError:
            Preferred = QSizePolicy.Preferred
            Expanding = QSizePolicy.Expanding
            Ignored = QSizePolicy.Ignored
        try:
            adjust = QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        except AttributeError:
            adjust = QComboBox.AdjustToMinimumContentsLengthWithIcon
        for box in tab.findChildren(QCheckBox) + tab.findChildren(QRadioButton):
            enable_wrapping(box)
        for edit in tab.findChildren(QLineEdit):
            edit.setMinimumWidth(40)
            edit.setSizePolicy(Preferred, edit.sizePolicy().verticalPolicy())
        for combo in tab.findChildren(QComboBox):
            combo.setMinimumWidth(60)
            combo.setSizeAdjustPolicy(adjust)
            combo.setMinimumContentsLength(8)
        for label in tab.findChildren(QLabel):
            if label.wordWrap():
                label.setMinimumWidth(0)
                label.setSizePolicy(Ignored, Preferred)
        for group in tab.findChildren(QGroupBox):
            enable_group_shrink(group)
        for i in range(tab.count()):
            page = tab.widget(i)
            page.setMinimumWidth(0)
            page.setSizePolicy(Preferred, Expanding)
        tab.setMinimumWidth(0)
        tab.setSizePolicy(Ignored, Expanding)
        wrap_tab_pages_for_scroll(tab)
        tab.updateGeometry()
        # Content pages scroll; do not let their size hint block a short screen.
        self.setMinimumSize(400, 300)
        splitter = self.ui.splitter
        if splitter.widget(0) is tab:
            tab.setParent(None)
            pane = LeftPane(tab, parent=splitter)
            splitter.insertWidget(0, pane)
        else:
            pane = splitter.widget(0)
        pane.setSizePolicy(Preferred, Expanding)
        # Spins and combos on Basic/Advanced ignore the wheel until clicked,
        # so scrolling the tab does not bump values such as Cleanup Passes.
        protect_wheel_widgets(pane)
        # A first-pass width until showEvent, when saved state can be applied
        # on a realized window size.
        pref = preferred_left_panel_width(tab)
        self._left_panel_startup_width = pref
        total = sum(splitter.sizes()) or max(self.width(), 900)
        splitter.setSizes([pref, max(200, total - pref)])
        QTimer.singleShot(0, self._apply_left_panel_startup_width)

    def _apply_left_panel_startup_width(self):
        """Apply the content floor, and any wider saved width, after show."""
        if getattr(self, "_left_panel_applied", False):
            return
        from krop.wrapctrl import preferred_left_panel_width
        splitter = self.ui.splitter
        tab = self.ui.tabWidget
        pref = preferred_left_panel_width(tab)
        saved = getattr(self, "_splitter_state", None)
        if saved:
            splitter.restoreState(saved)
        sizes = list(splitter.sizes())
        total = sum(sizes) or max(self.width(), 900)
        left = pref
        # Ignore a saved width that is still unset or would wrap the labels.
        if saved and sizes and int(sizes[0]) >= pref:
            left = int(sizes[0])
        self._left_panel_startup_width = left
        splitter.setSizes([left, max(200, total - left)])
        self._left_panel_applied = True

    def showEvent(self, event):
        QMainWindow.showEvent(self, event)
        from krop.wrapctrl import fit_window_to_screen
        fit_window_to_screen(self)
        self._apply_left_panel_startup_width()
        # restoreGeometry can be applied by Qt after this handler on macOS,
        # so clamp again once the window is realized and the frame exists.
        if not getattr(self, "_screen_fit_queued", False):
            self._screen_fit_queued = True
            QTimer.singleShot(0, self._apply_startup_screen_fit)

    def _apply_startup_screen_fit(self):
        from krop.wrapctrl import fit_window_to_screen
        fit_window_to_screen(self)
        if not getattr(self, "_screen_fit_retry", False):
            self._screen_fit_retry = True
            QTimer.singleShot(0, self._apply_startup_screen_fit)

    def slotSplitterMoved(self, pos, idx):
        self.slotFitInView(self.ui.actionFitInView.isChecked())

    def slotPreviousPage(self):
        self.viewer.previousPage()
        self.updateControls()

    def slotNextPage(self):
        self.viewer.nextPage()
        self.updateControls()

    def slotFirstPage(self):
        self.viewer.firstPage()
        self.updateControls()

    def slotLastPage(self):
        self.viewer.lastPage()
        self.updateControls()

    def slotCurrentPageEdited(self, text):
        try:
            n = int(text)
            self.viewer.currentPageIndex = n-1
            self.updateControls()
        except ValueError:
            pass

    def updateControls(self):
        cur = ''
        num = ''
        if not self.viewer.isEmpty():
            cur = str(self.viewer.currentPageIndex+1)
            num = str(self.viewer.numPages())
        self.ui.editCurrentPage.setText(cur)
        self.ui.editMaxPage.setText(num)

    def _on_viewer_page_changed(self):
        try:
            from krop.textgroups import sync_toblack_actions, schedule_shown_page_check
            sync_toblack_actions(self)
            # Any tab: check the shown page's colors soon, in the background.
            schedule_shown_page_check(self)
        except Exception:
            pass

    def slotSelectionMode(self, checked):
        if checked:
            enableExceptions = True
            if self.ui.radioSelAll.isChecked():
                self.selections.selectionMode = ViewerSelections.all
            elif self.ui.radioSelEvenOdd.isChecked():
                self.selections.selectionMode = ViewerSelections.evenodd
            elif self.ui.radioSelIndividual.isChecked():
                enableExceptions = False
                self.selections.selectionMode = ViewerSelections.individual
            self.ui.editSelExceptions.setEnabled(enableExceptions)
            self.updateTrimEveryPageAction()

    def slotSelExceptionsChanged(self):
        s = self.ui.editSelExceptions.text()
        pages = self.str2pages(s)
        self.selections.selectionExceptions = pages

    def slotSelExceptionsEdited(self, text):
        try:
            pages = self.str2pages(text)
            self.selections.selectionExceptions = pages
        except ValueError:
            pass


    def slotSelAspectRatioChanged(self):
        sel = self.selections.currentSelection
        if sel:
            index = self.ui.comboSelAspectRatioType.currentIndex()
            # index=0: flexible
            # index=last: custom
            s = self.ui.editSelAspectRatio.text()
            sel.aspectRatioData = [index, s]

    def slotSelAspectRatioTypeChanged(self, index):
        sel = self.selections.currentSelection
        t = self.selAspectRatioTypes.getType(index)
        # index=0: flexible
        # t=None: custom
        ar = ""
        if index == 0 or t is None:
            if sel:
                r = sel.boundingRect()
                w, h = int(r.width()), int(r.height())
                ar = "{} : {}".format(w, h)
        elif t is not None:
            ar = "{} : {}".format(t.width, t.height)
        self.ui.editSelAspectRatio.setEnabled(t is None)
        self.ui.editSelAspectRatio.setText(ar)
        if sel:
            s = self.ui.editSelAspectRatio.text()
            sel.aspectRatioData = [index, s]


    def distributeAspectRatioChanged(self, aspectRatio):
        self.selections.distributeAspectRatio = aspectRatio

    def slotDistributeAspectRatioChanged(self):
        self.selections.distributeAspectRatio = aspectRatioFromStr(self.ui.editDistributeAspectRatio.text())

    def slotDeviceTypeChanged(self, index):
        t = self.deviceTypes.getType(index)
        ar = t and "%s : %s" % (t.width, t.height) or "w : h"
        self.ui.editDistributeAspectRatio.setEnabled(t is None)
        self.ui.editDistributeAspectRatio.setText(ar)
        self.slotDistributeAspectRatioChanged()

    def slotContextMenu(self, pos):
        if self.viewer.isEmpty():
            return

        item = self.ui.documentView.itemAt(pos)
        menuForSelection= False
        try:
            self.selections.currentSelection = item.selection
            menuForSelection= True
        except AttributeError:
            pass
        popMenu = QMenu()
        popMenu.addAction(self.ui.actionNewSelection)
        popMenu.addAction(self.ui.actionNewSelectionGrid)
        if menuForSelection:
            popMenu.addAction(self.ui.actionDeleteSelection)
            popMenu.addAction(self.ui.actionTrimMargins)
            self.addSkipRegionMenu(popMenu, item, pos)
        else:
            popMenu.addAction(self.ui.actionTrimMarginsAll)
            popMenu.addAction(self.actionTrimMarginsEveryPage)
        if getattr(self, '_skipUndo', None):
            popMenu.addAction(self.tr("Undo last skip region"), self.slotUndoSkipRegion)
        popMenu.exec(self.ui.documentView.mapToGlobal(pos))

    def slotDeleteSelection(self):
        if self.selections.currentSelection is not None:
            self.selections.deleteSelection(self.selections.currentSelection)

    def slotNewSelection(self):
        self.createSelectionGrid("1")

    def slotNewSelectionGrid(self):
        if not self.viewer.isEmpty():
            default = "2x1"
            if self.viewer.isPortrait():
                default = "1x2"
            grid, ok = QInputDialog.getText(self, self.tr('New Selection Grid...'),
                    self.tr('Enter the dimensions of the grid:'), text=default)
            if ok:
                self.createSelectionGrid(grid)

    def createSelectionGrid(self, grid):
        if self.viewer.isEmpty():
            return

        try:
            colsrows = [int(x) for x in grid.split('x')]
            cols = colsrows[0]
            # if only one value is specified, we determine the number of
            # columns/rows according to whether the page is landscape or
            # portrait
            if len(colsrows) == 1:
                if self.viewer.isPortrait():
                    cols, rows = 1, cols
                else:
                    rows = 1
            else:
                rows = colsrows[1]
        except:
            self.showWarning(self.tr("Bad value for grid parameter"), self.tr("For creating a grid "
                "of selections, you need to specify the dimensions of the grid in the form '2x3'. "
                "You can also enter a single number, in which case the number of columns/rows is "
                "determined according to whether the page is landscape or portrait."))
            return

        for j in range(rows):
            for i in range(cols):
                sel = self.selections.addSelection()
                r = sel.boundingRect()
                w = r.width()/cols
                h = r.height()/rows
                p0 = QPointF(r.left()+i*w, r.top()+j*h)
                sel.setBoundingRect(p0, p0 + QPointF(w, h))
        self.pdfScene.update()

    def getPadding(self):
        """[top, right, bottom, left] from the Padding field as it is now.

        Called at the moment a trim runs. Do not store the result on the
        window or on an action.
        """
        from krop.padding import padding_from_window
        try:
            return padding_from_window(self)
        except ValueError:
            self.showWarning(self.tr("Bad value for padding"), self.tr("The value of padding "
                "(under settings for trimming margins) must be a list of one to four floats, "
                "separated by a comma."
                "\n\nAs in CSS, options are: "
                "\n(four values) top, right, bottom, left"
                "\n(three values) top, right+left, bottom"
                "\n(two values) top+bottom, right+left"))
            return [0, 0, 0, 0]

    def slotTrimMarginsAll(self):
        # trim margins of all selections on the current page
        from krop.textgroups import trim_colors_begin, trim_colors_end
        trim_colors_begin(self)
        try:
            noSelections = True
            for sel in self.selections.items:
                if sel.isVisible():
                    noSelections = False
                    self.trimMarginsSelection(sel)
            # if there is no selections, then create one
            if noSelections and not self.viewer.isEmpty():
                sel = self.selections.addSelection()
                self.trimMarginsSelection(sel)
        finally:
            self._finish_trim_request()
            trim_colors_end(self)
        self.pdfScene.update()

    def updateTrimEveryPageAction(self):
        # [trim-all-pages patch]
        act = getattr(self, 'actionTrimMarginsEveryPage', None)
        if act is None:
            return
        individual = self.ui.radioSelIndividual.isChecked()
        act.setEnabled(individual and not self.viewer.isEmpty())
        if individual:
            act.setToolTip(self.tr("Trim margins on every page, giving each page its own crop box"))
        else:
            act.setToolTip(self.tr("Only available when selections apply to individual pages "
                "(Basic tab: 'Individual pages')"))

    def slotTrimMarginsEveryPage(self):
        try:
            from krop import memlog
            memlog.begin("trim-all", "trim margins on all pages")
        except Exception:
            memlog = None
        try:
            return self._slotTrimMarginsEveryPageBody()
        finally:
            try:
                if memlog is not None:
                    memlog.end("trim-all")
            except Exception:
                pass

    def _slotTrimMarginsEveryPageBody(self):
        # [trim-all-pages patch] for every page, trim its own selections (or
        # create one) using only that page's image
        if self.viewer.isEmpty() or not self.ui.radioSelIndividual.isChecked():
            return
        n = self.viewer.numPages()
        orig = self.viewer.currentPageIndex
        useAll = self.ui.checkTrimUseAllPages.isChecked()
        self.ui.checkTrimUseAllPages.setChecked(False)
        progress = QProgressDialog(self.tr("Trimming margins..."), self.tr("Cancel"), 0, n, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(500)
        self.viewer._suspend_analysis_follow = True
        from krop.textgroups import trim_colors_begin, trim_colors_end, trim_colors_note
        trim_colors_begin(self)
        try:
            for idx in range(n):
                progress.setValue(idx)
                QApplication.processEvents()
                if progress.wasCanceled():
                    break
                self.viewer.currentPageIndex = idx
                trim_colors_note(self, [idx])
                sels = [s for s in self.selections.items if s.selectionVisibleOnPage(idx)]
                if not sels:
                    sels = [self.selections.addSelection()]
                for sel in sels:
                    self.trimMarginsSelection(sel)
            progress.setValue(n)
        finally:
            self.viewer._suspend_analysis_follow = False
            trim_colors_end(self)
            self._finish_trim_request()
            self.ui.checkTrimUseAllPages.setChecked(useAll)
            self.viewer.currentPageIndex = orig
            self.pdfScene.update()
            self.updateControls()

    # [skip-region patch] right-click > "Skip next region inward"
    SKIP_SCOPES = ("page", "toend", "all")

    def nearestEdge(self, item, pos):
        from krop.viewerselections import SelectionHandleItem
        roles = {SelectionHandleItem.TopHandle: "top", SelectionHandleItem.BottomHandle: "bottom",
                 SelectionHandleItem.LeftHandle: "left", SelectionHandleItem.RightHandle: "right"}
        if isinstance(item, SelectionHandleItem):
            return roles[item.role]
        sel = item.selection
        pt = sel.mapFromScene(self.ui.documentView.mapToScene(pos))
        r = sel.rect
        d = {"top": abs(pt.y()-r.top()), "bottom": abs(pt.y()-r.bottom()),
             "left": abs(pt.x()-r.left()), "right": abs(pt.x()-r.right())}
        return min(d, key=d.get)

    def addSkipRegionMenu(self, popMenu, item, pos):
        sel = item.selection
        near = self.nearestEdge(item, pos)
        m = popMenu.addMenu(self.tr("Skip next region inward"))
        names = {"top": self.tr("Top edge"), "bottom": self.tr("Bottom edge"),
                 "left": self.tr("Left edge"), "right": self.tr("Right edge")}
        order = [near] + [e for e in EDGES if e != near]
        for e in order:
            label = names[e] + (self.tr(" (nearest)") if e == near else "")
            a = m.addAction(label, lambda e=e: self.skipRegion(sel, [e]))
            if e == near:
                nearAct = a
        # highlight the nearest edge when the submenu opens, so Enter picks it
        m.aboutToShow.connect(lambda: QTimer.singleShot(0, lambda: m.setActiveAction(nearAct)))
        m.addAction(self.tr("All four edges"), lambda: self.skipRegion(sel, list(EDGES)))
        m.addSeparator()
        grp = QActionGroup(m)
        cur = self.skipScope
        for key, label in zip(self.SKIP_SCOPES, (self.tr("This page only"),
                self.tr("This page to end"), self.tr("All pages"))):
            a = m.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == cur)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key: setattr(self, 'skipScope', k))
        if getattr(self, '_skipUndo', None):
            m.addSeparator()
            m.addAction(self.tr("Undo last skip region"), self.slotUndoSkipRegion)
        return m

    def getSkipScope(self):
        v = QSettings().value("Skip/Scope", "page")
        return v if v in self.SKIP_SCOPES else "page"

    def setSkipScope(self, v):
        QSettings().setValue("Skip/Scope", v)

    skipScope = property(getSkipScope, setSkipScope)

    def _selFrac(self, sel):
        r, p = sel.mapRectToParent(sel.rect), self.viewer.irect
        return ((r.left()-p.left())/p.width(), (r.top()-p.top())/p.height(),
                r.width()/p.width(), r.height()/p.height())

    def _setSelFrac(self, sel, f):
        p = self.viewer.irect
        r = QRectF(p.left()+f[0]*p.width(), p.top()+f[1]*p.height(), f[2]*p.width(), f[3]*p.height())
        r = sel.mapRectFromParent(r)
        sel.setBoundingRect(r.topLeft(), r.bottomRight())

    def _splitToIndividual(self, undo):
        """Give every page its own copy of each shared selection."""
        sels = self.selections
        n = self.viewer.numPages()
        orig = self.viewer.currentPageIndex
        undo["mode"] = (sels.selectionMode, sels.selectionExceptions)
        shared = [(s, [i for i in range(n) if s.selectionVisibleOnPage(i)]) for s in sels.items]
        _susp = getattr(self.viewer, "_suspend_analysis_follow", False)
        self.viewer._suspend_analysis_follow = True
        sels.selectionExceptions = []
        self.ui.radioSelIndividual.setChecked(True)
        sels.selectionMode = ViewerSelections.individual
        for s, pages in shared:
            self.viewer.currentPageIndex = s.pageIndex
            f = self._selFrac(s)
            for i in pages:
                if i == s.pageIndex:
                    continue
                self.viewer.currentPageIndex = i
                c = sels.addSelection()
                c.pageIndex = i
                c.aspectRatioData = list(s.aspectRatioData)
                self._setSelFrac(c, f)
                c._trim_memory = self._copy_trim_memory(s._trim_memory, page=i)
                undo["created"].append(c)
        self.viewer._suspend_analysis_follow = _susp
        self.viewer.currentPageIndex = orig
        sels.updateSelectionVisibility()
        log("SKIP", "split shared selections into individual per-page selections (%d created)" % len(undo["created"]))

    def _matchSel(self, f, idx):
        """Selection on page idx that best overlaps fraction-rect f."""
        best, bo = None, -1.0
        for s in self.selections.items:
            if not s.selectionVisibleOnPage(idx):
                continue
            g = self._selFrac(s)
            ow = min(f[0]+f[2], g[0]+g[2]) - max(f[0], g[0])
            oh = min(f[1]+f[3], g[1]+g[3]) - max(f[1], g[1])
            o = max(0, ow) * max(0, oh)
            if o > bo:
                best, bo = s, o
        return best

    def skipRegion(self, sel, edges, scope=None, n=1):
        if self.viewer.isEmpty() or sel is None:
            return
        scope = scope or self.skipScope
        npages = self.viewer.numPages()
        cur = self.viewer.currentPageIndex
        pages = {"page": [cur], "toend": list(range(cur, npages)), "all": list(range(npages))}[scope]
        undo = {"rects": [], "created": [], "mode": None, "page": cur}
        log("SKIP", "edges=%s scope=%s pages=%d-%d" % (",".join(edges), scope, pages[0]+1, pages[-1]+1))
        if npages > 1 and self.selections.selectionMode != ViewerSelections.individual:
            self._splitToIndividual(undo)
            if not sel.selectionVisibleOnPage(cur):
                # the shared selection now belongs to its own page; use this page's copy
                sel = self._matchSel(self._selFrac(sel), cur) or sel
        f0 = self._selFrac(sel)
        multi = len(pages) > 1
        progress = None
        if multi:
            progress = QProgressDialog(self.tr("Skipping regions..."), self.tr("Cancel"), 0, len(pages), self)
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(500)
        dust = self.spinDust.value() if getattr(self, 'spinDust', None) is not None else 4
        moved = 0
        mingap = self.spinMinGap.value() if getattr(self, 'spinMinGap', None) is not None else 1
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        _susp = getattr(self.viewer, "_suspend_analysis_follow", False) if multi else None
        if multi:
            self.viewer._suspend_analysis_follow = True
        try:
            for k, idx in enumerate(pages):
                if progress is not None:
                    progress.setValue(k)
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        log("SKIP", "canceled at page %d" % (idx+1))
                        break
                self.viewer.currentPageIndex = idx
                s = sel if idx == cur else self._matchSel(f0, idx)
                if s is None:
                    s = self.selections.addSelection()
                    s.pageIndex = idx
                    self._setSelFrac(s, f0)
                    undo["created"].append(s)
                else:
                    undo["rects"].append((s, idx, self._selFrac(s), self._copy_trim_memory(s._trim_memory)))
                img = self.viewer.getImage(idx)
                # Read again for this page. A padding change before the next
                # page, or before the next skip, has to be the one that is used.
                pad = self.getPadding() or [0, 0, 0, 0]
                log("SKIP", "page %d padding t,r,b,l = %s, min gap %d px, dust %d" % (
                    idx + 1, pad, mingap, dust))
                for e in edges:
                    orect = s.mapRectToImage(s.rect).toRect()
                    nrect, d = skip_rect(img, orect, e, n, dust, mingap)
                    if nrect is None:
                        log("SKIP", "page %d %s: no further ink, unchanged" % (idx+1, e))
                        continue
                    o = {"top": orect.top(), "left": orect.left(),
                         "bottom": orect.top()+orect.height(), "right": orect.left()+orect.width()}[e]
                    nv = {"top": nrect.top(), "left": nrect.left(),
                          "bottom": nrect.top()+nrect.height(), "right": nrect.left()+nrect.width()}[e]
                    # back off by the app's Padding field (same units as Trim), never past the old edge
                    nf = QRectF(nrect)
                    if e == "top":
                        nf.setTop(max(orect.top(), nf.top() - pad[0]))
                    elif e == "right":
                        nf.setRight(min(orect.left() + orect.width(), nf.right() + pad[1]))
                    elif e == "bottom":
                        nf.setBottom(min(orect.top() + orect.height(), nf.bottom() + pad[2]))
                    else:
                        nf.setLeft(max(orect.left(), nf.left() - pad[3]))
                    r = s.mapRectFromImage(nf)
                    s.setBoundingRect(r.topLeft(), r.bottomRight())
                    moved += 1
                    log("SKIP", "page %d %s: %d -> %d (%d px)" % (idx+1, e, o, nv, d))
                # setBoundingRect cleared the remembered box. Store the
                # skipped result so a later trim with Re-detect off only
                # reapplies padding instead of searching the full page again.
                self._remember_skipped_content(s, idx, pad)
                self.pdfScene.update()
                if multi:
                    QApplication.processEvents()
            if progress is not None:
                progress.setValue(len(pages))
        finally:
            QApplication.restoreOverrideCursor()
            if multi:
                self.viewer._suspend_analysis_follow = _susp
            self.viewer.currentPageIndex = cur
            self.selections.updateSelectionVisibility()
            if sel.scene() is not None:
                self.selections.currentSelection = sel
            self.pdfScene.update()
            self.updateControls()
        self._skipUndo = undo
        return moved

    def slotUndoSkipRegion(self):
        undo = getattr(self, '_skipUndo', None)
        if not undo:
            return
        self._skipUndo = None
        orig = self.viewer.currentPageIndex
        for item in undo["rects"]:
            s, idx, f = item[0], item[1], item[2]
            self.viewer.currentPageIndex = idx
            self._setSelFrac(s, f)
            s._trim_memory = item[3] if len(item) > 3 else None
        for s in undo["created"]:
            if s in self.selections.items:
                self.selections.deleteSelection(s)
        if undo["mode"] is not None:
            mode, exc = undo["mode"]
            {ViewerSelections.all: self.ui.radioSelAll, ViewerSelections.evenodd: self.ui.radioSelEvenOdd,
             ViewerSelections.individual: self.ui.radioSelIndividual}[mode].setChecked(True)
            self.selections.selectionMode = mode
            self.selections.selectionExceptions = exc
        self.viewer.currentPageIndex = orig
        self.selections.updateSelectionVisibility()
        self.pdfScene.update()
        log("SKIP", "undo: restored %d selection(s), removed %d" % (len(undo["rects"]), len(undo["created"])))

    def _copy_trim_memory(self, memory, page=None):
        """A snapshot of one selection's remembered content box."""
        if not memory:
            return None
        out = dict(memory)
        content = out.get("content")
        if content is not None:
            out["content"] = QRectF(content)
        if page is not None:
            out["pages"] = (int(page),)
            out["rotation"] = (self._page_rotation(page),)
        return out

    def _remember_skipped_content(self, sel, idx, pad):
        """Keep the skipped box as the content a later trim can reuse."""
        if sel is None:
            return
        dtop, dright, dbottom, dleft = pad or [0, 0, 0, 0]
        box = QRectF(sel.mapRectToImage(sel.rect))
        content = QRectF(box)
        content.adjust(dleft, dtop, -dright, -dbottom)
        if content.width() < 1 or content.height() < 1:
            content = QRectF(box)
        copier = bool(getattr(self, "checkCopierTrim", None) and self.checkCopierTrim.isChecked())
        dust = self.spinDust.value() if getattr(self, "spinDust", None) is not None else 0
        sel._trim_memory = {
            "content": content,
            "pad": (dtop, dright, dbottom, dleft),
            "copier": copier,
            "dust": dust,
            "pages": (int(idx),),
            "rotation": (self._page_rotation(idx),),
        }

    def _forget_trim_memory(self, *args):
        """Drop remembered content boxes. The next trim searches the full page."""
        sels = getattr(getattr(self, "viewer", None), "selections", None)
        if sels is None:
            return
        for sel in list(getattr(sels, "items", []) or []):
            sel._trim_memory = None

    def _page_rotation(self, idx):
        try:
            return int(self.viewer.pageGetRotation(idx) or 0)
        except Exception:
            return 0

    def _trim_is_fresh(self):
        box = getattr(self, "checkRecrop", None)
        if box is not None and box.isChecked():
            return True
        return bool(getattr(self, "_trim_force_fresh", False))

    def _finish_trim_request(self):
        """The re-detect checkbox turns off after the trim that honored it."""
        box = getattr(self, "checkRecrop", None)
        if box is not None and box.isChecked():
            box.setChecked(False)
        self._trim_force_fresh = False
        self._update_trim_labels()

    def _update_trim_labels(self):
        """After the first trim, the buttons say ReTrim unless Re-detect is on."""
        recrop = getattr(self, "checkRecrop", None)
        retrim = bool(getattr(self, "_has_trimmed", False)) and not (
            recrop is not None and recrop.isChecked())
        one = self.tr("ReTrim Margins") if retrim else self.tr("Trim Margins")
        all_pages = (self.tr("ReTrim Margins on all pages") if retrim
                     else self.tr("Trim Margins on all pages"))
        if getattr(self, "ui", None) is not None:
            self.ui.actionTrimMargins.setText(one)
            self.ui.actionTrimMarginsAll.setText(one)
            self.ui.actionTrimMarginsAll.setToolTip(one)
        act = getattr(self, "actionTrimMarginsEveryPage", None)
        if act is not None:
            act.setText(all_pages)

    def slotTrimMargins(self):
        if self.viewer.isEmpty():
            return
        # The toolbar trim works with no box yet: make a full-page selection.
        if self.selections.currentSelection is None:
            self.selections.addSelection()
        if self.selections.currentSelection is not None:
            from krop.textgroups import trim_colors_begin, trim_colors_end
            trim_colors_begin(self)
            try:
                self.trimMarginsSelection(self.selections.currentSelection)
            finally:
                self._finish_trim_request()
                trim_colors_end(self)
            self.pdfScene.update()

    def _trim_search_area(self, sel, full):
        """The rect to search when Re-detect is off: the current selection.

        A full-page box is left unchanged so the first trim still sees the
        whole page. A tighter box (after a trim or a skip) is searched as
        it is; padding is applied after the ink is found, so a padding
        change still works and ink outside the box cannot hold an edge out.
        """
        box = QRectF(sel.mapRectToImage(sel.rect)).intersected(QRectF(full))
        if box.width() < 1 or box.height() < 1:
            return full
        slop = 1.5
        if (box.left() <= full.left() + slop and box.top() <= full.top() + slop
                and box.right() >= full.right() - slop
                and box.bottom() >= full.bottom() - slop):
            return full
        area = box.toRect()
        if area.width() < 1 or area.height() < 1:
            return full
        return area

    def trimMarginsSelection(self, sel):
        sensitivity = float(self.ui.editSensitivity.text())
        allowedchanges = float(self.ui.editAllowedChanges.text())

        # if requested, use all pages for trimming; otherwise, just the current page
        pages = [self.viewer.currentPageIndex]
        if self.ui.checkTrimUseAllPages.isChecked():
            pages = [i for i in range(self.viewer.numPages()) if sel.selectionVisibleOnPage(i)]
        try:
            from krop.textgroups import trim_colors_note
            trim_colors_note(self, pages)
        except Exception:
            pass

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # Search the full page (MediaBox / KropFullBox as shown), unless this
            # selection already has a content box and only Padding changed.
            copier = bool(getattr(self, "checkCopierTrim", None) and self.checkCopierTrim.isChecked())
            dust = self.spinDust.value() if getattr(self, "spinDust", None) is not None else 0
            rots = tuple(self._page_rotation(idx) for idx in pages)
            orect = QRectF(self.viewer.getImage(self.viewer.currentPageIndex).rect())
            fresh = self._trim_is_fresh()
            nrect = None
            mode = "fresh"
            for idx in pages:
                img = self.viewer.getImage(idx)
                full = img.rect()
                area = full
                if not fresh:
                    # Re-detect off: find ink only inside the current
                    # selection (minus padding). Skipped ink outside
                    # the box must not hold the other edges out.
                    area = self._trim_search_area(sel, full)
                    if area != full:
                        mode = "selection"
                    else:
                        area = full
                        mode = "fresh"
                self._trim_detection_count = getattr(self, "_trim_detection_count", 0) + 1
                if copier:
                    nrect = copierTrimMargins(img, area, nrect, dust=dust)
                else:
                    nrect = autoTrimMargins(img, area, nrect, sensitivity, allowedchanges)
            if nrect is None:
                return
            content = QRectF(nrect)

            # Live Padding field, read here and not earlier in the run.
            dtop, dright, dbottom, dleft = self.getPadding()
            nrect = QRectF(content)
            nrect.adjust(-dleft, -dtop, dright, dbottom)
            nrect = nrect.intersected(orect)

            # take fixed aspect ratio into account
            if sel.aspectRatio:
                r, w, h = sel.aspectRatio, nrect.width(), nrect.height()
                nw, nh = max(w, h*r), max(h, w/r)
                if nw > w:
                    d1 = (nw - w) / 2
                    if nrect.left() - orect.left() < d1:
                        d1 = nrect.left() - orect.left()
                    elif orect.right() - nrect.right() < d1:
                        d1 = nw - w - orect.right() + nrect.right()
                    d2 = nw - w - d1
                    nrect.adjust(-d1, 0, d2, 0)
                elif nh > h:
                    d1 = (nh - h) / 2
                    if nrect.top() - orect.top() < d1:
                        d1 = nrect.top() - orect.top()
                    elif orect.bottom() - nrect.bottom() < d1:
                        d1 = nh - h - orect.bottom() + nrect.bottom()
                    d2 = nh - h - d1
                    nrect.adjust(0, -d1, 0, d2)

            orient_box = getattr(self, "checkMaintainOrientation", None)
            oriented = False
            if orient_box is not None and orient_box.isChecked():
                from krop.orienttrim import keep_page_orientation
                kept, oriented = keep_page_orientation(
                    (nrect.left(), nrect.top(), nrect.right(), nrect.bottom()),
                    (content.left(), content.top(), content.right(), content.bottom()),
                    (orect.left(), orect.top(), orect.right(), orect.bottom()))
                nrect = QRectF(kept[0], kept[1], kept[2] - kept[0], kept[3] - kept[1])
                nrect = nrect.intersected(orect)

            # set selection to new values. Moving the box clears any old memory.
            nrect = sel.mapRectFromImage(nrect)
            sel.setBoundingRect(nrect.topLeft(), nrect.bottomRight())
            self._has_trimmed = True
            self._update_trim_labels()
            sel._trim_memory = {
                "content": QRectF(content),
                "pad": (dtop, dright, dbottom, dleft),
                "copier": copier,
                "dust": dust,
                "pages": tuple(pages),
                "rotation": rots,
            }
            log = getattr(self, "_trim_log", None)
            if isinstance(log, list):
                log.append({
                    "page": int(self.viewer.currentPageIndex) + 1,
                    "detection": mode,
                    "orientation": "adjusted" if oriented else "unchanged",
                })
        finally:
            QApplication.restoreOverrideCursor()

    def resizeEvent(self, event):
        self.slotFitInView(self.ui.actionFitInView.isChecked())

    def closeAnalysisForNewFile(self):
        """Close the Analysis dock and drop any analysis of the previous file."""
        self.cancelAnalysis()
        self._analysis_source = None
        self._analysis_started_for = None
        self.analysisPanel.reset_manual()
        if self.analysisPanel.isVisible():
            self.analysisPanel.hide()

    def startAnalysis(self, path):
        """Start (or resume) analysis of path. Only explicit actions call this."""
        self.cancelAnalysis()
        if not path or not getattr(self, "analyzeOnOpen", True):
            return
        self._analysis_started_for = path
        from krop.analyzepanel import AnalyzeJob
        start = 0 if self.viewer.isEmpty() else self.viewer.currentPageIndex
        job = AnalyzeJob(path, start, self.analysisPanel.error_threshold())
        job.counted.connect(self.analysisPanel.begin)
        job.page_ready.connect(self.analysisPanel.add_page)
        job.image_ready.connect(self.analysisPanel.show_shared_image)
        job.done.connect(self._onAnalysis)
        job.yield_to = self.analysisPanel.yield_to_urgent
        self._analysis_job = job
        self._analysis_jobs.append(job)
        self.analysisPanel.set_running(path)
        job.start()

    def cancelAnalysis(self, wait=False):
        job = self._analysis_job
        if job is None:
            return
        self._analysis_job = None
        try:
            self.analysisPanel.cancel_pending()
        except Exception:
            pass
        try:
            job.cancel.set()
            for sig, slot in ((job.done, self._onAnalysis),
                              (job.page_ready, self.analysisPanel.add_page),
                              (job.image_ready, self.analysisPanel.show_shared_image),
                              (job.counted, self.analysisPanel.begin)):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
            if wait and job.isRunning():
                job.wait(60000)
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        # Hold Alt to compare the original pixels with the target preview.
        try:
            press = QEvent.Type.KeyPress
            release = QEvent.Type.KeyRelease
            alt = Qt.Key.Key_Alt
        except AttributeError:
            press = QEvent.KeyPress
            release = QEvent.KeyRelease
            alt = Qt.Key_Alt
        etype = event.type()
        if etype in (press, release) and event.key() == alt and not event.isAutoRepeat():
            hold = etype == press
            if hold != self._preview_hold:
                self._preview_hold = hold
                self._updatePreview()
        return False

    def _showImageHighlight(self, xref):
        if not xref or not self.analysisPanel.isVisible():
            self.viewer.clearImageHighlight()
            return
        self.viewer.showImageHighlight(int(xref))

    def _updatePreview(self, *_args):
        viewer = getattr(self, "viewer", None)
        panel = getattr(self, "analysisPanel", None)
        self._sync_cleanup_actions()
        if viewer is None or panel is None:
            return
        page = int(getattr(viewer, "currentPageIndex", 0) or 0) + 1
        if self._preview_hold or not panel.isVisible() or not panel.preview_enabled():
            viewer.clearPreviews()
            try:
                from krop.activitylog import log_preview
                if self._preview_hold:
                    reason = "preview hold"
                elif not panel.isVisible():
                    reason = "dock hidden"
                else:
                    reason = "preview disabled"
                log_preview("skip", page=page, reason=reason)
            except Exception:
                pass
            return
        path = getattr(self, "fileName", None)
        if not path or viewer.isEmpty():
            viewer.clearPreviews()
            try:
                from krop.activitylog import log_preview
                log_preview("skip", page=page, reason="no file" if not path else "empty viewer")
            except Exception:
                pass
            return
        try:
            rotation = viewer.pageGetRotation(viewer.currentPageIndex)
        except Exception:
            rotation = 0
        rotation = int(rotation or 0)
        plan = panel.preview_plan(viewer.currentPageIndex + 1)
        viewer.setPreviewPlan(path, plan, rotation)
        urgent = panel.urgent()
        if urgent and urgent[1] != "keep":
            if viewer.hasPreview(urgent[0], urgent[1], rotation):
                viewer.clearBusy()
            else:
                viewer.showBusy(urgent[0], urgent[2])
        else:
            viewer.clearBusy()
        for xref, target, rot in viewer.missingPreviews():
            token = urgent[2] if urgent and urgent[0] == xref and urgent[1] == target else None
            priority = 0 if token is not None else 10
            panel.enqueue_preview(path, xref, target, rot, token, priority)

    def _analysisDockVisibility(self, visible):
        if not visible:
            self.viewer.clearImageHighlight()
            self.viewer.clearPreviews()
        else:
            # Opening the dock never starts analysis; it shows what is there.
            try:
                self.analysisPanel.show_manual_state()
            except Exception:
                pass
            self._updatePreview()
            self.analysisPanel._widen_dock_to_columns()

    def widen_analysis_dock(self, needed):
        """Grow the Analysis dock to needed width, taking from the view or the window.

        The window is never moved or sized past the available screen. The left
        settings panel keeps its derived width, and the page view keeps its
        minimum size hint.
        """
        dock = getattr(self, "analysisPanel", None)
        if dock is None or not dock.isVisible() or not self.isVisible():
            return
        if getattr(self, "_widening_analysis", False):
            return
        needed = int(needed or 0)
        current = int(dock.width() or 0)
        if current >= needed:
            return
        self._widening_analysis = True
        try:
            self._widen_analysis_dock_body(dock, needed, current)
        except Exception:
            return
        finally:
            self._widening_analysis = False

    def _widen_analysis_dock_body(self, dock, needed, current):
        delta = needed - current
        from krop.wrapctrl import (
            available_screen_geometry, fit_window_to_screen, preferred_left_panel_width,
        )
        splitter = getattr(self.ui, "splitter", None)
        left_floor = 0
        tab = getattr(self.ui, "tabWidget", None)
        if tab is not None:
            left_floor = int(preferred_left_panel_width(tab) or 0)
        view_floor = 0
        viewer = getattr(self, "viewer", None)
        if viewer is not None:
            view_floor = max(int(viewer.minimumSizeHint().width() or 0),
                             int(viewer.minimumWidth() or 0))
        handle = 0
        if splitter is not None:
            try:
                handle = int(splitter.handleWidth() or 0) * max(0, splitter.count() - 1)
            except Exception:
                handle = 0
        central = self.centralWidget()
        central_min = left_floor + view_floor + handle
        if central is not None:
            central_min = max(central_min,
                              int(central.minimumSizeHint().width() or 0),
                              int(central.minimumWidth() or 0))
        can_take = 0
        if central is not None:
            can_take = max(0, int(central.width() or 0) - central_min)
        take = min(delta, can_take)
        grow = delta - take
        avail = available_screen_geometry(self)
        if grow > 0 and avail is not None and avail.isValid():
            frame = self.frameGeometry()
            geo = self.geometry()
            frame_extra = max(0, int(frame.width()) - int(self.width()))
            max_client = max(0, int(avail.width()) - frame_extra)
            grow = min(grow, max(0, max_client - int(self.width())))
            if grow > 0:
                new_w = int(self.width()) + grow
                dx = int(geo.x()) - int(frame.x())
                frame_w = new_w + frame_extra
                x = int(geo.x())
                if int(frame.x()) + frame_w > avail.x() + avail.width():
                    x = avail.x() + avail.width() - frame_w + dx
                if x - dx < avail.x():
                    x = avail.x() + dx
                self.setGeometry(x, int(geo.y()), new_w, int(self.height()))
                fit_window_to_screen(self)
        target = min(needed, int(dock.width() or 0) + take + grow)
        if target > int(dock.width() or 0):
            try:
                orientation = Qt.Orientation.Horizontal
            except AttributeError:
                orientation = Qt.Horizontal
            self.resizeDocks([dock], [int(target)], orientation)

    def _refocusAnalysis(self, page):
        job = self._analysis_job
        if job is not None:
            try:
                job.set_focus(int(page) - 1)
            except RuntimeError:
                pass

    def _reanalyze(self, _value):
        # A threshold change does not start or restart analysis by itself.
        return

    def _onAnalysis(self, data):
        self.analysisPanel.set_result(data)
        if not data or data.get("error"):
            if not data:
                log("ANALYZE", "failed")
                return
            msg = data.get("message") or data["error"].strip().splitlines()[-1]
            log("ANALYZE", "failed: %s" % msg)
            for line in data["error"].splitlines():
                log("ANALYZE", line)
            return
        from krop.analyze import analyze_lines
        for line in analyze_lines(data):
            log("ANALYZE", line)

    def slotShowAnalysisPage(self, page):
        if self.viewer.isEmpty():
            return
        self.viewer.currentPageIndex = max(0, int(page) - 1)
        self.updateControls()
        self.slotFitInView(self.ui.actionFitInView.isChecked())

    def closeEvent(self, event):
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        viewer = getattr(self, "viewer", None)
        if viewer is not None:
            viewer._preview_gen = getattr(viewer, "_preview_gen", 0) + 1
            for job in list(getattr(viewer, "_preview_jobs", []) or []):
                try:
                    job.wait(2000)
                except Exception:
                    pass
        panel = getattr(self, "analysisPanel", None)
        if panel is not None:
            panel._ladder_gen = getattr(panel, "_ladder_gen", 0) + 1
            if hasattr(panel, "stop_workers"):
                try:
                    panel.stop_workers(3000)
                except Exception:
                    pass
            else:
                stop = getattr(panel, "_work_stop", None)
                wake = getattr(panel, "_wake", None)
                if stop is not None:
                    stop.set()
                if wake is not None:
                    wake.set()
                worker = getattr(panel, "_worker", None)
                if worker is not None:
                    try:
                        worker.wait(3000)
                    except Exception:
                        pass
        if viewer is not None:
            spinner = getattr(viewer, "_spinner", None)
            if spinner is not None:
                spinner.stop()
        self.cancelAnalysis(wait=True)
        try:
            from krop.textgroups import cancel_toblack_scan, _cancel_shown_timer
            cancel_toblack_scan(self, reason="window closed")
            _cancel_shown_timer(self)
            self._color_shown_token = getattr(self, "_color_shown_token", 0) + 1
        except Exception:
            pass
        self.writeSettings()
        try:
            from krop.activitylog import finish_document_log
            finish_document_log(self, reason="document closed")
        except Exception:
            pass
