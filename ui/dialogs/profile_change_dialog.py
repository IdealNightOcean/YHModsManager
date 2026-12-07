from collections import Counter
from dataclasses import dataclass
from itertools import batched
from pathlib import Path

from PyQt6.QtCore import QAbstractListModel, QAbstractTableModel, QModelIndex, QPointF, QRect, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QStyledItemDelegate, QTableView, QVBoxLayout,
)

from core.dependency_conflicts import ConflictPairs
from core.profile_history import ProfileChange, compare_profiles
from ui.dialogs.background_task_dialog import run_background_task
from ui.i18n import tr
from ui.theme_manager import get_color
from utils.file_utils import FileUtils


_DIFF_MARKERS = {
    "added": ("+", "success"),
    "removed": ("−", "error"),
    "moved": ("↔", "accent"),
    "updated": ("◆", "warning"),
}
_ENTRY_ROLE = Qt.ItemDataRole.UserRole
_LEFT, _LINK, _RIGHT = range(3)
_CONFLICT_PAGE_SIZE = 250_000


def _change_kind(change: ProfileChange) -> str:
    if change.previous_position is None:
        return "added"
    if change.next_position is None:
        return "removed"
    return "moved" if change.order_changed else "updated"


def _stamp_color(kind: str) -> QColor:
    return QColor(get_color(_DIFF_MARKERS[kind][1]))


@dataclass(frozen=True)
class _Entry:
    mod_id: str
    name: str
    position: int
    kind: str
    version: str | None


class _EntryDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        entry = index.data(_ENTRY_ROLE)
        if entry is None:
            return
        focused = entry.mod_id == self.parent().selected_mod_id
        color = _stamp_color(entry.kind) if entry.kind else QColor(get_color("border"))
        text_color = QColor(get_color("text"))
        muted = QColor(get_color("text_secondary"))
        rect = option.rect.adjusted(6, 3, -6, -3)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(option.rect, QColor(get_color("surface_light")))
        painter.setFont(option.font)
        painter.setPen(QPen(color if focused else QColor(get_color("border_light")), 1))
        painter.setBrush(QColor(get_color("surface")))
        painter.drawRoundedRect(rect, 6, 6)
        if entry.kind or focused:
            tint = QColor(color if entry.kind else get_color("accent"))
            tint.setAlpha(54 if focused else 23)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(rect, 6, 6)

        metrics = option.fontMetrics
        align = Qt.AlignmentFlag.AlignVCenter
        number_width = max(29, metrics.horizontalAdvance(str(entry.position)) + 14)
        marker_width = 22
        painter.setPen(muted)
        painter.drawText(QRect(rect.left(), rect.top(), number_width, rect.height()),
                         align | Qt.AlignmentFlag.AlignHCenter, str(entry.position))

        name_left = rect.left() + number_width + 5
        max_name_width = max(0, rect.right() - marker_width - name_left)
        if entry.version is not None:
            version_width = min(max(0, max_name_width // 3), metrics.horizontalAdvance(entry.version) + 16)
            version_rect = QRect(rect.right() - marker_width - version_width, rect.top() + 4,
                                 version_width, rect.height() - 8)
            tint = _stamp_color("updated")
            tint.setAlpha(46)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(version_rect, 4, 4)
            painter.setPen(text_color)
            version = metrics.elidedText(entry.version, Qt.TextElideMode.ElideRight, max(0, version_width - 8))
            painter.drawText(version_rect, align | Qt.AlignmentFlag.AlignHCenter, version)
            max_name_width = max(0, max_name_width - version_width - 6)

        painter.setPen(text_color)
        name = metrics.elidedText(entry.name, Qt.TextElideMode.ElideRight, max_name_width)
        painter.drawText(QRect(name_left, rect.top(), max_name_width, rect.height()), align, name)
        if entry.kind:
            painter.setPen(color.darker(140) if text_color.lightness() < 128 else color.lighter(115))
            marker = _DIFF_MARKERS[entry.kind][0]
            painter.drawText(QRect(rect.right() - marker_width, rect.top(), marker_width, rect.height()),
                             align | Qt.AlignmentFlag.AlignHCenter, marker)
        painter.restore()


class _ProfileDiffModel(QAbstractTableModel):
    def __init__(self, before, after, changes, headers, parent):
        super().__init__(parent)
        self._profiles = {_LEFT: before, _RIGHT: after}
        self._changes = {change.mod_id: change for change in changes}
        self._headers = headers
        self._rows = {}
        self._row_by_id = {}
        self._move_links = {}
        self.set_changes_only(False)

    def set_changes_only(self, enabled: bool):
        self.beginResetModel()
        self._rows = {
            column: [(position, mod_id) for position, mod_id in enumerate(profile.mod_order, 1)
                     if not enabled or mod_id in self._changes]
            for column, profile in self._profiles.items()
        }
        self._row_by_id = {
            column: {mod_id: row for row, (_, mod_id) in enumerate(entries)}
            for column, entries in self._rows.items()
        }
        self._move_links = {_LEFT: {}, _RIGHT: {}}
        for change in self._changes.values():
            if change.order_changed and (link := self.link(change.mod_id)) is not None:
                left, right = link
                self._move_links[_LEFT][left] = link
                self._move_links[_RIGHT][right] = link
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else max(len(self._rows.get(_LEFT, ())), len(self._rows.get(_RIGHT, ())))

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole
                and 0 <= section < len(self._headers)):
            return self._headers[section]
        return super().headerData(section, orientation, role)

    def flags(self, index):
        if self._row_entry(index) is None:
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def _row_entry(self, index):
        rows = self._rows.get(index.column(), ())
        if index.isValid() and index.row() < len(rows):
            return rows[index.row()]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role not in (_ENTRY_ROLE, Qt.ItemDataRole.DisplayRole,
                        Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
            return None
        entry = self._row_entry(index)
        if entry is None:
            return None
        position, mod_id = entry
        reference = self._profiles[index.column()].mod_references.get(mod_id, {})
        change = self._changes.get(mod_id)
        name = str(reference.get("name") or (change.name if change else mod_id))
        if role == Qt.ItemDataRole.DisplayRole:
            return name

        kind = _change_kind(change) if change else ""
        version = None
        if kind in ("moved", "updated") and change.previous_version != change.next_version:
            version = str(reference.get("version") or "—")
        if role == _ENTRY_ROLE:
            return _Entry(mod_id, name, position, kind, version)

        tooltip = [name, str(reference.get("original_id") or mod_id)]
        source = reference.get("source")
        if isinstance(source, dict):
            provenance = " · ".join(str(source[key]) for key in ("type", "provider", "item_id") if source.get(key))
            if provenance:
                tooltip.append(provenance)
        if kind == "added":
            tooltip.append(tr("profile_change_enabled", position))
        elif kind == "removed":
            tooltip.append(tr("profile_change_disabled", position))
        elif kind == "moved":
            tooltip.append(tr("profile_change_moved", change.previous_position, change.next_position)
                           if change.previous_position != change.next_position else tr("profile_diff_moved"))
        if version is not None:
            tooltip.append(tr("profile_change_version", change.previous_version or "—", change.next_version or "—"))
        return ("\n" if role == Qt.ItemDataRole.ToolTipRole else ", ").join(tooltip)

    def index_for_mod(self, column, mod_id):
        row = self._row_by_id[column].get(mod_id)
        return self.index(row, column) if row is not None else QModelIndex()

    def link(self, mod_id):
        left = self._row_by_id[_LEFT].get(mod_id)
        right = self._row_by_id[_RIGHT].get(mod_id)
        return (left, right) if left is not None and right is not None else None

    def visible_move_links(self, first, last):
        return {link for links in self._move_links.values() for row in range(first, last + 1)
                if (link := links.get(row)) is not None}


class _ProfileDiffView(QTableView):
    def __init__(self, before, after, changes, before_label, after_label, parent):
        super().__init__(parent)
        self.selected_mod_id = None
        headers = [f"{before_label}  ·  {len(before.mod_order)}", "", f"{after_label}  ·  {len(after.mod_order)}"]
        self._diff_model = _ProfileDiffModel(before, after, changes, headers, self)
        self.setModel(self._diff_model)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(max(34, self.fontMetrics().height() + 15))

        header = self.horizontalHeader()
        header.setSectionResizeMode(_LEFT, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_LINK, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_RIGHT, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(_LINK, 104)
        self.setAccessibleName(tr("profile_compare"))
        header.setStyleSheet(
            f"QHeaderView::section {{ background: {get_color('surface_light')}; color: {get_color('text')};"
            f" border: 0; border-bottom: 1px solid {get_color('border_light')}; padding: 7px; font-weight: bold; }}"
        )
        self.setStyleSheet(f"QTableView {{ background: {get_color('surface_light')};"
                           f" border: 1px solid {get_color('border')}; border-radius: 6px; }}")
        self.setItemDelegate(_EntryDelegate(self))
        self.selectionModel().currentChanged.connect(self._select_entry)
        self.activated.connect(self._jump_to_match)

    def set_changes_only(self, enabled: bool):
        selected = self.selected_mod_id
        self.selected_mod_id = None
        self._diff_model.set_changes_only(enabled)
        if selected is not None:
            saved = self._diff_model.index_for_mod(_LEFT, selected)
            if not saved.isValid():
                saved = self._diff_model.index_for_mod(_RIGHT, selected)
            if saved.isValid():
                self.setCurrentIndex(saved)

    def _select_entry(self, index, _previous):
        entry = index.data(_ENTRY_ROLE)
        self.selected_mod_id = entry.mod_id if entry is not None else None
        self.viewport().update()

    def _jump_to_match(self, index):
        entry = index.data(_ENTRY_ROLE)
        if entry is None:
            return
        other_column = _RIGHT if index.column() == _LEFT else _LEFT
        counterpart = self._diff_model.index_for_mod(other_column, entry.mod_id)
        if counterpart.isValid():
            self.setCurrentIndex(counterpart)
            self.scrollTo(counterpart, QAbstractItemView.ScrollHint.PositionAtCenter)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if dy:
            self.viewport().update(self.columnViewportPosition(_LINK), 0,
                                   self.columnWidth(_LINK), self.viewport().height())

    def paintEvent(self, event):
        super().paintEvent(event)
        start = self.columnViewportPosition(_LINK)
        end = start + self.columnWidth(_LINK)
        gutter = QRect(start, 0, end - start, self.viewport().height())
        if not event.rect().intersects(gutter):
            return
        painter = QPainter(self.viewport())
        painter.setClipRect(gutter)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(gutter, QColor(get_color("surface_light")))

        color = _stamp_color("moved")
        color.setAlpha(120)
        normal_pen = QPen(color, 1.6)
        first = max(0, self.rowAt(0))
        last = self.rowAt(gutter.bottom())
        last = self._diff_model.rowCount() - 1 if last < 0 else last
        for left, right in self._diff_model.visible_move_links(first, last):
            self._draw_link(painter, left, right, start, end, gutter.bottom(), normal_pen)
        if self.selected_mod_id is not None and (link := self._diff_model.link(self.selected_mod_id)) is not None:
            self._draw_link(painter, *link, start, end, gutter.bottom(), QPen(_stamp_color("moved"), 2.7))
        painter.end()

    def _draw_link(self, painter, left, right, start, end, bottom, pen):
        y1 = self.rowViewportPosition(left) + self.rowHeight(left) / 2
        y2 = self.rowViewportPosition(right) + self.rowHeight(right) / 2
        top, bottom = -5, bottom + 5
        if max(y1, y2) < top or min(y1, y2) > bottom:
            return
        x1, x2 = start + 2, end - 3
        middle = (x1 + x2) / 2
        path = QPainterPath(QPointF(x1, y1))
        path.cubicTo(middle, y1, middle, y2, x2, y2)
        painter.strokePath(path, pen)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(pen.color())
        if top <= y1 <= bottom:
            painter.drawEllipse(QPointF(x1, y1), 2.5, 2.5)
        if top <= y2 <= bottom:
            painter.drawEllipse(QPointF(x2, y2), 2.5, 2.5)


class ProfileConflictModel(QAbstractListModel):
    def __init__(self, conflicts: ConflictPairs, names: dict[str, str]):
        super().__init__()
        self._conflicts = conflicts
        self._names = names
        self._template = tr("dependency_conflict")
        self.page = 1

    @property
    def total(self) -> int:
        return len(self._conflicts)

    @property
    def page_count(self) -> int:
        return max(1, (self.total + _CONFLICT_PAGE_SIZE - 1) // _CONFLICT_PAGE_SIZE)

    def set_page(self, page: int):
        if page == self.page or not 1 <= page <= self.page_count:
            return
        self.beginResetModel()
        self.page = page
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else min(_CONFLICT_PAGE_SIZE, self.total - (self.page - 1) * _CONFLICT_PAGE_SIZE)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if (index.isValid() and index.row() < self.rowCount()
                and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole)):
            row = index.row() + (self.page - 1) * _CONFLICT_PAGE_SIZE
            return self._message(self._conflicts.pair_at(row))
        return None

    def _message(self, conflict: tuple[str, str]) -> str:
        first, second = conflict
        try:
            return self._template.format(self._names[first], self._names[second])
        except (IndexError, KeyError, ValueError):
            return self._template

    def copy_all(self):
        QApplication.clipboard().setText("\n".join(map(self._message, self._conflicts)))

    def export_all(self, path: Path):
        lines = map(self._message, self._conflicts)
        chunks = (("\n".join(batch) + "\n").encode("utf-8") for batch in batched(lines, 1024))
        FileUtils.write_bytes_atomically(path, chunks)


def _show_profile_conflicts(parent: QDialog, conflicts: ProfileConflictModel):
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("profile_conflict_details", conflicts.total))
    dialog.resize(720, 460)
    layout = QVBoxLayout(dialog)
    view = QTableView(dialog)
    view.setModel(conflicts)
    view.setShowGrid(False)
    view.setWordWrap(False)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    view.horizontalHeader().hide()
    view.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
    view.verticalHeader().setDefaultSectionSize(view.fontMetrics().height() + 8)
    view.verticalHeader().hide()
    layout.addWidget(view, 1)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
    if conflicts.page_count > 1:
        page = QSpinBox(dialog)
        page.setRange(1, conflicts.page_count)
        page.setPrefix(tr("profile_conflict_page") + " ")
        page.setSuffix(f" / {conflicts.page_count}")
        page.setValue(conflicts.page)
        page.valueChanged.connect(conflicts.set_page)
        layout.addWidget(page)
        export = buttons.addButton(tr("profile_export_conflicts"), QDialogButtonBox.ButtonRole.ActionRole)

        def export_conflicts():
            title = tr("profile_export_conflicts")
            filename, _ = QFileDialog.getSaveFileName(dialog, title, "conflicts.txt", "*.txt")
            if filename:
                try:
                    run_background_task(dialog, title, lambda: conflicts.export_all(Path(filename)))
                except OSError as error:
                    QMessageBox.warning(dialog, title, str(error))

        export.clicked.connect(export_conflicts)
    else:
        copy = buttons.addButton(tr("profile_copy_all_conflicts"), QDialogButtonBox.ButtonRole.ActionRole)

        def copy_conflicts():
            conflicts.copy_all()
            copy.setText(tr("copied"))

        copy.clicked.connect(copy_conflicts)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def show_profile_changes(parent, title, before, after, *, details=(), conflicts: ProfileConflictModel | None = None,
                         action=None, before_label=None, after_label=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(980, 590)
    dialog.setMinimumSize(560, 330)
    layout = QVBoxLayout(dialog)

    changes = compare_profiles(before, after)
    counts = Counter(_change_kind(change) for change in changes)
    counts["updated"] += sum(
        change.order_changed and change.previous_version != change.next_version for change in changes
    )
    view = _ProfileDiffView(before, after, changes, before_label or tr("profile_diff_before"),
                            after_label or tr("profile_diff_after"), dialog)
    summary = QHBoxLayout()
    for kind, (symbol, _color_key) in _DIFF_MARKERS.items():
        color = _stamp_color(kind)
        color.setAlpha(46 if counts[kind] else 18)
        label = QLabel(f"{symbol}  {tr('profile_diff_' + kind)}  {counts[kind]}", dialog)
        label.setStyleSheet(f"background: rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()});"
                            " border-radius: 5px; padding: 4px 8px;")
        summary.addWidget(label)
    summary.addStretch()
    changes_only = QCheckBox(tr("profile_diff_only_changes"), dialog)
    changes_only.setEnabled(bool(changes))
    changes_only.toggled.connect(view.set_changes_only)
    summary.addWidget(changes_only)
    layout.addLayout(summary)
    layout.addWidget(view, 1)

    messages = list(details)
    if before.game_options != after.game_options:
        messages.append(tr("profile_change_options"))
    if before.game_version != after.game_version:
        messages.append(tr("profile_change_game_version", before.game_version or "—", after.game_version or "—"))
    if messages:
        notes = QPlainTextEdit("\n".join(messages), dialog)
        notes.setReadOnly(True)
        height = notes.fontMetrics().lineSpacing()
        notes.setFixedHeight(min(len(messages), 3) * height + 20)
        layout.addWidget(notes)
    if conflicts is not None:
        conflicts.setParent(dialog)
        conflict_button = QPushButton(tr("profile_conflict_details", conflicts.total), dialog)
        conflict_button.clicked.connect(lambda: _show_profile_conflicts(dialog, conflicts))
        layout.addWidget(conflict_button, alignment=Qt.AlignmentFlag.AlignLeft)
    if not changes and not messages and conflicts is None:
        layout.addWidget(QLabel(tr("profile_change_none"), dialog))

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel if action else QDialogButtonBox.StandardButton.Close)
    if action:
        buttons.addButton(action, QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
