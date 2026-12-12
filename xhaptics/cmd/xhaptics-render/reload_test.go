// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"io"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func testLoader(t *testing.T) gameLoader {
	t.Helper()
	g := gameFixture(t)
	return gameLoader{path: filepath.Join(g.dir, "..", "game_profiles", "synthetic.json"),
		channels: gripChannels | triggerChannels, triggerPath: "auto", noVoice: true, live: true, log: io.Discard}
}

func TestMissingVoiceRuntime(t *testing.T) {
	t.Setenv("ONNXRUNTIME_LIB", filepath.Join(t.TempDir(), "missing.so"))
	loader := testLoader(t)
	loader.noVoice = false
	var log bytes.Buffer
	loader.log = &log
	settings, err := loader.load()
	if err != nil {
		t.Fatal(err)
	}
	if settings.filter != nil || settings.mix == nil || !bytes.Contains(log.Bytes(), []byte("Continuing without voice filtering.")) {
		t.Fatalf("expected unfiltered motor mix and a warning, got %q", log.String())
	}
	loader.voicePath = filepath.Join(t.TempDir(), "voice.json")
	writeGameFile(t, loader.voicePath, xhaptics.VoiceProfile{Enabled: true,
		Grip: xhaptics.VoicePath{Enabled: true, ConfirmWindows: 1, PVoiceFull: 1}})
	if _, err := loader.load(); err == nil {
		t.Fatal("explicit voice filter succeeded with no runtime")
	}
}

func TestWatchProfileAndDependencies(t *testing.T) {
	loader := testLoader(t)
	var log bytes.Buffer
	loader.log = &log
	initial, err := loader.load()
	if err != nil {
		t.Fatal(err)
	}
	if initial.files.changed() || len(initial.files) != 5 {
		t.Fatal("incorrect initial file set")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	ticks := make(chan time.Time)
	updates := make(chan *gameSettings)
	go loader.watch(ctx, initial.files, ticks, updates)
	poll := func() {
		t.Helper()
		select {
		case ticks <- time.Now():
		case <-ctx.Done():
			t.Fatal("watcher stopped responding")
		}
	}
	receive := func() *gameSettings {
		t.Helper()
		s := <-updates
		if s == nil {
			t.Fatal("no update")
		}
		return s
	}
	original, err := os.ReadFile(loader.path)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(loader.path, []byte("{"), 0600); err != nil {
		t.Fatal(err)
	}
	poll()
	poll()
	// Each unbuffered tick waits for the previous poll to complete.
	poll()
	select {
	case <-updates:
		t.Fatal("published partial JSON")
	default:
	}
	newPath := loader.path + ".new"
	if err = os.WriteFile(newPath, bytes.ReplaceAll(original, []byte("fusion_dsp/slow"), []byte("fusion_dsp/fast")), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.Rename(newPath, loader.path); err != nil {
		t.Fatal(err)
	}
	poll()
	next := receive()
	if len(next.files) != 4 || next.files.changed() {
		t.Fatal("stale dependencies after atomic rename")
	}
	preset := filepath.Join(filepath.Dir(loader.path), "..", "dsp_profiles", "fusion_dsp", "fast.json")
	c := testFusionConfig()
	c.WindowDelayMs = 15
	writeGameFile(t, preset, c)
	poll()
	if s := receive(); s.files.changed() || s.files[preset] == next.files[preset] {
		t.Fatal("preset edit missed")
	}
	cancel()
	if _, ok := <-updates; ok {
		t.Fatal("unexpected pending update")
	}
	if bytes.Count(log.Bytes(), []byte("Reload failed")) != 1 {
		t.Fatalf("error logging: %s", log.String())
	}
}

type editOnPacket struct {
	bytes.Buffer
	updates chan *gameSettings
	next    *gameSettings
}

func (w *editOnPacket) Write(p []byte) (int, error) {
	if w.Len() == 0 {
		w.updates <- w.next
	}
	return w.Buffer.Write(p)
}

func TestReloadOnWholePacketBoundary(t *testing.T) {
	loader := testLoader(t)
	old, err := loader.load()
	if err != nil {
		t.Fatal(err)
	}
	next, err := loader.load()
	if err != nil {
		t.Fatal(err)
	}
	updates := make(chan *gameSettings, 1)
	g := &liveGrip{updates: updates}
	preview := old.preview
	if err = old.apply(g, preview); err != nil {
		t.Fatal(err)
	}
	controls := new(liveControls)
	controls.latest.Store(&controlState{right: 255, held: true})
	preview.controls = controls
	q := make(chan audioHop, 6)
	now := time.Now()
	for i := range uint64(6) {
		q <- audioHop{seq: i, received: now}
	}
	close(q)
	out := &editOnPacket{updates: updates, next: next}
	stats, err := processHops(g, q, out, preview)
	if err != nil || stats.ticks != 64 || stats.resets != 0 || out.Len() != 8*101 || g.fusion != next.mix || g.trigger != next.trigger || preview.router != next.preview.router || preview.controls != controls {
		t.Fatalf("profile handoff: %v %v, bytes=%d", stats, err, out.Len())
	}
	for i := range 8 {
		packet := out.Bytes()[101*i:]
		if string(packet[:4]) != "XH01" || packet[4] != byte(gripChannels|xhaptics.RightTrigger) {
			t.Fatalf("packet %d: %x", i, packet[:5])
		}
	}
}
