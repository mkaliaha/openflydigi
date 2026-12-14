// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick.Layouts
import org.kde.kirigamiaddons.formcard as FormCard

ColumnLayout {
    ProfileLibraryDialog { id: library }

    FormCard.FormCard {
        FormCard.FormButtonDelegate {
            objectName: "openProfileLibrary"
            text: "Profile library…"
            description: "Back up the active slot, import, export or restore a saved profile."
            icon.name: "folder-open"
            onClicked: library.open()
        }
    }
}
