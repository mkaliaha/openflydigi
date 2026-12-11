// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"encoding/hex"
	"encoding/json"
	"math"
	"os"
	"testing"
)

func TestFlydigiFusionReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_FUSION_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft --fusion with the extracted engine")
	}
	var fixture struct {
		Profile FusionConfig
		Grip    GripProfile
		Reports []struct {
			Report          string
			Age             int64
			Fresh, Checksum bool
			Levels          [2]uint16
		}
		Rows []struct {
			Input, Carriers, Windows [2]Hop
			Levels                   [2]uint16
			Fresh, Checksum, Active  bool
			Trigger                  []float32
			Mixed, Combined          [][2]float32
		}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &fixture); err != nil {
		t.Fatal(err)
	}
	if len(fixture.Rows) == 0 {
		t.Fatal("empty Fusion reference")
	}
	f, err := NewFusion(fixture.Profile)
	if err != nil {
		t.Fatal(err)
	}
	h, err := NewFusionHandover(20, 70)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range fixture.Reports {
		data, err := hex.DecodeString(tc.Report)
		if err != nil {
			t.Fatal(err)
		}
		got, ok := DecodeRumble(data, tc.Age)
		if !ok || got != (RumbleSnapshot{tc.Levels[0], tc.Levels[1], tc.Fresh, tc.Checksum}) {
			t.Fatalf("snapshot for %s age %d: %+v", tc.Report, tc.Age, got)
		}
	}
	combined, err := NewFusionGrip(fixture.Grip, fixture.Profile, 0.3, 0.8, 70)
	if err != nil {
		t.Fatal(err)
	}
	var windowErr, carrierErr, mixErr, combinedErr float64
	var heardHPSS bool
	var ticks int
	for n, row := range fixture.Rows {
		var carriers, windows [2]Hop
		report := RumbleSnapshot{row.Levels[0], row.Levels[1], row.Fresh, row.Checksum}
		block, active := f.process(uint64(n), &row.Input, report, &carriers, &windows)
		if block.Count != len(row.Mixed) || block.Count != len(row.Trigger) || active != row.Active || !block.Valid || block.SourceSeq != uint64(n) {
			t.Fatalf("hop %d: unexpected block %+v active %t, want %d ticks active %t", n, block, active, len(row.Mixed), row.Active)
		}
		for side := range carriers {
			for i, v := range carriers[side] {
				windowErr = max(windowErr, math.Abs(windows[side][i]-row.Windows[side][i]))
				carrierErr = max(carrierErr, math.Abs(v-row.Carriers[side][i]))
				if !(windowErr < 1e-6 && carrierErr < 1e-5) {
					t.Fatalf("hop %d side %d sample %d: window %g want %g, carrier %g want %g", n, side, i, windows[side][i], row.Windows[side][i], v, row.Carriers[side][i])
				}
			}
		}
		audio := GripMotorBlock{Count: block.Count, Valid: true}
		trigger := make([]float32, block.Count)
		for i := range trigger {
			trigger[i] = 0.25
			audio.Samples[i] = GripMotorFrame{0.5, -0.5}
		}
		h.Apply(trigger, &audio, active, active)
		mixed := MixGripSources(audio, block, 0.3, 0.8)
		both, on := combined.ProcessMotor(uint64(n), &row.Input, report)
		if on != active || both.Count != len(row.Combined) || both.Count != block.Count {
			t.Fatalf("hop %d: combined renderer timing mismatch", n)
		}
		for i, want := range row.Combined {
			got := both.Samples[i]
			combinedErr = max(combinedErr, math.Abs(float64(got.Left-want[0])), math.Abs(float64(got.Right-want[1])))
			if !(combinedErr < 1e-5) {
				t.Fatalf("combined hop %d tick %d: got %+v want %v", n, i, got, want)
			}
			if !on && (want[0] != 0 || want[1] != 0) {
				heardHPSS = true
			}
		}
		for i, want := range row.Mixed {
			got := mixed.Samples[i]
			mixErr = max(mixErr, math.Abs(float64(got.Left-want[0])), math.Abs(float64(got.Right-want[1])))
			if !(mixErr < 1e-5) || trigger[i] != row.Trigger[i] {
				t.Fatalf("hop %d tick %d: grip %+v want %v, trigger %g want %g", n, i, got, want, trigger[i], row.Trigger[i])
			}
			ticks++
		}
	}
	if !heardHPSS {
		t.Fatal("no HPSS signal outside handover")
	}
	t.Logf("%d hops, %d ticks, max window error %g, carrier error %g, mixed error %g, combined error %g", len(fixture.Rows), ticks, windowErr, carrierErr, mixErr, combinedErr)
}

func testFusionConfig() FusionConfig {
	var c FusionConfig
	c.Enabled = true
	c.OutputGainLeft, c.OutputGainRight = 1.5, 1.5
	c.MismatchRatio, c.SupplementGain = 1.2, 0.8
	c.WindowDelayMs = 20
	c.Window.AttackLeftMs, c.Window.ReleaseLeftMs = 3, 10
	c.Window.AttackRightMs, c.Window.ReleaseRightMs = 1, 5
	c.Target.Left.Gamma, c.Target.Right.Gamma = 0.5, 0.5
	c.Carriers.Left.LowHz, c.Carriers.Left.MidHz = 60, 90
	c.Carriers.Right.MidHz, c.Carriers.Right.HighHz = 80, 150
	c.Mapper.Bands = []MapperBand{
		{LowHz: 300, HighHz: 1000, ThresholdDb: -30, GainDb: 12},
		{LowHz: 1000, HighHz: 3000, ThresholdDb: -32, GainDb: 8},
		{LowHz: 3000, HighHz: 12000, ThresholdDb: -32, GainDb: 14},
	}
	return c
}

func TestRumbleReport(t *testing.T) {
	for _, prefix := range [][]byte{{0x0a}, {0x0b, 0}} {
		data := append([]byte{0, 0x5a, 0xa5, 0xfc}, prefix...)
		data = append(data, 0xff, 0x80, 0, 0, 0, 0, 0, 0)
		var sum byte
		for _, b := range data[3:] {
			sum += b
		}
		data = append(data, sum)
		for n := range len(data) {
			if _, ok := DecodeRumble(data[:n], 0); ok {
				t.Fatalf("accepted truncated report at %d", n)
			}
		}
		for _, age := range []int64{-1, 0, 250000, 250001} {
			got, ok := DecodeRumble(data, age)
			fresh := age >= 0 && age <= 250000
			if !ok || got != (RumbleSnapshot{65535, 32896, fresh, fresh}) {
				t.Fatalf("age %d: %+v", age, got)
			}
		}
		data[len(data)-1] ^= 1
		if got, ok := DecodeRumble(data, 0); !ok || !got.Fresh || got.Checksum {
			t.Fatalf("bad checksum: %+v", got)
		}
	}
}

func TestFusionWindowAndReset(t *testing.T) {
	f, err := NewFusion(testFusionConfig())
	if err != nil {
		t.Fatal(err)
	}
	var input, carriers, windows [2]Hop
	left := RumbleSnapshot{Left: 65535, Fresh: true, Checksum: true}
	for n := range 3 {
		b, active := f.process(uint64(n), &input, left, &carriers, &windows)
		if b.Count != []int{10, 11, 11}[n] || active != (n > 0) {
			t.Fatalf("hop %d: count %d active %t", n, b.Count, active)
		}
		for i, v := range windows[0] {
			if (v > 0) != (n*HopSize+i >= 960) || windows[1][i] != 0 || carriers[1][i] != 0 {
				t.Fatalf("wrong window at hop %d frame %d", n, i)
			}
		}
		if n == 2 && carriers[0] == (Hop{}) {
			t.Fatal("no left supplement during silence")
		}
	}
	for _, seq := range []uint64{7, 8} {
		if seq == 8 {
			f.Reset()
		}
		b, active := f.ProcessMotor(seq, &input, RumbleSnapshot{})
		if active || b.Count != 10 || b.Samples != ([11]GripMotorFrame{}) {
			t.Fatalf("stale rumble after gap/reset: %+v", b)
		}
	}
}

func TestFusionHandover(t *testing.T) {
	h, err := NewFusionHandover(2, 3)
	if err != nil {
		t.Fatal(err)
	}
	for step := range 3 {
		trigger := []float32{1, 1, 1, 1}
		audio := GripMotorBlock{Count: 4}
		for i := range trigger {
			audio.Samples[i] = GripMotorFrame{1, 1}
		}
		h.Apply(trigger, &audio, step == 0, step == 1)
		for i, v := range trigger {
			if (v == 0) != (step == 0 || step == 1 && i < 2) || (audio.Samples[i] == (GripMotorFrame{})) != (step == 1 || step == 2 && i < 3) {
				t.Fatalf("step %d tick %d: %v %+v", step, i, trigger, audio)
			}
		}
	}
}

func TestFusionSharedGain(t *testing.T) {
	cfg := testFusionConfig()
	profile := testGripProfile()
	gain := responsiveConfig()
	profile.AutoGain = &gain
	both, err := NewFusionGrip(profile, cfg, 0.3, 0.8, 70)
	if err != nil {
		t.Fatal(err)
	}
	audio, err := NewStereoGrip(profile)
	if err != nil {
		t.Fatal(err)
	}
	fusion, err := NewFusion(cfg)
	if err != nil {
		t.Fatal(err)
	}
	ramp, err := newAutoGain(gain)
	if err != nil {
		t.Fatal(err)
	}
	newTrigger := func() *FusionTrigger {
		tr, err := NewFusionTrigger(TriggerProfile{HPSS: profile.HPSS, Mapper: profile.Mapper},
			TriggerMix{AudioGain: 0.5, FusionGain: 0.8, LeftWeight: 0.2, RightWeight: 0.8, HandoverMs: 70})
		if err != nil {
			t.Fatal(err)
		}
		return tr
	}
	trigger, reference := newTrigger(), newTrigger()
	var input, normalized [2]Hop
	for run := range 2 {
		both.Reset()
		trigger.Reset()
		reference.Reset()
		audio.Reset()
		fusion.Reset()
		ramp.reset()
		for n := range uint64(12) {
			amplitude := 0.03
			if n == 2 {
				amplitude = 0.9 // force a gain change before rumble handover
			}
			for i := range input[0] {
				input[0][i] = amplitude * math.Sin(2*math.Pi*1800*float64(i)/SampleRate)
				input[1][i] = input[0][i] * 0.5
			}
			r := RumbleSnapshot{65535, 32768, n >= 6, true}
			got, routed, on := both.ProcessMotors(n, &input, r, trigger)
			frame := ramp.process(n, &input, &normalized, nil)
			mono := stereoMono(&input)
			level := float32(math.Pow(10, float64(frame.end/20)))
			for j := range mono {
				mono[j] = float64(float32(mono[j]) * level)
			}
			f, active := fusion.ProcessMotor(n, &normalized, r)
			if routed != reference.processMotor(n, &mono, f, active, 1) {
				t.Fatalf("run %d hop %d: shared trigger gain mismatch", run, n)
			}
			a := audio.ProcessMotorWithGain(n, &input, float32(math.Pow(10, 3.0/20)))
			if active {
				clear(a.Samples[:])
			}
			if on != active || got != MixGripSources(a, f, 0.3, 0.8) {
				t.Fatalf("run %d hop %d: shared stereo gain mismatch", run, n)
			}
		}
	}
}

func TestFusionInvalidConfig(t *testing.T) {
	for _, edit := range []func(*FusionConfig){
		func(c *FusionConfig) { c.WindowDelayMs = -1 },
		func(c *FusionConfig) { c.Window.AttackLeftMs = 0 },
		func(c *FusionConfig) { c.OutputGainRight = float32(math.NaN()) },
		func(c *FusionConfig) { c.Carriers.Right.HighHz = 500 },
		func(c *FusionConfig) { c.Mapper.Bands[1].HighHz = 0 },
		func(c *FusionConfig) { c.Mapper.Bands = nil },
	} {
		c := testFusionConfig()
		edit(&c)
		if _, err := NewFusion(c); err == nil {
			t.Errorf("accepted invalid config %+v", c)
		}
	}
}

func BenchmarkFusionGrip(b *testing.B) {
	g, err := NewFusionGrip(testGripProfile(), testFusionConfig(), 0.3, 0.8, 70)
	if err != nil {
		b.Fatal(err)
	}
	var input [2]Hop
	for i := range input[0] {
		input[0][i] = math.Sin(float64(i) / 4)
		input[1][i] = -input[0][i]
	}
	report := RumbleSnapshot{65535, 32768, true, true}
	b.ReportAllocs()
	var seq uint64
	for b.Loop() {
		g.ProcessMotor(seq, &input, report)
		seq++
	}
}

func TestTriggerOnlyFusionMatchesCombined(t *testing.T) {
	gain := responsiveConfig()
	p := testGripProfile()
	p.AutoGain = &gain
	full, err := NewFusionGrip(p, testFusionConfig(), .3, .8, 70)
	if err != nil {
		t.Fatal(err)
	}
	base, err := NewTriggerOnlyFusion(&gain, testFusionConfig())
	if err != nil {
		t.Fatal(err)
	}
	var triggers [2]*FusionTrigger
	for i := range triggers {
		triggers[i], err = NewFusionTrigger(TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper},
			TriggerMix{AudioGain: .5, FusionGain: .8, LeftWeight: .2, RightWeight: .8, HandoverMs: 70})
		if err != nil {
			t.Fatal(err)
		}
	}
	var pcm [2]Hop
	for i := range pcm[0] {
		pcm[0][i] = 0.5 * math.Sin(float64(i)/4)
	}
	for run := range 2 {
		full.Reset()
		base.Reset()
		for _, tr := range triggers {
			tr.Reset()
		}
		var audio, rumble bool
		for seq := range uint64(18) {
			report := RumbleSnapshot{Right: 65535, Fresh: seq >= 8, Checksum: true}
			_, want, _ := full.ProcessMotors(seq, &pcm, report, triggers[0])
			muted, got, active := base.ProcessMotors(seq, &pcm, report, triggers[1])
			if got != want || muted.Count != got.Count || muted.Samples != ([11]GripMotorFrame{}) || active {
				t.Fatalf("run %d hop %d: unexpected trigger-only mix", run, seq)
			}
			if got.Samples != ([11]float32{}) {
				audio = audio || seq < 8
				rumble = rumble || seq > 11
			}
		}
		if !audio || !rumble {
			t.Fatal("missing trigger output")
		}
	}
}
