// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"encoding/json"
	"math"
	"os"
	"testing"
)

func TestPressureChangesAtReportBoundary(t *testing.T) {
	config := MotorRoutingConfig{TriggerMixStartPct: 10, TriggerMixFullPct: 20, TriggerMixCurve: 1, TriggerDuckGripPct: 20}
	router, err := NewMotorRouter(config, LeftTrigger|RightTrigger|LeftGrip|RightGrip)
	if err != nil {
		t.Fatal(err)
	}
	input := MotorControls{InputAvailable: true, NowMs: 1, LastActivityMs: 1, LeftPressure: 25}
	grips := GripMotorFrame{Left: 1, Right: -1}
	for tick := range 24 {
		// Pressure changes immediately after the first sample in each report.
		if tick == 1 {
			input.RightPressure = 255
		}
		if tick == 9 {
			input.RightPressure = 0
		}
		got := router.Route(1, grips, input)
		want := RoutedMotorFrame{Grips: grips, Enabled: LeftGrip | RightGrip}
		switch {
		case tick >= 16:
			want.Trigger = float32(23-tick) / 8
		case tick >= 8:
			want.Trigger = float32(tick-7) / 8
			want.Enabled |= RightTrigger
			want.Grips = GripMotorFrame{Left: float32(80) * float32(0.01), Right: -float32(80) * float32(0.01)}
		}
		if got != want {
			t.Fatalf("tick %d: got %+v, want %+v", tick, got, want)
		}
	}
}

func TestMixGripSources(t *testing.T) {
	h := GripMotorBlock{SourceSeq: 11, Count: 2}
	h.Samples[0], h.Samples[1] = GripMotorFrame{2, -2}, GripMotorFrame{3, -1}
	f := GripMotorBlock{SourceSeq: 12, Count: 1}
	f.Samples[0] = GripMotorFrame{-1, 1}
	out := MixGripSources(h, f, 1, 0.5)
	if out.Count != 2 || !out.Valid || out.SourceSeq != 12 || out.Samples[0] != (GripMotorFrame{1.5, -1.5}) || out.Samples[1] != h.Samples[1] {
		t.Fatalf("unexpected mix %+v", out)
	}
}

func TestFlydigiRoutingReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_ROUTING_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft --routing with the extracted engine")
	}
	var cases []struct {
		Name                 string
		Config               MotorRoutingConfig
		Channels             MotorChannels
		HPSSGain, FusionGain float32
		Curve                []float32
		Rows                 []struct {
			HPSS, Fusion, Mixed        [][2]float32
			Trigger                    []float32
			Valid, Reset, MixValid     bool
			HPSSValid, FusionValid     bool
			HPSSSeq, FusionSeq, MixSeq uint64
			Controls                   MotorControls
			Routed                     []RoutedMotorFrame
		}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	block := func(seq uint64, valid bool, samples [][2]float32) GripMotorBlock {
		b := GripMotorBlock{SourceSeq: seq, Valid: valid, Count: len(samples)}
		for i, s := range samples {
			b.Samples[i] = GripMotorFrame{s[0], s[1]}
		}
		return b
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			router, err := NewMotorRouter(c.Config, c.Channels)
			if err != nil {
				t.Fatal(err)
			}
			if len(c.Curve) != 256 {
				t.Fatal("incomplete trigger pressure reference")
			}
			for i, want := range c.Curve {
				got := router.config.pressure(uint8(i))
				if d := math.Abs(float64(got - want)); !(d <= 1e-7) {
					t.Fatalf("pressure %d: gain %g, want %g", i, got, want)
				}
			}
			var limiter DefaultGripLimiter
			var worst float64
			var ticks int
			for i, row := range c.Rows {
				if row.Reset {
					router.Reset()
					limiter.Reset()
				}
				hpss := block(row.HPSSSeq, row.HPSSValid, row.HPSS)
				fusion := block(row.FusionSeq, row.FusionValid, row.Fusion)
				mixed := MixGripSources(hpss, fusion, c.HPSSGain, c.FusionGain)
				if mixed.Count != len(row.Mixed) || mixed.Valid != row.MixValid || mixed.SourceSeq != row.MixSeq {
					t.Fatalf("block %d: incorrect mixer header %+v", i, mixed)
				}
				frames := mixed.Samples[:mixed.Count]
				for j, want := range row.Mixed {
					if frames[j] != (GripMotorFrame{want[0], want[1]}) {
						t.Fatalf("block %d tick %d: mix %v, want %v", i, j, frames[j], want)
					}
				}
				limiter.Apply(frames)
				if !row.Valid {
					if len(row.Routed) != 0 {
						t.Fatal("reference routed an invalid clock block")
					}
					continue
				}
				if len(row.Routed) != len(row.Trigger) {
					t.Fatalf("block %d: reference duration differs from trigger clock", i)
				}
				for j, want := range row.Routed {
					var grips GripMotorFrame
					if j < len(frames) {
						grips = frames[j]
					}
					got := router.Route(row.Trigger[j], grips, row.Controls)
					d := max(math.Abs(float64(got.Trigger-want.Trigger)), math.Abs(float64(got.Grips.Left-want.Grips.Left)), math.Abs(float64(got.Grips.Right-want.Grips.Right)))
					if got.Enabled != want.Enabled || !(d <= 2e-6) {
						t.Fatalf("block %d tick %d: got %+v, want %+v", i, j, got, want)
					}
					worst = max(worst, d)
					ticks++
				}
			}
			t.Logf("%d mixed blocks, %d routed ticks, max sample error %.8g", len(c.Rows), ticks, worst)
		})
	}
}
