from dataclasses import dataclass

from PyQt6.QtCore import (
    QAbstractListModel, QAbstractTableModel, QModelIndex, QSignalBlocker, QSortFilterProxyModel, Qt, pyqtSignal,
)
from PyQt6.QtWidgets import QAbstractItemView, QComboBox, QHeaderView, QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget

from ui.i18n import tr


@dataclass(frozen=True, slots=True)
class ChoiceOptions:
    entries: tuple[tuple[str, str], ...]
    rows_by_id: dict[str, int]

    @classmethod
    def from_entries(cls, entries):
        entries = tuple(entries)
        return cls(entries, {key: row for row, (key, _) in enumerate(entries, 1)})

    def label_for(self, key: str) -> str:
        return self.entries[self.rows_by_id[key] - 1][1]


@dataclass(frozen=True, slots=True)
class ChoiceRow:
    key: str
    label: str
    options: ChoiceOptions


class _OptionsModel(QAbstractListModel):
    def __init__(self, row: ChoiceRow, owners: dict[str, str], empty_label: str, parent):
        super().__init__(parent)
        self._row = row
        self._owners = owners
        self._empty_label = empty_label

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._row.options.entries) + 1

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        key, label = self._row.options.entries[index.row() - 1] if index.row() else (None, self._empty_label)
        if role == Qt.ItemDataRole.UserRole:
            return key
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return label
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        owner = self._owners.get(self.data(index, Qt.ItemDataRole.UserRole))
        if owner is None or owner == self._row.key:
            return Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.NoItemFlags

    def update_availability(self, candidate):
        row = self._row.options.rows_by_id.get(candidate)
        if row is not None:
            index = self.index(row, 0)
            self.dataChanged.emit(index, index)


class _ChoiceTableModel(QAbstractTableModel):
    def __init__(self, rows, headers, empty_label, initial, exclusive, parent):
        super().__init__(parent)
        self.rows = rows
        self._headers = headers
        self.empty_label = empty_label
        self.choices = dict(initial or {})
        self._exclusive = exclusive
        self.owners = {value: key for key, value in self.choices.items()} if exclusive else {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        row = self.rows[index.row()]
        if index.column() == 0:
            return row.label
        choice = self.choices.get(row.key)
        return row.options.label_for(choice) if choice is not None else self.empty_label

    def select(self, index, choice):
        row = self.rows[index.row()]
        if choice is not None and choice not in row.options.rows_by_id:
            return False
        key = row.key
        previous = self.choices.get(key)
        if previous == choice or self.owners.get(choice, key) != key:
            return False
        if previous is not None:
            self.choices.pop(key)
            if self._exclusive:
                self.owners.pop(previous)
        if choice is not None:
            self.choices[key] = choice
            if self._exclusive:
                self.owners[choice] = key
        index = index.siblingAtColumn(1)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole])
        return True


class ChoiceTable(QWidget):
    """Review a list of choices with one editor for the current row."""

    choices_changed = pyqtSignal()

    def __init__(self, rows: list[ChoiceRow], *, row_title: str, empty_label: str, initial=None,
                 exclusive=False, advance=False, parent=None):
        super().__init__(parent)
        self._advance = advance
        self._model = _ChoiceTableModel(rows, (row_title, tr("mod_choice_selected")), empty_label,
                                       initial, exclusive, self)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(self._model)
        self._proxy.setFilterKeyColumn(-1)
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._view = QTableView(self)
        self._view.setModel(self._proxy)
        self._view.setWordWrap(False)
        self._view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        vertical = self._view.verticalHeader()
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vertical.setDefaultSectionSize(self._view.fontMetrics().height() + 8)
        vertical.hide()

        self._search = QLineEdit(self)
        self._search.setPlaceholderText(tr("search"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter_rows)
        self._editor = QComboBox(self)
        self._editor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._editor.setAccessibleName(tr("mod_choice_selected"))
        self._editor.activated.connect(self._select_candidate)
        self._options_model = None
        self._editor_row = None
        self._view.selectionModel().currentRowChanged.connect(self._sync_editor)
        self._view.activated.connect(lambda _: self._open_editor())
        self._view.clicked.connect(self._on_cell_clicked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._search)
        layout.addWidget(self._view, 1)
        layout.addWidget(self._editor)

        first = next((i for i, row in enumerate(rows) if row.key not in self._model.choices), 0)
        self._view.setCurrentIndex(self._proxy.index(first, 0))
        self._sync_editor(self._view.currentIndex())

    def selections(self) -> dict[str, str]:
        return self._model.choices.copy()

    def has_selection(self) -> bool:
        return bool(self._model.choices)

    def _filter_rows(self, text):
        self._proxy.setFilterFixedString(text.strip())
        if not self._view.currentIndex().isValid():
            self._view.setCurrentIndex(self._proxy.index(0, 0))
        self._sync_editor(self._view.currentIndex())

    def _sync_editor(self, index):
        source = self._proxy.mapToSource(index)
        self._editor.setEnabled(source.isValid())
        if not source.isValid():
            self._editor.setCurrentIndex(-1)
            self._editor.setToolTip("")
            return
        row = self._model.rows[source.row()]
        if row is not self._editor_row:
            options = _OptionsModel(row, self._model.owners, self._model.empty_label, self)
            previous = self._options_model
            self._editor_row = row
            self._options_model = options
            self._editor.setModel(options)
            if previous is not None:
                previous.deleteLater()
        self._editor.setCurrentIndex(row.options.rows_by_id.get(self._model.choices.get(row.key), 0))
        self._editor.setToolTip(self._editor.currentText())

    def _open_editor(self):
        if self._editor.isEnabled():
            self._editor.setFocus()
            self._editor.showPopup()

    def _on_cell_clicked(self, index):
        if index.column() == 1:
            self._open_editor()

    def _select_candidate(self, _):
        index = self._view.currentIndex()
        choice = self._editor.currentData()
        if not index.isValid() or not self._model.select(self._proxy.mapToSource(index), choice):
            self._sync_editor(index)
            return
        self._editor.setToolTip(self._editor.currentText())
        self.choices_changed.emit()
        if self._advance and choice is not None:
            for number in range(index.row() + 1, self._proxy.rowCount()):
                next_index = self._proxy.index(number, 0)
                row = self._model.rows[self._proxy.mapToSource(next_index).row()]
                if row.key not in self._model.choices:
                    self._view.setCurrentIndex(next_index)
                    self._view.setFocus()
                    break


class ChoiceForm(QWidget):
    """Show each choice next to its description in small, exclusive reviews."""

    def __init__(self, rows: list[ChoiceRow], *, empty_label: str, initial, parent=None):
        super().__init__(parent)
        self._model = _ChoiceTableModel(rows, ("", ""), empty_label, initial, True, self)
        self._options_models = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for number, row in enumerate(rows):
            label = QLabel(row.label, self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)

            combo = QComboBox(self)
            combo.setAccessibleName(row.label)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            options = _OptionsModel(row, self._model.owners, empty_label, combo)
            self._options_models.append(options)
            combo.setModel(options)
            combo.setCurrentIndex(row.options.rows_by_id.get(initial.get(row.key), 0))
            combo.setToolTip(combo.currentText())
            combo.currentIndexChanged.connect(lambda _, n=number, editor=combo: self._select_candidate(n, editor))
            layout.addWidget(combo)
            layout.addSpacing(8)

    def selections(self) -> dict[str, str]:
        return self._model.choices.copy()

    def _select_candidate(self, number, combo):
        row = self._model.rows[number]
        previous = self._model.choices.get(row.key)
        choice = combo.currentData()
        if not self._model.select(self._model.index(number, 1), choice):
            with QSignalBlocker(combo):
                combo.setCurrentIndex(row.options.rows_by_id.get(previous, 0))
            return
        combo.setToolTip(combo.currentText())
        for model in self._options_models:
            model.update_availability(previous)
            model.update_availability(choice)
