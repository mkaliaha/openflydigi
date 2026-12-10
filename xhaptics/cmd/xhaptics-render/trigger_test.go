// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func TestLoadTrigger(t *testing.T) {
	dir := t.TempDir()
	preset, game := filepath.Join(dir, "preset.json"), filepath.Join(dir, "game.json")
	data, err := json.Marshal(testProfile())
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(preset, data, 0600); err != nil {
		t.Fatal(err)
	}
	const mix = `{"trigger":{"mix":{"trigger":{"enabled":true,"gain":0.5},
 "fusion":{"enabled":true,"gain":0.75,"leftWeight":0,"rightWeight":1},"handoverMs":70,}}}`
	for _, tc := range []struct {
		profile string
		valid   bool
	}{{mix, true}, {"{}", false}, {`{"trigger":null}`, false}} {
		if err = os.WriteFile(game, []byte(tc.profile), 0600); err != nil {
			t.Fatal(err)
		}
		tr, err := loadTrigger(preset, game)
		if (err == nil) != tc.valid {
			t.Fatalf("profile %s: %v", tc.profile, err)
		}
		if tc.valid {
			f := xhaptics.GripMotorBlock{Count: 10}
			f.Samples[0] = xhaptics.GripMotorFrame{Left: -1, Right: .5}
			if got := tr.ProcessMotor(0, &[2]xhaptics.Hop{}, f, true).Samples[0]; got != .375 {
				t.Fatalf("weighted sample %g", got)
			}
		}
	}
}

func TestRoutedLiveFusion(t *testing.T) {
	g := testFusion(t)
	p := testProfile()
	var err error
	g.trigger, err = xhaptics.NewFusionTrigger(xhaptics.TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper}, xhaptics.TriggerMix{AudioGain: 1, FusionGain: 1, LeftWeight: .25, RightWeight: .75, HandoverMs: 70})
	if err != nil {
		t.Fatal(err)
	}
	router, err := xhaptics.NewMotorRouter(xhaptics.MotorRoutingConfig{TriggerMixStartPct: 10, TriggerMixFullPct: 20, TriggerMixCurve: 1, TriggerDuckGripPct: 20}, 15)
	if err != nil {
		t.Fatal(err)
	}
	preview := &pressurePreview{router: router, pressure: new(atomic.Uint32), input: xhaptics.MotorControls{InputAvailable: true}}
	preview.pressure.Store(255)
	q := make(chan audioHop, 4)
	now := time.Now()
	report := &rumbleReport{received: now, levels: xhaptics.RumbleSnapshot{Left: 65535, Right: 32768, Fresh: true, Checksum: true}}
	// The gap drops a two-tick tail. The next 10/11/11 ticks make four packets.
	for _, n := range []uint64{0, 2, 3, 4} {
		q <- audioHop{seq: n, received: now, report: report}
	}
	close(q)
	var output bytes.Buffer
	stats, err := processHops(g, q, &output, preview)
	const size = 101
	if err != nil || stats.resets != 1 || stats.ticks != 42 || output.Len() != 5*size || stats.triggerPeak == 0 || stats.peak[0] == 0 || stats.peak[1] == 0 {
		t.Fatalf("output %d stats %v error %v", output.Len(), stats, err)
	}
	data := output.Bytes()
	if !bytes.Equal(data[:size], data[size:2*size]) {
		t.Fatal("gap retained trigger or grip history")
	}
	for len(data) > 0 {
		if string(data[:4]) != "XH01" || data[4] != 13 {
			t.Fatalf("bad packet header %x", data[:5])
		}
		for i := 5; i < size; i += 4 {
			x := math.Float32frombits(binary.LittleEndian.Uint32(data[i:]))
			if !(x >= -1 && x <= 1) {
				t.Fatalf("unbounded sample %g", x)
			}
		}
		data = data[size:]
	}
}

func TestSelectorChangesOnPacketBoundary(t *testing.T) {
	router, err := xhaptics.NewMotorRouter(xhaptics.MotorRoutingConfig{TriggerMixFullPct: 20, TriggerMixCurve: 1}, 15)
	if err != nil {
		t.Fatal(err)
	}
	p := &pressurePreview{router: router, pressure: new(atomic.Uint32), input: xhaptics.MotorControls{InputAvailable: true}}
	var packets motorPackets
	var dst bytes.Buffer
	var limiter xhaptics.DefaultGripLimiter
	var trigger xhaptics.TriggerMotorBlock
	for i := range trigger.Samples {
		trigger.Samples[i] = .5
	}
	var ticks uint64
	for i, n := range []int{10, 11, 11} {
		p.pressure.Store([]uint32{255, 255 << 8, 0xffff}[i])
		frames := make([]xhaptics.GripMotorFrame, n)
		out := shape(&limiter, p, true, frames, ticks, &trigger)
		for _, f := range out[:n] {
			if err := packets.push(&dst, f); err != nil {
				t.Fatal(err)
			}
		}
		ticks += uint64(n)
	}
	for i, want := range []byte{13, 13, 14, 15} {
		if got := dst.Bytes()[i*101+4]; got != want {
			t.Fatalf("packet %d: mask %d want %d", i, got, want)
		}
	}
}

func TestAutomaticTriggerPresetAndNoGrips(t *testing.T) {
	dir := t.TempDir()
	game := filepath.Join(dir, "game_profiles", "default.json")
	preset := filepath.Join(dir, "dsp_profiles", "trigger_dsp", "test.json")
	for _, path := range []string{game, preset} {
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			t.Fatal(err)
		}
	}
	data, err := json.Marshal(testProfile())
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(preset, data, 0600); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"trigger_dsp/test", "grip_dsp/test", "trigger_dsp/../trigger_dsp/test", ""} {
		cfg := `{"runtime":{"triggerMixFullPct":20,"triggerMixCurve":1},"trigger":{"mix":{
          "trigger":{"profile":"` + name + `","enabled":true,"gain":1},
          "fusion":{"enabled":true,"gain":1,"leftWeight":0,"rightWeight":1},"handoverMs":70}}}`
		if err = os.WriteFile(game, []byte(cfg), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err = loadTrigger("auto", game); (err == nil) != (name == "trigger_dsp/test") {
			t.Fatalf("preset %q: %v", name, err)
		}
	}
	p, err := loadPressurePreview(game, 255, 255, triggerChannels)
	if err != nil {
		t.Fatal(err)
	}
	p.input.NowMs, p.input.LastActivityMs = 1, 1
	frame := p.router.Route(.5, xhaptics.GripMotorFrame{Left: 1, Right: 1}, p.input)
	if frame.Enabled != xhaptics.LeftTrigger|xhaptics.RightTrigger || frame.Grips != (xhaptics.GripMotorFrame{}) {
		t.Fatal(frame)
	}
}
