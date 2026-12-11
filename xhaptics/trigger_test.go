// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"encoding/json"
	"math"
	"os"
	"testing"
)

func TestFlydigiTriggerReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_TRIGGER_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft --trigger with the extracted engine")
	}
	var fixture struct {
		Profile TriggerProfile
		Mix     TriggerMix
		Fusion  FusionConfig
		Stress  [][2]float32
		Rows    []struct {
			Input              [2]Hop
			Levels             [2]uint16
			Fresh, Checksum    bool
			Raw, Gated, Output []float32
		}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &fixture); err != nil {
		t.Fatal(err)
	}
	f, err := NewFusion(fixture.Fusion)
	if err != nil {
		t.Fatal(err)
	}
	trigger, err := NewFusionTrigger(fixture.Profile, fixture.Mix)
	if err != nil {
		t.Fatal(err)
	}
	audio, err := NewFusionTrigger(fixture.Profile, fixture.Mix)
	if err != nil {
		t.Fatal(err)
	}
	var power float32
	if len(fixture.Stress) == 0 {
		t.Fatal("empty shaper fixture")
	}
	for i, pair := range fixture.Stress {
		got := shapeTrigger(pair[0], &power)
		if !(math.Abs(float64(got-pair[1])) < 1e-6) {
			t.Fatalf("stress tick %d: shaped %g want %g", i, got, pair[1])
		}
	}
	var rawErr, outErr float64
	var ticks int
	var heardAudio, heardFusion bool
	for n, row := range fixture.Rows {
		seq := uint64(n)
		mono := stereoMono(&row.Input)
		raw := audio.processAudio(seq, &mono, 1)
		b, on := f.ProcessMotor(seq, &row.Input, RumbleSnapshot{row.Levels[0], row.Levels[1], row.Fresh, row.Checksum})
		out := trigger.ProcessMotor(seq, &row.Input, b, on)
		if out.Count != len(row.Output) || raw.Count != len(row.Raw) || out.Count != len(row.Gated) || out.Count != raw.Count || !out.Valid || out.SourceSeq != seq {
			t.Fatalf("hop %d: unexpected metadata %+v", n, out)
		}
		gated := raw
		audio.handover.applyTrigger(gated.Samples[:gated.Count], on)
		for i := range out.Count {
			if !(math.Abs(float64(gated.Samples[i]-row.Gated[i])) < 5e-5) {
				t.Fatalf("handover at hop %d tick %d: %g want %g", n, i, gated.Samples[i], row.Gated[i])
			}
			rawErr = max(rawErr, math.Abs(float64(raw.Samples[i]-row.Raw[i])))
			outErr = max(outErr, math.Abs(float64(out.Samples[i]-row.Output[i])))
			if !(rawErr < 5e-5 && outErr < 3e-5) {
				t.Fatalf("hop %d tick %d: raw %g want %g, shaped %g want %g", n, i, raw.Samples[i], row.Raw[i], out.Samples[i], row.Output[i])
			}
			if row.Output[i] != 0 {
				heardFusion = heardFusion || on
				heardAudio = heardAudio || !on
			}
			ticks++
		}
	}
	if !heardAudio || !heardFusion {
		t.Fatal("missing trigger source coverage")
	}
	t.Logf("%d ticks, max absolute error: raw %.8g, shaped %.8g", ticks, rawErr, outErr)
}

func TestTriggerPeakClock(t *testing.T) {
	var c triggerClock
	var first, second Hop
	first[1], first[47], first[511] = -0.5, 0.5, 0.75
	second[0], second[15], second[16] = -0.75, 0.2, -1
	a, b, d := c.reduce(&first), c.reduce(&second), c.reduce(&Hop{})
	if a.Count != 10 || b.Count != 11 || d.Count != 11 || c.carry != 0 {
		t.Fatalf("clock: %d %d %d carry %d", a.Count, b.Count, d.Count, c.carry)
	}
	for _, tc := range []struct{ got, want float32 }{{a.Samples[0], -0.99763116}, {b.Samples[0], 1.4964468}, {b.Samples[1], -1.9952623}} {
		if !(math.Abs(float64(tc.got-tc.want)) < 1e-6) {
			t.Errorf("peak %g want %g", tc.got, tc.want)
		}
	}
}

func TestTriggerMixAndShape(t *testing.T) {
	mix := TriggerMix{AudioGain: 0.5, FusionGain: 0.75, LeftWeight: 0.25, RightWeight: 0.75}
	tr := FusionTrigger{mix: mix}
	audio := TriggerMotorBlock{Count: 2, SourceSeq: 6}
	audio.Samples[0], audio.Samples[1] = 0.5, -0.5
	f := GripMotorBlock{Count: 1, SourceSeq: 7}
	f.Samples[0] = GripMotorFrame{1, -1}
	got := tr.mixSources(audio, f)
	if got.SourceSeq != 7 || !got.Valid || got.Count != 2 || got.Samples[0] != -0.125 || got.Samples[1] != -0.25 {
		t.Fatal(got)
	}
	if tr.mixSources(TriggerMotorBlock{}, GripMotorBlock{}).Valid {
		t.Fatal("empty mix is valid")
	}
	var power float32
	for _, x := range []float32{0.5, -0.5, 0.2} {
		if shapeTrigger(x, &power) != x {
			t.Fatalf("changed sample below knee: %g", x)
		}
	}
	for range 32 {
		if y := shapeTrigger(-3, &power); !(y >= -0.8 && y < -0.5) {
			t.Fatalf("unexpected soft knee: %g", y)
		}
	}
	if y := shapeTrigger(0.4, &power); !(y > 0 && y < 0.4) {
		t.Fatalf("missing RMS release: %g", y)
	}
	if shapeTrigger(float32(math.NaN()), &power) != 0 {
		t.Fatal("nonfinite sample passed")
	}
}

func TestTriggerMonoAndDiscontinuity(t *testing.T) {
	p := testGripProfile()
	profile := TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper}
	mix := TriggerMix{AudioGain: 1, FusionGain: 1, LeftWeight: 1, HandoverMs: 70}
	tr, err := NewFusionTrigger(profile, mix)
	if err != nil {
		t.Fatal(err)
	}
	var input [2]Hop
	for i := range input[0] {
		input[0][i] = 0.8 * math.Sin(2*math.Pi*1800*float64(i)/SampleRate)
		input[1][i] = -input[0][i]
	}
	for n := range uint64(4) {
		if b := tr.ProcessMotor(n, &input, GripMotorBlock{}, false); b.Samples != ([11]float32{}) {
			t.Fatal("opposite stereo channels did not cancel")
		}
	}
	input[1] = input[0]
	var expected [4]TriggerMotorBlock
	for run, start := range []uint64{4, 13, 18} {
		if run != 1 {
			tr.Reset()
		}
		for i := range expected {
			b := tr.ProcessMotor(start+uint64(i), &input, GripMotorBlock{}, false)
			b.SourceSeq = 0
			if run == 0 {
				expected[i] = b
			} else if b != expected[i] {
				t.Fatalf("run %d hop %d retained state: %+v", run, i, b)
			}
		}
		if expected[0].Count != 10 || expected[0].Samples != ([11]float32{}) || expected[3].Samples == ([11]float32{}) {
			t.Fatal("unexpected startup or missing audio")
		}
		f := GripMotorBlock{Count: 11}
		for i := range f.Samples {
			f.Samples[i].Left = 4
		}
		tr.ProcessMotor(start+4, &input, f, true)
	}
}

func TestTriggerInvalidConfig(t *testing.T) {
	p := testGripProfile()
	for _, mix := range []TriggerMix{{AudioGain: -1}, {FusionGain: float32(math.Inf(1))}, {LeftWeight: -1}, {RightWeight: float32(math.NaN())}, {HandoverMs: 1001}} {
		if _, err := NewFusionTrigger(TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper}, mix); err == nil {
			t.Errorf("accepted %+v", mix)
		}
	}
}
