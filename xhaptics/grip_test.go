// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"math"
	"math/rand"
	"testing"
)

func testGripProfile() GripProfile {
	return GripProfile{HPSS: testHPSSConfig(), Mapper: MapperConfig{
		PhaseOffsetRDeg: 180,
		Bands: []MapperBand{
			{LowHz: 1000, HighHz: 3000, CarrierHz: 60, GainDb: 6, ThresholdDb: -32, AttackMs: 1, ReleaseMs: 20},
			{LowHz: 3000, HighHz: 6000, CarrierHz: 90, GainDb: 8, ThresholdDb: -35, AttackMs: 1, ReleaseMs: 10},
			{LowHz: 6000, HighHz: 12000, CarrierHz: 170, GainDb: 10, ThresholdDb: -35, AttackMs: 1, ReleaseMs: 5},
		},
	}}
}

func TestGripRouting(t *testing.T) {
	g, err := NewStereoGrip(testGripProfile())
	if err != nil {
		t.Fatal(err)
	}
	rng := rand.New(rand.NewSource(42))
	var input, output [2]Hop
	for i := range input[0] {
		input[0][i] = rng.Float64() - 0.5
	}
	for _, test := range []struct {
		name       string
		rightScale float64
	}{{"left only", 0}, {"identical", 1}, {"opposite polarity", -1}} {
		t.Run(test.name, func(t *testing.T) {
			g.Reset()
			for i := range input[1] {
				input[1][i] = test.rightScale * input[0][i]
			}
			for seq := range uint64(4) {
				g.Process(seq, &input, &output)
			}
			var peak float64
			for i, left := range output[0] {
				peak = max(peak, math.Abs(left))
				// Rectification removes input polarity. The programmed right carrier is 180 degrees out of phase.
				if d := math.Abs(output[1][i] + math.Abs(test.rightScale)*left); !(d < 2e-6) {
					t.Fatalf("sample %d: unexpected right output %g (left %g)", i, output[1][i], left)
				}
			}
			if peak < 0.1 {
				t.Fatalf("expected a left carrier, peak %g", peak)
			}
			g.Process(10, &input, &output)
			if output != ([2]Hop{}) {
				t.Fatal("sequence gap left stale carrier or filter state")
			}
		})
	}
}

func TestGripMotorClock(t *testing.T) {
	// Compare against the public full-rate API with a different signal on each
	// side. Expected indices are zero-based, so 47 completes the first group.
	newGrip := func() *StereoGrip {
		g, err := NewStereoGrip(testGripProfile())
		if err != nil {
			t.Fatal(err)
		}
		return g
	}
	full, motor := newGrip(), newGrip()
	rng := rand.New(rand.NewSource(48))
	var in, carriers [2]Hop
	for _, step := range []struct {
		seq                        uint64
		first, count               int
		valid, fullRateOnly, reset bool
	}{
		{seq: 20, first: 47, count: 10},
		{seq: 21, first: 15, count: 11, valid: true},
		{seq: 22, first: 31, count: 11, valid: true},
		{seq: 23, fullRateOnly: true},
		{seq: 24, first: 15, count: 11, valid: true},
		{seq: 26, first: 47, count: 10}, // gap with 16 frames carried
		{seq: 26, first: 47, count: 10}, // duplicate with 32 frames carried
		{seq: 27, first: 15, count: 11, valid: true},
		{seq: 28, first: 47, count: 10, reset: true},
		{seq: 29, first: 15, count: 11, valid: true},
	} {
		if step.reset {
			full.Reset()
			motor.Reset()
		}
		for i := range in[0] {
			in[0][i], in[1][i] = rng.Float64()-0.5, rng.Float64()-0.5
		}
		full.Process(step.seq, &in, &carriers)
		if step.fullRateOnly {
			var other [2]Hop
			motor.Process(step.seq, &in, &other)
			if other != carriers {
				t.Fatalf("hop %d: switching output rate changed the carriers", step.seq)
			}
			continue
		}
		got := motor.ProcessMotor(step.seq, &in)
		var wantSeq uint64
		if step.valid {
			wantSeq = step.seq - 1
		}
		if got.Count != step.count || got.Valid != step.valid || got.SourceSeq != wantSeq {
			t.Fatalf("hop %d: motor (count, valid, source) = (%d, %v, %d), want (%d, %v, %d)", step.seq, got.Count, got.Valid, got.SourceSeq, step.count, step.valid, wantSeq)
		}
		for i, frame := range got.Samples[:got.Count] {
			index := step.first + 48*i
			want := GripMotorFrame{float32(carriers[0][index]), float32(carriers[1][index])}
			if frame != want {
				t.Fatalf("hop %d frame %d: got %v, want carrier[%d] = %v", step.seq, i, frame, index, want)
			}
		}
	}
}

func BenchmarkStereoGrip(b *testing.B) {
	var clips [32][2]Hop
	rng := rand.New(rand.NewSource(50212))
	for j := range clips {
		for side := range clips[j] {
			for i := range clips[j][side] {
				clips[j][side][i] = 0.3*math.Sin(float64(j*HopSize+i)/7) + 0.4*(rng.Float64()-0.5)
			}
		}
	}
	for _, rate := range []string{"48kHz", "1kHzLimited", "1kHzLimitedAutoGain"} {
		b.Run(rate, func(b *testing.B) {
			profile := testGripProfile()
			if rate == "1kHzLimitedAutoGain" {
				cfg := responsiveConfig()
				profile.AutoGain = &cfg
			}
			g, err := NewStereoGrip(profile)
			if err != nil {
				b.Fatal(err)
			}
			var out [2]Hop
			var limiter DefaultGripLimiter
			var seq uint64
			run := func() {
				input := &clips[seq%uint64(len(clips))]
				if rate != "48kHz" {
					block := g.ProcessMotor(seq, input)
					limiter.Apply(block.Samples[:block.Count])
				} else {
					g.Process(seq, input, &out)
				}
				seq++
			}
			for range 64 {
				run()
			}
			b.ReportAllocs()
			for b.Loop() {
				run()
			}
		})
	}
}

// A tone centered in the middle input band drives its carrier once the
// envelope settles. Project one second of output onto each configured carrier.
func TestMapperCarrierFrequency(t *testing.T) {
	profile := testGripProfile().Mapper
	profile.PhaseOffsetRDeg = 90
	m, err := NewMapper(profile)
	if err != nil {
		t.Fatal(err)
	}
	var input, left, right Hop
	var sinSum, cosSum [3]float64
	var rightCos float64
	for start := 0; start < SampleRate+HopSize*10; start += HopSize {
		for i := range input {
			input[i] = 0.5 * math.Sin(2*math.Pi*4500*float64(start+i)/SampleRate)
		}
		m.Process(&input, &left, &right)
		for i, l := range left {
			sample := start + i
			if sample < HopSize*10 || sample >= HopSize*10+SampleRate {
				continue
			}
			for k, band := range profile.Bands {
				angle := 2 * math.Pi * band.CarrierHz * float64(sample+1) / SampleRate
				sinSum[k] += l * math.Sin(angle)
				cosSum[k] += l * math.Cos(angle)
				if k == 1 {
					rightCos += right[i] * math.Cos(angle)
				}
			}
		}
	}
	var amplitudes [3]float64
	for i := range amplitudes {
		amplitudes[i] = 2 * math.Hypot(sinSum[i], cosSum[i]) / SampleRate
	}
	if amplitudes[1] < 0.5 || max(amplitudes[0], amplitudes[2])*10 > amplitudes[1] {
		t.Fatalf("unexpected carrier amplitudes %v", amplitudes)
	}
	if math.Abs(2*rightCos/SampleRate-amplitudes[1]) > 0.005 {
		t.Fatal("right carrier did not lead by a quarter cycle")
	}
}
