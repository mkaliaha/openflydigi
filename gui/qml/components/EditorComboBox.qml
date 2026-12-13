// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

// Replacing the list of labels resets the inner ComboBox to row zero, even
// when the editor still selects the same record. Install the list first
// and reapply the editor's selection on every replacement.
FormComboBox {
    required property list<string> labels
    required property int editorIndex

    function syncSelection() {
        currentIndex = editorIndex < labels.length ? editorIndex : -1
    }

    onEditorIndexChanged: syncSelection()
    onLabelsChanged: {
        model = labels
        syncSelection()
    }
}
