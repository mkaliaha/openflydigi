// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The screen page. Its two halves cost wildly different amounts -- a display
// setting is one packet, an upload is minutes -- so most of what is worth
// checking here is that the expensive one cannot be started by accident and
// says what it will cost first.

import QtQuick
import QtTest
import OpenFlydigi

import "../../gui/qml/pages"

TestCase {
    id: suite
    name: "Screen"
    when: windowShown
    width: 900
    height: 700
    visible: true

    property var page: null

    SignalSpy {
        id: uploadSpy
        target: App.screen
        signalName: "uploadRequested"
    }

    SignalSpy {
        id: settingSpy
        target: App.screen
        signalName: "settingRequested"
    }

    Component {
        id: pageComponent
        ScreenPage {
            anchors.fill: parent
        }
    }

    function init() {
        Pad.reset();
        Fixture.resetCounts();
        App.screen.clear();
        uploadSpy.clear();
        settingSpy.clear();
        App.reload();
        // The screen state arrives on the worker thread like everything else,
        // and the switches stay disabled until it has.
        tryVerify(() => Fixture.screenStatusReads >= 1, 5000,
                  "the screen state never arrived");
        page = createTemporaryObject(pageComponent, suite);
        verify(page, "the screen page did not load");
        waitForRendering(page);
    }

    function cleanup() {
        Fixture.clearStockImage();
        // A read still in flight would land during the next case and be blamed
        // on whatever was running then. Same trap as the lighting suite.
        let seen = Fixture.screenStatusReads;
        wait(150);
        tryVerify(() => Fixture.screenStatusReads === seen, 2000,
                  "a read was still arriving between cases");
    }

    function test_nothing_can_be_sent_before_a_picture_is_chosen() {
        compare(App.screen.frameCount, 0);
        verify(!findChild(page, "screenUploadButton").enabled,
               "the send button should be dead with nothing loaded");
        verify(!findChild(page, "screenClearButton").enabled);
        compare(findChild(page, "screenPreview").visible, false);
        verify(findChild(page, "screenPreviewPlaceholder").visible);
    }

    function test_a_still_picture_loads_and_can_be_sent() {
        verify(App.screen.open(Fixture.testImage(1)), "the picture did not load");
        tryCompare(App.screen, "frameCount", 1);
        verify(!App.screen.animated, "one frame is not an animation");
        verify(findChild(page, "screenUploadButton").enabled);
        verify(findChild(page, "screenPreview").visible,
               "a loaded picture should show a preview");
        // The estimate is the whole reason the summary line exists.
        verify(App.screen.estimate.length > 0, "no estimate was offered");
    }

    function test_an_animation_reports_every_frame_it_found() {
        verify(App.screen.open(Fixture.testImage(4)));
        tryCompare(App.screen, "frameCount", 4);
        verify(App.screen.animated);
        verify(findChild(page, "screenInterval").enabled,
               "the frame interval should be editable for an animation");
        verify(findChild(page, "screenUploadButton").enabled);
    }

    function test_changing_the_interval_updates_the_preview() {
        verify(App.screen.open(Fixture.testImage(4)));
        tryCompare(App.screen, "frameCount", 4);
        const interval = findChild(page, "screenInterval");
        const timer = findChild(page, "screenPreviewTimer");
        compare(interval.value, 120);
        interval.increase();
        compare(App.screen.interval, 130);
        compare(timer.interval, 130);
        App.screen.interval = 100;
        compare(interval.value, 100);
        verify(interval.label.includes("10 FPS"));
        compare(uploadSpy.count, 0);
    }

    function test_the_interval_is_only_editable_for_an_animation() {
        verify(App.screen.open(Fixture.testImage(1)));
        tryCompare(App.screen, "frameCount", 1);
        verify(!findChild(page, "screenInterval").enabled,
               "a still picture has no frame rate to set");
    }

    function test_apex5_stock_timing_is_separate_from_preview() {
        Fixture.seedStockImage();
        const pick = findChild(page, "screenPickStockButton");
        const picker = findChild(page, "screenStockPicker");
        const prompt = findChild(page, "screenDownloadPrompt");
        verify(pick.visible && pick.enabled);
        verify(!picker.visible);
        mouseClick(pick);
        tryCompare(picker, "visible", true);
        const row = sku => findChild(picker.contentItem, "screenStockEdition" + sku);
        tryVerify(() => !!row(128));
        for (const [sku, name] of [[154, "Phainon"], [155, "Camille"], [156, "Arcane"], [157, "Ayanami Rei"]])
            verify(row(sku).text.includes(name));
        verify(row(128).modelData.current);
        verify(!row(129).modelData.current);
        for (const sku of [128, 149, 150])
            verify(row(sku).modelData.downloaded);
        verify(!row(129).modelData.downloaded);
        tryVerify(() => picker.contentItem.height >= row(129).height * 2);
        waitForRendering(row(129));
        mouseClick(row(129));
        tryCompare(prompt, "visible", true);
        verify(prompt.subtitle.includes(row(129).text));
        verify(prompt.subtitle.includes("MiB"));
        verify(prompt.subtitle.includes(App.downloadWarning));
        verify(!App.screen.downloading);
        prompt.reject();
        tryCompare(prompt, "visible", false);
        verify(picker.visible);
        compare(App.screen.frameCount, 0);
        mouseClick(row(128));
        tryCompare(picker, "visible", false);
        verify(!App.screen.downloading);
        tryCompare(App.screen, "frameCount", 2);
        compare(findChild(page, "screenPictureTitle").title, row(128).text);
        verify(!findChild(page, "screenPreviewTimer").running);
        compare(findChild(page, "screenSummary").text, "Still picture · 2 identical frames");
        verify(findChild(page, "screenStockTiming").visible);
        verify(!findChild(page, "screenInterval").visible);
        compare(findChild(page, "screenStockTiming").text, "Factory timing");
        verify(findChild(page, "screenCropRow").visible);
        verify(findChild(page, "screenCropImage").source.toString().endsWith(".png"));
        compare(findChild(page, "screenPreviewTimer").interval, 40);
        compare(findChild(page, "screenUploadButton").text, "Restore stock image");
        verify(App.screen.canUpload);
        App.screen.zoom = 5;
        App.screen.framingSettled();
        tryCompare(App.screen, "encoding", false);
        compare(findChild(page, "screenUploadButton").text, "Send to the pad");
        verify(findChild(page, "screenInterval").label.includes("25 FPS"));
        verify(App.screen.open(Fixture.testImage(4)));
        tryCompare(App.screen, "frameCount", 4);
        compare(findChild(page, "screenPictureTitle").title, "Picture");
        verify(!findChild(page, "screenStockTiming").visible);
        verify(findChild(page, "screenInterval").visible);
        verify(findChild(page, "screenInterval").label.includes("8.33 FPS"));
        verify(findChild(page, "screenPreviewTimer").running);
        compare(findChild(page, "screenPreviewTimer").interval, 120);
        compare(uploadSpy.count, 0);
    }

    function test_upload_progress_does_not_rewind_the_preview() {
        verify(App.screen.open(Fixture.testImage(4)));
        tryCompare(App.screen, "frameCount", 4);
        page.previewFrame = 2;
        for (let packet = 1; packet <= 50; ++packet)
            App.screen.progressReceived(packet, 200);
        compare(findChild(page, "screenProgress").value, 0.25);
        compare(page.previewFrame, 2);
        compare(findChild(page, "screenPreview").source.toString(), App.screen.previewFrames[2]);
        tryCompare(page, "previewFrame", 3);
        App.screen.uploadFinished(true);
        compare(page.previewFrame, 3);
        App.screen.clear();
        compare(page.previewFrame, 0);
    }

    function test_changing_the_fit_re_encodes_rather_than_reloading() {
        verify(App.screen.open(Fixture.testImage(4)));
        tryCompare(App.screen, "frameCount", 4);
        let before = App.screen.previewSource;

        App.screen.fitMode = 1;
        tryCompare(App.screen, "fitMode", 1);
        compare(App.screen.frameCount, 4, "the frames should survive a fit change");

        // `tryVerify`, because the encode is no longer done by the time this
        // line runs: it is a per-pixel pass over every held frame, about 1.3 s
        // for a 200-frame animation, and it moved off the GUI thread. So the
        // fit changes now and the preview follows when the worker reports.
        // Waiting on `encoding` first makes a failure say which half broke.
        tryCompare(App.screen, "encoding", false, 5000,
                   "the encode never finished");
        // The preview is written to one path, so Qt would show a cached image
        // without something varying in the URL.
        verify(App.screen.previewSource !== before,
               "the preview did not change when the fit did");
    }

    function test_clearing_puts_the_page_back() {
        verify(App.screen.open(Fixture.testImage(1)));
        tryCompare(App.screen, "frameCount", 1);
        findChild(page, "screenClearButton").clicked();
        tryCompare(App.screen, "frameCount", 0);
        verify(!findChild(page, "screenUploadButton").enabled);
        verify(findChild(page, "screenPreviewPlaceholder").visible);
    }

    function test_the_display_switch_requests_the_always_on_setting() {
        let toggle = findChild(page, "screenAlwaysOn");
        verify(toggle.enabled, "the switch should be live once the state is read");
        let wanted = !App.screen.alwaysOn;

        App.screen.setAlwaysOn(wanted);
        compare(settingSpy.count, 1);
        compare(settingSpy.signalArguments[0][0], "always_on");
        compare(settingSpy.signalArguments[0][1], wanted);
        tryCompare(App.screen, "alwaysOn", wanted);
    }

    function test_the_status_bar_switch_requests_its_own_setting() {
        App.screen.setStatusBarAlwaysOn(true);
        compare(settingSpy.count, 1);
        compare(settingSpy.signalArguments[0][0], "status_bar_always_on");
        tryCompare(App.screen, "statusBarAlwaysOn", true);
        // And it left the display alone, which shares the same command.
        verify(!App.screen.busy);
    }

    // Nothing here presses Send. `upload()` is wired to the worker, and the
    // worker's screen path switches the pad into upgrade mode and then waits
    // half a minute for a serial device -- which stalls the worker thread and
    // fails every case after it. What the button does with a busy model is
    // covered headlessly in test_models.py, where no worker is attached.
}
