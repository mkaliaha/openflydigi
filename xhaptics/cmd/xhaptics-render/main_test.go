// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/binary"
	"math"
	"os"
	"path/filepath"
	"testing"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func TestPressurePreviewLoadsGameRuntime(t *testing.T) {
	path := filepath.Join(t.TempDir(), "game.json")
	// Shipped debug presets can contain trailing commas. A quoted comma and
	// brace in a description must survive normalization.
	const profile = `{"description":"escaped \" pressure,}", "runtime":{
		"triggerMixStartPct":10, "triggerMixFullPct":20, "triggerMixCurve":1,
		"triggerDuckGripPct":60, "gripActiveHoldSec":900, "fusionReleaseMs":100,
	},}`
	clean := trimProfileCommas([]byte(profile))
	if !bytes.Contains(clean, []byte(`pressure,}`)) {
		t.Fatal("quoted description changed")
	}
	if err := os.WriteFile(path, []byte(profile), 0600); err != nil {
		t.Fatal(err)
	}
	for _, step := range []struct {
		r    int
		gain float32
	}{{25, 1}, {26, 0.4}, {255, 0.4}} {
		p, err := loadPressurePreview(path, 0, step.r)
		if err != nil {
			t.Fatal(err)
		}
		p.input.NowMs, p.input.LastActivityMs = 1, 1
		got := p.router.Route(0, xhaptics.GripMotorFrame{Left: 1}, p.input)
		if math.Abs(float64(got.Grips.Left-step.gain)) > 1e-6 {
			t.Errorf("pressure %d: gain %g, want %g", step.r, got.Grips.Left, step.gain)
		}
	}
	for _, invalid := range []int{-1, 256} {
		if _, err := loadPressurePreview(path, invalid, 0); err == nil {
			t.Fatalf("accepted left pressure %d", invalid)
		}
	}
	if _, err := loadPressurePreview("", 0, 1); err == nil {
		t.Fatal("accepted pressure without routing settings")
	}
}

func TestRenderFiniteClip(t *testing.T) {
	band := xhaptics.MapperBand{LowHz: 500, HighHz: 3000, CarrierHz: 80, ThresholdDb: -60, AttackMs: 1, ReleaseMs: 10}
	grip, err := xhaptics.NewStereoGrip(xhaptics.GripProfile{
		HPSS: xhaptics.HPSSConfig{
			AnalysisHighHz: 6000, HarmonicWindowMs: 20, PercussiveSpanHz: 300, MaskPower: 1, MaskFloor: 1,
			PeakClipRatioDb: 40, PeakClipHighHz: 6000, OccupancyBandCount: 2, OccupancyThreshold: 0.5,
			OccupancyNarrowGain: 1, FluxHighHz: 6000, OnsetThreshold: 2, EnhanceDecayMs: 10,
		},
		Mapper: xhaptics.MapperConfig{Bands: []xhaptics.MapperBand{band, band, band}},
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, audioFrames := range []int{0, 1, 15, 16, 511, 512, 513, 1024, 1535, 1536} {
		grip.Reset()
		pcm := make([]byte, audioFrames*4)
		for i := range audioFrames {
			// A bipolar square wave on the left and silence on the right.
			v := int16(18000)
			if i%32 >= 16 {
				v = -v
			}
			binary.LittleEndian.PutUint16(pcm[4*i:], uint16(v))
		}
		var out bytes.Buffer
		if err := render(grip, bytes.NewReader(pcm), &out, nil); err != nil {
			t.Fatal(err)
		}
		wantFrames := 0
		if audioFrames > 0 {
			wantFrames = (audioFrames + 512) / 48
		}
		if out.Len() != wantFrames*8 {
			t.Fatalf("%d input frames: got %d bytes, want %d", audioFrames, out.Len(), wantFrames*8)
		}
		var peak float32
		for i := range wantFrames {
			left := math.Float32frombits(binary.LittleEndian.Uint32(out.Bytes()[i*8:]))
			right := math.Float32frombits(binary.LittleEndian.Uint32(out.Bytes()[i*8+4:]))
			if right != 0 || !(left >= -1 && left <= 1) || (i < 10 && left != 0) {
				t.Fatalf("%d input frames, motor frame %d: unexpected grips %g %g", audioFrames, i, left, right)
			}
			peak = max(peak, left, -left)
		}
		if audioFrames >= 511 && peak < 0.1 {
			t.Fatalf("%d input frames: missing left grip output (peak %g)", audioFrames, peak)
		}
	}
	for trailingBytes := 1; trailingBytes <= 3; trailingBytes++ {
		grip.Reset()
		if err := render(grip, bytes.NewReader(make([]byte, 2048+trailingBytes)), new(bytes.Buffer), nil); err == nil {
			t.Errorf("accepted %d trailing PCM bytes", trailingBytes)
		}
	}
}
