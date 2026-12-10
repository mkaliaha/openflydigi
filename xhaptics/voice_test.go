// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"math"
	"testing"
)

func testVoiceProfile() VoiceProfile {
	return VoiceProfile{Enabled: true, Grip: VoicePath{Enabled: true, ConfirmWindows: 2, HoldWindows: 1, PVoiceStart: .2, PVoiceFull: .35, MinGain: .05}}
}

type fakeVoice struct {
	windows []VoiceWindow
	resets  int
	score   float32
	wait    chan struct{}
}

func (d *fakeVoice) Reset()       { d.resets++ }
func (d *fakeVoice) Close() error { return nil }
func (d *fakeVoice) Score(w *VoiceWindow) (float32, error) {
	if d.wait != nil {
		<-d.wait
	}
	d.windows = append(d.windows, *w)
	return d.score, nil
}

func TestVoiceGate(t *testing.T) {
	g := voiceGate{gain: 1}
	c := testVoiceProfile().Grip
	// Same score sequence as the emulated gate, including repeated scores.
	for i, p := range []float32{.35, .35, .35, .275, .275, .275, .1, .1, .1, .35, .35, .2, .1, .1} {
		want := []float32{1, .05, .05, .525, .525, .525, .525, 1, 1, 1, .05, .05, .05, 1}[i]
		if got := g.update(c, p); math.Abs(float64(got-want)) > 1e-6 {
			t.Fatalf("step %d: gain %g, want %g", i, got, want)
		}
	}
	c.PVoiceFull = c.PVoiceStart
	if (VoiceProfile{Enabled: true, Trigger: c}).Validate() == nil {
		t.Fatal("accepted empty probability interval")
	}
}

func TestVoiceStream(t *testing.T) {
	d := &fakeVoice{score: .4}
	p := testVoiceProfile()
	p.Trigger = VoicePath{Enabled: true, ConfirmWindows: 1, PVoiceStart: .3, PVoiceFull: .5, MinGain: .5}
	f, err := NewVoiceFilter(p, d, false)
	if err != nil {
		t.Fatal(err)
	}
	for n := range 15 {
		if n == 9 {
			f.Reset()
		}
		var input [2]Hop
		for i := range HopSize {
			v := float64(n*HopSize + i)
			input[0][i], input[1][i] = v+2, v-2
		}
		got, err := f.Process(&input)
		want := VoiceGains{1, 1}
		if n >= 5 && n < 9 || n == 14 {
			want.Trigger = .75
		}
		if n >= 6 && n < 9 {
			want.Grip = .05
		}
		if err != nil || math.Abs(float64(got.Grip-want.Grip)) > 1e-6 || math.Abs(float64(got.Trigger-want.Trigger)) > 1e-6 {
			t.Fatalf("hop %d: got %+v want %+v (%v)", n, got, want, err)
		}
	}
	if err = f.Close(); err != nil {
		t.Fatal(err)
	}
	if len(d.windows) != 5 || d.resets != 2 {
		t.Fatalf("windows=%d resets=%d", len(d.windows), d.resets)
	}
	for n, w := range d.windows {
		for i, x := range w {
			want := float32(n*1536 + (i-64)*3)
			if (n == 0 || n == 3) && i < 64 {
				want = 0
			}
			if x != want {
				t.Fatalf("window %d sample %d: %g want %g", n, i, x, want)
			}
		}
	}
}

func TestVoiceSlowWorkerAndInvalidScore(t *testing.T) {
	d := &fakeVoice{score: float32(math.NaN()), wait: make(chan struct{})}
	f, err := NewVoiceFilter(testVoiceProfile(), d, true)
	if err != nil {
		t.Fatal(err)
	}
	for range 12 {
		g, err := f.Process(&[2]Hop{})
		if err != nil || g != (VoiceGains{1, 1}) {
			t.Fatalf("stalled worker: %+v %v", g, err)
		}
	}
	close(d.wait)
	if f.Close() == nil || len(d.windows) != 1 || f.Stats().Missed != 3 {
		t.Fatal("missing invalid score or unbounded backlog")
	}
}

func TestVoiceMixIsolation(t *testing.T) {
	p := testGripProfile()
	var input [2]Hop
	for i := range input[0] {
		input[0][i] = .8 * math.Sin(2*math.Pi*1800*float64(i)/SampleRate)
	}
	input[1] = input[0]
	render := func(gains VoiceGains, rumble bool) (GripMotorBlock, TriggerMotorBlock) {
		g, err := NewFusionGrip(p, testFusionConfig(), 1, 1, 70)
		if err != nil {
			t.Fatal(err)
		}
		tr, err := NewFusionTrigger(TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper}, TriggerMix{AudioGain: 1, FusionGain: 1, LeftWeight: 1, HandoverMs: 70})
		if err != nil {
			t.Fatal(err)
		}
		var b GripMotorBlock
		var a TriggerMotorBlock
		var report RumbleSnapshot
		if rumble {
			report = RumbleSnapshot{Left: 65535, Right: 32768, Fresh: true, Checksum: true}
		}
		for seq := range uint64(8) {
			b, a, _ = g.ProcessMotorsWithVoice(seq, &input, report, tr, gains)
		}
		return b, a
	}
	baseG, baseT := render(VoiceGains{1, 1}, false)
	onlyG, noT := render(VoiceGains{1, 0}, false)
	noG, onlyT := render(VoiceGains{0, 1}, false)
	if baseG != onlyG || baseT != onlyT || baseG == noG || baseT == noT || noT.Samples != ([11]float32{}) || noG.Samples != ([11]GripMotorFrame{}) {
		t.Fatal("voice gains leaked between paths or left audio unattenuated")
	}
	fg, ft := render(VoiceGains{1, 1}, true)
	mg, mt := render(VoiceGains{}, true)
	if fg != mg || ft != mt || fg.Samples == noG.Samples || ft.Samples == noT.Samples {
		t.Fatal("voice gains affected rumble-driven Fusion")
	}
}

func TestVoiceProfileChange(t *testing.T) {
	d := &fakeVoice{score: 1}
	p := testVoiceProfile()
	f, err := NewVoiceFilter(p, d, false)
	if err != nil {
		t.Fatal(err)
	}
	var input [2]Hop
	for range 7 {
		if _, err = f.Process(&input); err != nil {
			t.Fatal(err)
		}
	}
	if !f.grip.active {
		t.Fatal("gate not active")
	}
	if f.SetProfile(VoiceProfile{}) == nil || !f.grip.active {
		t.Fatal("bad edit changed active gates")
	}
	p.Grip.MinGain = .5
	if err = f.SetProfile(p); err != nil {
		t.Fatal(err)
	}
	for _, want := range []float32{1, .5} {
		got, err := f.Process(&input)
		if err != nil || got.Grip != want {
			t.Fatalf("gain=%v want=%v err=%v", got, want, err)
		}
	}
	if err = f.Close(); err != nil || d.resets != 1 || len(d.windows) != 3 {
		t.Fatalf("detector restarted: %+v %v", d, err)
	}
}
