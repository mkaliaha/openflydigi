// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import OpenFlydigi

// Bind to the concrete editor at creation. A leaving page may stay alive
// during the stack animation after the next device has already been selected.
Loader {
    id: root
    required property string sectionId
    required property Gpa6Controller controller
    Component.onCompleted: {
        const name = root.controller.featureName(root.sectionId)
        if (name)
            setSource(Qt.resolvedUrl(name + ".qml"), root.controller.featureProperties(root.sectionId))
    }
}
