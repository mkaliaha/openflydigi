// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: GPL-3.0-or-later

import QtQuick
import QtTest
import OpenFlydigi
import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "DockStock"
    when: windowShown
    width: 900
    height: 700
    visible: true

    Component {
        id: pageComponent
        DockPage { anchors.fill: parent }
    }

    SignalSpy {
        id: uploads
        target: App.dock
        signalName: "lightingRequested"
    }

    function cleanup() {
        App.dock.setSelector("");
        Fixture.clearStockImage();
    }

    function test_confirm_preview_then_apply() {
        Fixture.seedDockStock();
        tryCompare(App.dock, "present", true);
        const page = createTemporaryObject(pageComponent, suite);
        verify(page);
        waitForRendering(page);
        const apply = findChild(findChild(page, "dockPictureApplyRow"), "dockApplyButton");
        compare(findChild(page, "dockModeBox").displayText, "Default");
        verify(!apply.enabled);
        compare(Fixture.dockDownloads(), 0);

        const pick = findChild(page, "dockPickStockButton");
        const picker = findChild(page, "dockStockPicker");
        const prompt = findChild(page, "dockDownloadPrompt");
        pick.clicked();
        tryCompare(picker, "visible", true);
        const row = sku => findChild(picker.contentItem, "dockStockEdition" + sku);
        tryVerify(() => !!row(3) && !!row(0));
        compare(App.dock.stockEditions.length, 11);
        compare(App.dock.stockEditions[0].sku, 3);
        verify(row(3).modelData.current && !row(3).modelData.downloaded);
        compare(picker.currentLabel, "This dock");
        verify(row(0).modelData.downloaded && !row(0).modelData.current);
        waitForRendering(row(3));
        mouseClick(row(3));
        tryCompare(prompt, "visible", true);
        verify(prompt.subtitle.includes("Skirk") && prompt.subtitle.includes("KiB"));
        verify(prompt.subtitle.includes(App.downloadWarning));
        prompt.reject();
        tryCompare(prompt, "visible", false);
        compare(Fixture.dockDownloads(), 0);
        verify(!apply.enabled);
        mouseClick(row(3));
        tryCompare(prompt, "visible", true);
        findChild(page, "dockDownloadStock").trigger();
        tryCompare(picker, "visible", false);
        tryCompare(App.dock, "hasStock", true);
        compare(Fixture.dockDownloads(), 1);
        compare(uploads.count, 0);
        compare(App.dock.frameCount, 3);
        compare(findChild(page, "dockPreviewTimer").interval, 40);
        compare(findChild(page, "dockWedge").colours.length, 162);
        verify(!findChild(page, "dockCropRow").visible);
        const review = findChild(page, "dockStockReview");
        verify(review.text.includes("Skirk"));
        verify(review.description.includes("Default") && review.description.includes("50%"));
        verify(apply.enabled);
        apply.clicked();
        compare(uploads.count, 1);
        tryCompare(App.dock, "busy", false);
        compare(App.dock.error, "");
        verify(Fixture.dockRestored());

        const interval = findChild(page, "dockPictureInterval");
        function enterTime(tens, expected) {
            interval.contentItem.forceActiveFocus();
            interval.contentItem.selectAll();
            keyClick(tens);
            keyClick(Qt.Key_1);
            keyClick(Qt.Key_Return);
            apply.forceActiveFocus();
            tryCompare(interval, "value", expected);
            compare(interval.contentItem.text, String(expected));
            compare(App.dock.intervalMs, expected);
        }
        enterTime(Qt.Key_4, 40);
        verify(review.description.includes("Default"));
        enterTime(Qt.Key_7, 80);
        verify(review.description.includes("Custom"));
        enterTime(Qt.Key_4, 40);
        verify(review.description.includes("Default"));
        pick.clicked();
        tryCompare(picker, "visible", true);
        tryVerify(() => row(3).modelData.downloaded);
        waitForRendering(row(0));
        mouseClick(row(0));
        tryCompare(App.dock, "loadingStock", false);
        verify(review.description.includes("Custom"));
        compare(Fixture.dockDownloads(), 1);
        compare(uploads.count, 1);
    }
}
