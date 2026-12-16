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
            description: "Back up, import, export or restore a profile. Settings stay on the pad."
            icon.name: "folder-open"
            onClicked: library.open()
        }
    }
}
