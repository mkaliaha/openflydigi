// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"io"
	"math"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"testing/iotest"
	"time"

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
		p, err := loadPressurePreview(path, 0, step.r, gripChannels|triggerChannels)
		if err != nil {
			t.Fatal(err)
		}
		p.input.NowMs, p.input.LastActivityMs = 1, 1
		got := p.router.Route(0, xhaptics.GripMotorFrame{Left: 1}, p.input)
		if math.Abs(float64(got.Grips.Left-step.gain)) > 1e-6 {
			t.Errorf("pressure %d: gain %g, want %g", step.r, got.Grips.Left, step.gain)
		}
	}
	p, err := loadPressurePreview(path, 0, 0, gripChannels|triggerChannels)
	if err != nil {
		t.Fatal(err)
	}
	p.pressure = new(atomic.Uint32)
	for _, step := range []struct {
		pair []byte
		want float32
	}{
		{[]byte{0, 0}, 1}, {[]byte{255, 0}, .4}, {[]byte{0, 255}, .4}, {[]byte{0, 0, 255}, 1},
	} {
		readPressure(iotest.OneByteReader(bytes.NewReader(step.pair)), p.pressure)
		var frames [8]xhaptics.GripMotorFrame
		frames[0] = xhaptics.GripMotorFrame{Left: 1, Right: -1}
		shape(new(xhaptics.DefaultGripLimiter), p, true, frames[:], 0, nil)
		if math.Abs(float64(frames[0].Left-step.want)) > 1e-6 || frames[0].Right != -frames[0].Left {
			t.Fatalf("pressure %v: %v", step.pair, frames[0])
		}
	}
	for _, invalid := range []int{-1, 256} {
		if _, err := loadPressurePreview(path, invalid, 0, gripChannels|triggerChannels); err == nil {
			t.Fatalf("accepted left pressure %d", invalid)
		}
	}
	if _, err := loadPressurePreview("", 0, 1, gripChannels|triggerChannels); err == nil {
		t.Fatal("accepted pressure without routing settings")
	}
}

func testProfile() xhaptics.GripProfile {
	band := xhaptics.MapperBand{LowHz: 500, HighHz: 3000, CarrierHz: 80, ThresholdDb: -60, AttackMs: 1, ReleaseMs: 10}
	return xhaptics.GripProfile{
		HPSS: xhaptics.HPSSConfig{
			AnalysisHighHz: 6000, HarmonicWindowMs: 20, PercussiveSpanHz: 300, MaskPower: 1, MaskFloor: 1,
			PeakClipRatioDb: 40, PeakClipHighHz: 6000, OccupancyBandCount: 2, OccupancyThreshold: 0.5,
			OccupancyNarrowGain: 1, FluxHighHz: 6000, OnsetThreshold: 2, EnhanceDecayMs: 10,
		},
		Mapper: xhaptics.MapperConfig{Bands: []xhaptics.MapperBand{band, band, band}},
	}
}

func testGrip(t *testing.T) *xhaptics.StereoGrip {
	t.Helper()
	grip, err := xhaptics.NewStereoGrip(testProfile())
	if err != nil {
		t.Fatal(err)
	}
	return grip
}

func TestRenderFiniteClip(t *testing.T) {
	grip := testGrip(t)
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
		if err := render(&liveGrip{audio: grip}, bytes.NewReader(pcm), &out, nil, false); err != nil {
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
		if err := render(&liveGrip{audio: grip}, bytes.NewReader(make([]byte, 2048+trailingBytes)), new(bytes.Buffer), nil, false); err == nil {
			t.Errorf("accepted %d trailing PCM bytes", trailingBytes)
		}
	}
}

func TestLoadAutoGain(t *testing.T) {
	dir := t.TempDir()
	profile, gain := filepath.Join(dir, "grip.json"), filepath.Join(dir, "gain.json")
	data, err := json.Marshal(testProfile())
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(profile, data, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadGrip(profile, profile); err == nil {
		t.Fatal("accepted grip preset as auto-gain")
	}
	const config = `{"historySeconds":3,"peakPercentile":95,"bandHighPercentile":95,"bandLowPercentile":5,
 "confidenceStartDb":4,"confidenceEndDb":8,"confidenceSlope":1,"releaseMaxDbPerSec":3,
 "attackDeadbandDb":1,"attackDiscountDb":1,"attackHoldSeconds":0.5,"releaseDeadbandDb":1,
 "minCurrentPeakDb":-25,"maxCurrentPeakDb":-2,"silenceFreezeBelowDb":-120,
 "targetLevelDb":-7,"autoGainBandLowHz":50,"autoGainBandHighHz":300}`
	if err = os.WriteFile(gain, []byte(config), 0600); err != nil {
		t.Fatal(err)
	}
	grip, err := loadGrip(profile, gain)
	if err != nil {
		t.Fatal(err)
	}
	pcm := make([]byte, 3*hopBytes)
	for i := range 2 {
		binary.LittleEndian.PutUint32(pcm[hopBytes+i*4:], math.Float32bits(1))
	}
	var got, want bytes.Buffer
	stats, err := live(&liveGrip{audio: grip}, io.NopCloser(bytes.NewReader(pcm)), &got, nil)
	if err != nil {
		t.Fatal(err)
	}
	if !stats.hasGain || stats.maxGain != 13 || math.Abs(float64(stats.minGain)+4.51) > .01 || stats.lastGain != stats.minGain {
		t.Fatalf("gain stats %v", stats)
	}
	grip.Reset()
	if err := render(&liveGrip{audio: grip}, bytes.NewReader(pcm), &want, nil, true); err != nil {
		t.Fatal(err)
	}
	if got.Len() != 32*8 || !bytes.Equal(got.Bytes(), want.Bytes()[:32*8]) {
		t.Fatal("live gain differs from offline")
	}
}

func loadGrip(profilePath, gainPath string) (*xhaptics.StereoGrip, error) {
	p, err := loadProfile(profilePath, gainPath)
	if err != nil {
		return nil, err
	}
	return xhaptics.NewStereoGrip(p)
}

func TestLiveGripActivity(t *testing.T) {
	router, err := xhaptics.NewMotorRouter(xhaptics.MotorRoutingConfig{
		TriggerMixStartPct: 10, TriggerMixFullPct: 20, TriggerMixCurve: 1, GripActiveHoldSec: 1, FusionReleaseMs: 16,
	}, 15)
	if err != nil {
		t.Fatal(err)
	}
	var controls liveControls
	var input xhaptics.MotorControls
	// Pressure 29 enables LT but is below the XInput activity threshold.
	controls.read(iotest.OneByteReader(bytes.NewReader([]byte{29, 0, 0})))
	now := time.Now()
	packet := func(at time.Time) xhaptics.RoutedMotorFrame {
		controls.snapshot(&input, at)
		var f xhaptics.RoutedMotorFrame
		for range 8 {
			f = router.Route(1, xhaptics.GripMotorFrame{Left: 1, Right: -1}, input)
		}
		return f
	}
	idle := packet(now)
	if idle.Enabled != 1 || idle.Trigger <= 0 {
		t.Fatal(idle)
	}
	controls.read(bytes.NewReader([]byte{29, 0, 1}))
	awake := packet(now.Add(time.Hour))
	if awake.Enabled != 13 || awake.Grips.Left != 1 || awake.Trigger != idle.Trigger {
		t.Fatal(awake)
	}
	controls.read(iotest.OneByteReader(bytes.NewReader([]byte{0, 0, 2, 29, 0, 0, 0})))
	released := controls.latest.Load().released
	if released.IsZero() || packet(released.Add(time.Second)) != awake {
		t.Fatal("lost release or inclusive hold boundary")
	}
	expired := released.Add(time.Second + time.Millisecond)
	if f := packet(expired); f.Grips.Left != .99 || f.Trigger != idle.Trigger {
		t.Fatal(f)
	}
	for i := range 101 {
		if f := packet(expired.Add(time.Duration(i+1) * 8 * time.Millisecond)); f.Trigger != idle.Trigger {
			t.Fatal(f)
		}
	}
	later := expired.Add(time.Second)
	if f := packet(later); f != idle {
		t.Fatal(f)
	}
	input.FusionActive = true
	if f := packet(later); f != awake {
		t.Fatal(f)
	}
	input.FusionActive = false
	if packet(later) != awake || packet(later) != idle {
		t.Fatal("incorrect Fusion release")
	}
	controls.read(bytes.NewReader([]byte{29, 0, 1}))
	if f := packet(later); f != awake {
		t.Fatal(f)
	}
}

func TestGripOnlyControlPackets(t *testing.T) {
	path := filepath.Join(t.TempDir(), "game.json")
	if err := os.WriteFile(path, []byte(`{"runtime":{"triggerDuckGripPct":100,"gripActiveHoldSec":1}}`), 0600); err != nil {
		t.Fatal(err)
	}
	p, err := loadPressurePreview(path, 0, 0, gripChannels)
	if err != nil {
		t.Fatal(err)
	}
	p.controls = new(liveControls)
	for _, state := range []byte{0, 1} {
		p.controls.read(bytes.NewReader([]byte{255, 0, state}))
		q := make(chan audioHop, 3)
		for i := range 3 {
			q <- audioHop{seq: uint64(i), received: time.Now()}
		}
		close(q)
		var out bytes.Buffer
		_, err := processHops(testFusion(t), q, &out, p)
		if err != nil || out.Len() != 404 {
			t.Fatalf("got %d bytes, %v", out.Len(), err)
		}
		for i := 0; i < 4; i++ {
			if mask := out.Bytes()[101*i+4]; mask != state*12 {
				t.Fatalf("state %d mask %d", state, mask)
			}
		}
		p.router.Reset()
	}
}
