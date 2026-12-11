// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"io"
	"math"
	"os"
	"testing"
)

func TestFlydigiAutoGainReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_GAIN_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft --auto-gain")
	}
	data, err := os.ReadFile(os.Getenv("XHAPTICS_GAIN_PROFILE"))
	if err != nil {
		t.Fatal(err)
	}
	var cfg AutoGainConfig
	if err = json.Unmarshal(data, &cfg); err != nil {
		t.Fatal(err)
	}
	a, err := newAutoGain(cfg)
	if err != nil {
		t.Fatal(err)
	}
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	r := bufio.NewReader(f)
	var ref struct {
		Seq    uint64
		Input  [2][HopSize]float32
		Stats  [7]float32
		Output [3][HopSize]float32
	}
	var errors [9]float64
	var frames int
	for {
		err := binary.Read(r, binary.LittleEndian, &ref)
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatal(err)
		}
		frames++
		var input, output [2]Hop
		for side, ch := range ref.Input {
			for i, x := range ch {
				input[side][i] = float64(x)
			}
		}
		var mono Hop
		g := a.process(ref.Seq, &input, &output, &mono)
		for i, x := range [7]float32{g.peak, g.percentile, g.current, g.spread, g.confidence, g.start, g.end} {
			errors[i] = max(errors[i], math.Abs(float64(x-ref.Stats[i])))
		}
		for side, ch := range ref.Output[:2] {
			for i, x := range ch {
				errors[7] = max(errors[7], math.Abs(output[side][i]-float64(x)))
			}
		}
		for i, x := range ref.Output[2] {
			errors[8] = max(errors[8], math.Abs(mono[i]-float64(x)))
		}
	}
	t.Logf("%d hops, max errors [peak percentile tracked spread confidence start end stereoPCM monoPCM] %g", frames, errors)
	if frames <= len(a.peaks) {
		t.Fatal("incomplete gain history")
	}
	for i, limit := range [...]float64{1e-4, 1e-4, 1e-4, 1e-4, 1e-4, 1e-4, 1e-4, 1e-5, 1e-5} {
		if !(errors[i] <= limit) {
			t.Errorf("field %d error %g exceeds %g", i, errors[i], limit)
		}
	}
}

func responsiveConfig() AutoGainConfig {
	return AutoGainConfig{
		HistorySeconds: 3, PeakPercentile: 95, BandHighPercentile: 95, BandLowPercentile: 5,
		ConfidenceStartDb: 4, ConfidenceEndDb: 8, ConfidenceSlope: 1,
		ReleaseMaxDbPerSec: 3, ReleaseDeadbandDb: 1,
		AttackDeadbandDb: 1, AttackDiscountDb: 1, AttackHoldSeconds: .5,
		MinCurrentPeakDb: -25, MaxCurrentPeakDb: -2, SilenceFreezeBelowDb: -120,
		TargetLevelDb: -7, AutoGainBandLowHz: 50, AutoGainBandHighHz: 300,
	}
}

func TestAutoGainDynamics(t *testing.T) {
	a, err := newAutoGain(responsiveConfig())
	if err != nil {
		t.Fatal(err)
	}
	if g := a.track(-120, -200); g.start != 13 || g.end != 13 {
		t.Fatalf("startup %+v", g)
	}
	for i := 1; i < 281; i++ {
		if g := a.track(-40, -30+float32(i%2)*10); g.end != 13 {
			t.Fatalf("early release at %d: %+v", i, g)
		}
	}
	if g := a.track(-40, -30); math.Abs(float64(g.end)-13.032) > 1e-5 {
		t.Fatalf("full history %+v", g)
	}
	if g := a.track(-3, -30); g.current != -4 || g.end != -3 {
		t.Fatalf("attack %+v", g)
	}
	for range 100 {
		a.track(-120, -200)
	}
	if a.hold != .5 || a.current != -4 {
		t.Fatalf("silence advanced hold: %g, peak %g", a.hold, a.current)
	}
	for range 46 {
		if g := a.track(-40, -30); g.end != -3 {
			t.Fatalf("early recovery %+v", g)
		}
	}
	if g := a.track(-40, -30); g.end <= -3 {
		t.Fatalf("no recovery %+v", g)
	}
	for range 282 {
		a.track(-40, -30)
	}
	if g := a.track(-40, -30); g.confidence != 0 || g.start != g.end {
		t.Fatalf("steady bass %+v", g)
	}
	for i := range 1000 {
		a.track(-40, -30+float32(i%2)*10)
	}
	if a.lastGain != 18 {
		t.Fatalf("maximum gain %g", a.lastGain)
	}
	if g := a.track(0, -30); g.end != -5 {
		t.Fatalf("minimum gain %+v", g)
	}
}

func TestAutoGainStereo(t *testing.T) {
	cfg := responsiveConfig()
	profile := testGripProfile()
	profile.AutoGain = &cfg
	g, err := NewStereoGrip(profile)
	if err != nil {
		t.Fatal(err)
	}
	plain, err := NewStereoGrip(testGripProfile())
	if err != nil {
		t.Fatal(err)
	}
	var opposite, scaled, loud [2]Hop
	for i := range HopSize {
		x := float32(.04 * math.Sin(float64(i)*.4))
		opposite[0][i], opposite[1][i] = float64(x), -float64(x)
		y := float64(x * float32(math.Pow(10, float64(float32(13.0/20)))))
		scaled[0][i], scaled[1][i] = y, -y
	}
	loud[0][0], loud[1][0] = 1, 1
	g.ProcessMotor(0, &loud)
	if g.gain.lastGain >= 0 {
		t.Fatal("loud impulse did not attenuate")
	}
	g.Reset()
	original := opposite
	var active bool
	for seq := range uint64(6) {
		got, want := g.ProcessMotor(seq, &opposite), plain.ProcessMotor(seq, &scaled)
		if got != want || opposite != original {
			t.Fatalf("stereo gain or input mutation at hop %d", seq)
		}
		for _, s := range got.Samples[:got.Count] {
			active = active || s.Left != 0 || s.Right != 0
		}
	}
	if !active {
		t.Fatal("test input produced no motor output")
	}
}

func TestInvalidAutoGain(t *testing.T) {
	cfg := responsiveConfig()
	for _, field := range []*float32{&cfg.HistorySeconds, &cfg.BandHighPercentile, &cfg.AutoGainBandHighHz, &cfg.ConfidenceSlope, &cfg.AttackHoldSeconds} {
		old := *field
		*field = -1
		if _, err := newAutoGain(cfg); err == nil {
			t.Errorf("accepted %+v", cfg)
		}
		*field = old
	}
}
