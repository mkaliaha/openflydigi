// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"io"
	"math"
	"os"
	"testing"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func TestPublishedGameReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_GAME_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-game with the extracted engine and game config")
	}
	var fixture struct {
		Profile, DSP string
		Settings     []string
		Rows         []struct {
			Input           [2]xhaptics.Hop
			Levels          [2]uint16
			Fresh, Checksum bool
			Pressure        [2]uint8
			Output          [][4]float64
		}
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	loader := gameLoader{path: fixture.Profile, dir: fixture.DSP, settings: fixture.Settings, triggerPath: "auto",
		channels: gripChannels | triggerChannels, noVoice: true, log: io.Discard}
	game, err := loader.load()
	if err != nil {
		t.Fatal(err)
	}
	var player liveGrip
	if err := game.apply(&player, game.preview); err != nil {
		t.Fatal(err)
	}
	var ticks uint64
	var limiter xhaptics.DefaultGripLimiter
	var worst, peak [3]float64
	for n, row := range fixture.Rows {
		report := xhaptics.RumbleSnapshot{Left: row.Levels[0], Right: row.Levels[1], Fresh: row.Fresh, Checksum: row.Checksum}
		grips, trigger, active := player.process(uint64(n), &row.Input, report, xhaptics.VoiceGains{Grip: 1, Trigger: 1})
		if len(row.Output) != grips.Count || grips.Count != trigger.Count {
			t.Fatalf("hop %d: Windows %d ticks, Go grips %d triggers %d", n, len(row.Output), grips.Count, trigger.Count)
		}
		controls := &game.preview.input
		controls.LeftPressure, controls.RightPressure, controls.FusionActive = row.Pressure[0], row.Pressure[1], active
		got := shape(&limiter, game.preview, grips.Valid, grips.Samples[:grips.Count], ticks, &trigger)
		for j, want := range row.Output {
			if float64(got[j].Enabled) != want[3] {
				t.Fatalf("tick %d: Go mask %d, Windows %g", ticks, got[j].Enabled, want[3])
			}
			for ch, v := range [...]float32{got[j].Trigger, got[j].Grips.Left, got[j].Grips.Right} {
				delta := math.Abs(float64(v) - want[ch])
				if !(delta < 3e-5) {
					t.Fatalf("tick %d channel %d: Go %g Windows %g (error %.8g)", ticks, ch, v, want[ch], delta)
				}
				worst[ch] = max(worst[ch], delta)
				peak[ch] = max(peak[ch], math.Abs(want[ch]))
			}
			ticks++
		}
	}
	if min(peak[0], peak[1], peak[2]) == 0 {
		t.Fatalf("missing motor signal: %v", peak)
	}
	t.Logf("%d ticks, max absolute error [trigger left grip right grip] %.8g, peak %g", ticks, worst, peak)
}
