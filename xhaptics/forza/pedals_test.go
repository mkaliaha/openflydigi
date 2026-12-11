// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"testing"
	"time"
)

func TestWheelLockRearmsBetweenMotorTicks(t *testing.T) {
	p, err := NewPedals(mixerSettings(), new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	lock := Frame{Race: true, SpeedKMH: 90, Brake: 220, SlipRatio: [4]float32{2, 2, 2, 2}, Rotation: [4]float32{0, 46, 0, 46}}
	var now time.Duration
	for range 10 {
		p.Update(lock, now)
		p.TickAt(now)
		now += Period
	}
	if p.lock.transient != 0 {
		t.Fatal("wheel-lock onset still playing")
	}
	release := lock
	release.Brake = 0
	p.Update(lock, now-3*time.Millisecond)
	p.Update(release, now-2*time.Millisecond)
	p.Update(lock, now-time.Millisecond)
	p.TickAt(now)
	if p.lock.transient != 17 {
		t.Fatalf("remaining onset samples %d, want 17 after reapplying the brake", p.lock.transient)
	}
}

func TestShiftReleasesBothPedalsBetweenDatagrams(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	p, err := NewPedals(settings, new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	f := Frame{Race: true, Gear: 3, Accel: 180, SpeedKMH: 90, Drive: 1}
	for tick := 0; tick <= 28; tick++ {
		now := time.Duration(tick) * Period
		if tick%2 == 0 {
			if tick == 2 {
				f.Gear = 4
			}
			if tick == 8 {
				f.Brake = 205
				f.CombinedSlip = [4]float32{0, 0, 2.5, 2.5}
			}
			p.Update(f, now)
		}
		p.TickAt(now)
	}
	// The last shift block was tick 28. Tick 29 has no telemetry.
	if p.lock.target != 0 || p.spin != nil {
		t.Fatal("wheel lock or wheelspin started before the end of the shift")
	}
	lt, _ := p.TickAt(29 * Period)
	if p.lock.target <= 0 || lt.peak() == 0 || p.spin == nil || p.spin.delay != 17 {
		t.Fatal("the first post-shift tick did not start both pending effects")
	}
}

func TestShiftSelectionAfterMotorStall(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	settings["enable_rpm_haptics"] = false
	bank := new(Samples)
	for i := range bank.ShiftSource {
		bank.ShiftSource[i] = 180
	}
	for _, tc := range []struct {
		name      string
		receiptMS int
		lt, rt    byte
		wantLT    bool
		wantRT    bool
	}{
		{"no-new-packet", 0, 0, 0, true, true},
		{"before-expiry", 184, 110, 150, true, true},
		{"brake-only", 184, 110, 5, true, false},
		{"throttle-only", 184, 5, 150, false, true},
		{"at-expiry", 185, 110, 150, false, false},
		{"during-guard", 210, 110, 150, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p, err := NewPedals(settings, bank)
			if err != nil {
				t.Fatal(err)
			}
			f := Frame{Race: true, Gear: 3, Accel: 150, Brake: 110}
			start := time.Second
			p.Update(f, start-Period)
			p.TickAt(start - Period)
			f.Gear = 4
			p.Update(f, start)
			p.TickAt(start)
			p.TickAt(start + Period)
			if tc.receiptMS > 0 {
				f.Brake, f.Accel = tc.lt, tc.rt
				p.Update(f, start+time.Duration(tc.receiptMS)*time.Millisecond)
			}
			// Only two blocks have played when the 218 ms guard expires.
			p.TickAt(start + 220*time.Millisecond)
			lt, rt := p.TickAt(start + 228*time.Millisecond)
			active := Block(p.shift[24:32])
			if active == silence() {
				t.Fatal("expected an audible shift block at sample 24")
			}
			wantLT, wantRT := silence(), silence()
			if tc.wantLT {
				wantLT = active
			}
			if tc.wantRT {
				wantRT = active
			}
			if lt != wantLT || rt != wantRT {
				t.Fatalf("LT/RT %x/%x, want %x/%x", lt, rt, wantLT, wantRT)
			}
		})
	}
}

func TestShiftCursorExpiresWithTelemetry(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	settings["enable_rpm_haptics"] = false
	m, err := NewMixer(settings, new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	start := time.Second
	f := Frame{Race: true, Gear: 3, Accel: 180}
	m.Update(f, start-Period)
	m.Step(start-Period, false)
	f.Gear = 4
	m.Update(f, start)
	m.Step(start, false)
	// One motor stall leaves an active cursor at the last fresh instant.
	if tick := m.Step(start+inputTimeout, false); !tick.Send {
		t.Fatal("lost the pending shift at exactly 500 ms")
	}
	if tick := m.Step(start+inputTimeout+1, false); tick.Mode != KeepMode || tick.Send {
		t.Fatal("expected a quiet timeout", tick)
	}
	m.Update(f, start+time.Second)
	if tick := m.Step(start+time.Second, false); tick.Send {
		t.Fatal("replayed the stale shift on resuming the same gear", tick)
	}
	f.Gear = 5
	m.Update(f, start+time.Second+Period)
	if tick := m.Step(start+time.Second+Period, false); !tick.Send {
		t.Fatal("lost the first new shift after timeout")
	}
}

func TestInterruptedShiftWithSavedWheelspin(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	settings["enable_rpm_haptics"] = false
	for _, resume := range []bool{false, true} {
		p, err := NewPedals(settings, new(Samples))
		if err != nil {
			t.Fatal(err)
		}
		start := time.Second
		f := Frame{Race: true, Gear: 3, Accel: 150, SpeedKMH: 90, Drive: 1}
		slip := [4]float32{0, 0, 2.5, 2.5}
		f.CombinedSlip = slip
		p.Update(f, start-10*Period)
		for i := 10; i > 0; i-- {
			p.TickAt(start - time.Duration(i)*Period)
		}
		savedIndex := p.spin.index
		f.Gear, f.CombinedSlip = 4, [4]float32{}
		p.Update(f, start)
		p.TickAt(start)
		if resume {
			f.CombinedSlip = slip
		}
		p.Update(f, start+185*time.Millisecond)
		_, rt := p.TickAt(start + 218*time.Millisecond)
		if !resume {
			if p.spin != nil || rt != silence() {
				t.Fatal("resistance resumed the saved wheelspin")
			}
			continue
		}
		if p.spin == nil || p.spin.index != savedIndex || rt != silence() {
			t.Fatal("wheelspin advanced during its eight-sample resume delay")
		}
		p.TickAt(start + 226*time.Millisecond)
		if p.spin.index != savedIndex+8 {
			t.Fatal("wheelspin did not resume at the saved cursor")
		}
	}
}

func TestWheelLockReleaseAfterUnplayedShift(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	p, err := NewPedals(settings, new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	start := time.Second
	f := Frame{Race: true, Gear: 3, SpeedKMH: 80, Brake: 175, SlipRatio: [4]float32{2, 2, 2, 2}}
	for i := 10; i > 0; i-- {
		now := start - time.Duration(i)*Period
		p.Update(f, now)
		p.TickAt(now)
	}
	f.Gear++
	p.Update(f, start)
	f.Brake = 0
	p.Update(f, start+100*time.Millisecond)
	lt, _ := p.TickAt(start + 218*time.Millisecond)
	if lt == silence() || p.lock.release != 52 {
		t.Fatalf("first tick after shift guard: LT %x, wheel-lock release %d, want 52 remaining samples", lt, p.lock.release)
	}
}

func TestIndependentShiftPlaybackAfterMenu(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	settings["enable_rpm_haptics"] = false
	bank := new(Samples)
	for i := range bank.ShiftSource {
		bank.ShiftSource[i] = 170
	}
	p, err := NewPedals(settings, bank)
	if err != nil {
		t.Fatal(err)
	}
	start := time.Second
	f := Frame{Race: true, Gear: 3, Accel: 72, Brake: 140}
	p.Update(f, start-Period)
	p.TickAt(start - Period)
	f.Gear++
	p.Update(f, start)
	p.TickAt(start)
	f.Race = false
	p.Update(f, start+40*time.Millisecond)
	f.Race = true
	p.Update(f, start+48*time.Millisecond)
	f.Gear++
	p.Update(f, start+80*time.Millisecond)
	f.Accel = 0
	p.Update(f, start+216*time.Millisecond)
	p.TickAt(start + 224*time.Millisecond)
	f.Accel = 72
	p.Update(f, start+232*time.Millisecond)
	// At re-press LT has played 16 samples. RT starts over at zero.
	for i := 0; i < len(p.shift); i += 8 {
		lt, rt := p.TickAt(start + 232*time.Millisecond + time.Duration(i)*time.Millisecond)
		wantLT, wantRT := silence(), silence()
		copy(wantLT[:], p.shift[min(16+i, len(p.shift)):])
		copy(wantRT[:], p.shift[i:])
		if lt != wantLT || rt != wantRT || !p.active() {
			t.Fatalf("RT sample %d: LT/RT %x/%x, want %x/%x with playback active", i, lt, rt, wantLT, wantRT)
		}
	}
	p.TickAt(start + 448*time.Millisecond)
	if p.active() {
		t.Fatal("shift still active after both clips finished")
	}
}

func TestSecondShiftAfterMotorStall(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	settings["enable_rpm_haptics"] = false
	bank := new(Samples)
	for i := range bank.ShiftSource {
		bank.ShiftSource[i] = 170
	}
	p, err := NewPedals(settings, bank)
	if err != nil {
		t.Fatal(err)
	}
	start := time.Second
	f := Frame{Race: true, Gear: 3, Brake: 140}
	p.Update(f, start-Period)
	p.TickAt(start - Period)
	f.Gear++
	p.Update(f, start)
	for i := range 4 {
		p.TickAt(start + time.Duration(i)*Period)
	}

	// LT still owns the first shift. The fresh RT request can use that
	// slot's eligibility even after the second shift's guard expires.
	f.Gear, f.Brake, f.Accel = 5, 0, 72
	p.Update(f, start+160*time.Millisecond)
	for i := 0; i < 32; i += 8 {
		lt, rt := p.TickAt(start + time.Duration(378+i)*time.Millisecond)
		if lt != silence() || rt != Block(p.shift[i:i+8]) || !p.active() {
			t.Fatalf("new shift at sample %d: LT/RT %x/%x, want quiet LT and RT %x", i, lt, rt, p.shift[i:i+8])
		}
	}
}
