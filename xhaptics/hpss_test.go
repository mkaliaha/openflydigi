// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"encoding/json"
	"math"
	"math/cmplx"
	"math/rand"
	"os"
	"testing"
)

func testHPSSConfig() HPSSConfig {
	return HPSSConfig{
		AnalysisLowHz: 300, AnalysisHighHz: 12000,
		HarmonicWindowMs: 300, HarmonicPercentile: 25, HarmonicToleranceHz: 100,
		PercussiveSpanHz: 300, MaskPower: 2, MaskFloor: 0.4,
		PeakClipRatioDb: 9, PeakClipHighHz: 5000, PeakClipTransitionHz: 500,
		OccupancyBandCount: 12, OccupancyContrastDb: 5, OccupancyThreshold: 0.3, OccupancyNarrowGain: 0.5,
		FluxLowHz: 1800, FluxHighHz: 12000, FluxFloorDb: -30, AbsFloorDb: -75,
		OnsetThreshold: 2.5, EventOccupancyThreshold: 0.2, EnhanceMaxDb: 5, EnhanceDecayMs: 20, EnhanceLockoutMs: 30,
	}
}

func mustHPSS(t testing.TB, config HPSSConfig) *HPSS {
	t.Helper()
	s, err := NewHPSS(config)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func TestHPSSHistoryAndReset(t *testing.T) {
	s := mustHPSS(t, testHPSSConfig())
	var narrow, broad Spectrum
	narrow[30] = 100
	for i := range broad {
		broad[i] = complex(12, float64(i%5))
	}
	for seq := range uint64(64) {
		bins := narrow
		s.Process(seq, &bins)
		if cmplx.Abs(bins[30]) > 1e-8 {
			t.Fatalf("isolated peak survived clipping: %g", bins[30])
		}
	}
	bins := broad
	s.Process(64, &bins)
	if s.boost <= 1 {
		t.Fatal("broadband attack after a sustained tone did not trigger a boost")
	}
	for _, seq := range []uint64{70, 70, 2} {
		got, want := broad, broad
		s.Process(seq, &got)
		fresh := mustHPSS(t, testHPSSConfig())
		fresh.Process(seq, &want)
		if got != want || s.boost != fresh.boost {
			t.Fatalf("sequence %d reused stale history", seq)
		}
		if got[0] != 0 || got[512] != 0 || got[50] == 0 {
			t.Fatal("incorrect analysis passband")
		}
	}
	s.Reset()
	bins = Spectrum{}
	s.Process(3, &bins)
	if bins != (Spectrum{}) || s.boost != 1 || s.occupancyGain != 1 {
		t.Fatal("silence after reset")
	}
}

func TestHPSSInvalidProfile(t *testing.T) {
	for _, change := range []func(*HPSSConfig){
		func(c *HPSSConfig) { c.OccupancyBandCount = 65 },
		func(c *HPSSConfig) { c.HarmonicPercentile = math.NaN() },
		func(c *HPSSConfig) { c.AnalysisLowHz = c.AnalysisHighHz + 1 },
		func(c *HPSSConfig) { c.EnhanceDecayMs = 0 },
	} {
		c := testHPSSConfig()
		change(&c)
		if _, err := NewHPSS(c); err == nil {
			t.Fatal("accepted invalid profile")
		}
	}
}

func TestFlydigiProfileReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_PROFILE_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft --profiles with the extracted engine")
	}
	var ref struct {
		Profile string
		Config  HPSSConfig
		Mapper  MapperConfig
		Frames  []struct {
			Seq                          uint64
			Samples, Output, Left, Right Hop
			Motor                        struct {
				SourceSeq        uint64
				Valid            bool
				Samples, Limited [][2]float32
			}
			Bins                 [len(Spectrum{})][2]float64
			OccupancyGain, Boost float64
			Onset                bool
		}
	}
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if err := json.NewDecoder(f).Decode(&ref); err != nil {
		t.Fatal(err)
	}
	if len(ref.Frames) == 0 {
		t.Fatal("no reference frames")
	}
	s, stft := mustHPSS(t, ref.Config), NewSTFT()
	profile := GripProfile{HPSS: ref.Config, Mapper: ref.Mapper}
	grip, err := NewStereoGrip(profile)
	if err != nil {
		t.Fatal(err)
	}
	motorGrip, err := NewStereoGrip(profile)
	if err != nil {
		t.Fatal(err)
	}
	var limiter DefaultGripLimiter
	var worstMotor, worstLimited float64
	motorCount := 0
	worstBin, worstPCM, worstCarrier, peakCarrier := 0.0, 0.0, 0.0, 0.0
	onsets := 0
	var bins Spectrum
	var out Hop
	for _, frame := range ref.Frames {
		stft.Analyze(frame.Seq, &frame.Samples, &bins)
		if s.Process(frame.Seq, &bins) != frame.Onset {
			t.Fatalf("%s hop %d: unexpected onset decision", ref.Profile, frame.Seq)
		}
		if math.Abs(s.occupancyGain-frame.OccupancyGain) > 2e-6 || math.Abs(s.boost-frame.Boost) > 2e-5 {
			t.Fatalf("%s hop %d: occupancy gain %g (want %g), boost %g (want %g)", ref.Profile, frame.Seq, s.occupancyGain, frame.OccupancyGain, s.boost, frame.Boost)
		}
		if frame.Onset {
			onsets++
		}
		for i, want := range frame.Bins {
			d := cmplx.Abs(bins[i] - complex(want[0], want[1]))
			if !(d <= 0.0005) {
				t.Fatalf("%s hop %d bin %d: got %g want %v (error %g)", ref.Profile, frame.Seq, i, bins[i], want, d)
			}
			worstBin = max(worstBin, d)
		}
		stft.Synthesize(&bins, &out)
		for i, want := range frame.Output {
			d := math.Abs(out[i] - want)
			if !(d <= 1e-5) {
				t.Fatalf("%s hop %d sample %d error %g", ref.Profile, frame.Seq, i, d)
			}
			worstPCM = max(worstPCM, d)
		}
		var carriers [2]Hop
		input := [2]Hop{frame.Samples, frame.Samples}
		grip.Process(frame.Seq, &input, &carriers)
		left, right := &carriers[0], &carriers[1]
		for i := range left {
			d := max(math.Abs(left[i]-frame.Left[i]), math.Abs(right[i]-frame.Right[i]))
			if !(d <= 3e-5) {
				t.Fatalf("%s hop %d carrier sample %d: error %g, got %g want %g", ref.Profile, frame.Seq, i, d, left[i], frame.Left[i])
			}
			worstCarrier = max(worstCarrier, d)
			peakCarrier = max(peakCarrier, math.Abs(frame.Left[i]), math.Abs(frame.Right[i]))
		}
		motor := motorGrip.ProcessMotor(frame.Seq, &input)
		if motor.Count != len(frame.Motor.Samples) || motor.SourceSeq != frame.Motor.SourceSeq || motor.Valid != frame.Motor.Valid {
			t.Fatalf("%s hop %d: motor (count, seq, valid) = (%d, %d, %v), want (%d, %d, %v)", ref.Profile, frame.Seq, motor.Count, motor.SourceSeq, motor.Valid, len(frame.Motor.Samples), frame.Motor.SourceSeq, frame.Motor.Valid)
		}
		frames := motor.Samples[:motor.Count]
		worstMotor = max(worstMotor, compareMotorFrames(t, ref.Profile, frame.Seq, "raw", frames, frame.Motor.Samples))
		if !motor.Valid {
			limiter.Reset()
		}
		limiter.Apply(frames)
		worstLimited = max(worstLimited, compareMotorFrames(t, ref.Profile, frame.Seq, "limited", frames, frame.Motor.Limited))
		motorCount += motor.Count
	}
	if peakCarrier < 0.2 {
		t.Fatalf("weak carrier fixture: peak %g", peakCarrier)
	}
	if onsets == 0 {
		t.Fatal("reference never exercised onset enhancement")
	}
	t.Logf("%s: %d hops, %d onsets, max bin error %.6g, max PCM error %.6g, max carrier error %.6g (peak %.3g)", ref.Profile, len(ref.Frames), onsets, worstBin, worstPCM, worstCarrier, peakCarrier)
	t.Logf("%d stereo motor frames, max 1 kHz sample error %.6g raw, %.6g limited", motorCount, worstMotor, worstLimited)
}

func compareMotorFrames(t *testing.T, profile string, seq uint64, stage string, got []GripMotorFrame, want [][2]float32) float64 {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("%s hop %d: %s frame count %d, want %d", profile, seq, stage, len(got), len(want))
	}
	var worst float64
	for i, f := range got {
		d := max(math.Abs(float64(f.Left)-float64(want[i][0])), math.Abs(float64(f.Right)-float64(want[i][1])))
		if !(d <= 3e-5) {
			t.Fatalf("%s hop %d %s frame %d: got %v want %v", profile, seq, stage, i, f, want[i])
		}
		worst = max(worst, d)
	}
	return worst
}

func BenchmarkStereoHPSS(b *testing.B) {
	separators := [2]*HPSS{mustHPSS(b, testHPSSConfig()), mustHPSS(b, testHPSSConfig())}
	transforms := [2]*STFT{NewSTFT(), NewSTFT()}
	var inputs [64]Hop
	rng := rand.New(rand.NewSource(50212))
	for j := range inputs {
		for i := range inputs[j] {
			inputs[j][i] = 0.3*math.Sin(float64(j*HopSize+i)/7) + 0.4*(rng.Float64()-0.5)
		}
	}
	var bins Spectrum
	var output Hop
	var seq uint64
	run := func() {
		for channel, separator := range separators {
			stft := transforms[channel]
			stft.Analyze(seq, &inputs[(int(seq)+channel)%len(inputs)], &bins)
			separator.Process(seq, &bins)
			stft.Synthesize(&bins, &output)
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
}
