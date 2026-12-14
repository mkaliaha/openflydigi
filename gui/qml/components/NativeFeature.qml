// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import Apex5

// Bind to the concrete editor at creation. A leaving page may stay alive
// during the stack animation after the next device has already been selected.
Loader {
    id: root
    required property string sectionId
    Component.onCompleted: {
        const name = App.navigation.featureName(root.sectionId)
        if (name)
            setSource(Qt.resolvedUrl(name + ".qml"), App.navigation.featureProperties(root.sectionId))
    }
}
