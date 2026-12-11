// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"testing"
	"time"
)

// All four labels render the same strike. Their receipt holds determine
// whether a later wheel event can interrupt the classifier.
func TestGripImpactHolds(t *testing.T) {
	for _, tc := range []struct {
		name       string
		event      Frame
		want       bodyKind
		hold       time.Duration
		interrupts bool
	}{
		{"landing", Frame{SpeedKMH: 80, Acceleration: [3]float32{0, 8, 0}, Suspension: [4]float32{.2, .2}}, landingImpact, 160 * time.Millisecond, true},
		{"suspension", Frame{SpeedKMH: 80, Acceleration: [3]float32{0, 8, 0}, Suspension: [4]float32{.2, 0, .2}}, suspensionHit, 120 * time.Millisecond, true},
		{"wall", Frame{SpeedKMH: 45, Acceleration: [3]float32{0, 35, 0}}, wallImpact, 420 * time.Millisecond, false},
		{"smashable", Frame{SpeedKMH: 80, Impact: [2]float32{15, 2}}, smashCollision, 420 * time.Millisecond, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			g, err := NewGrips(mixerSettings(), &Samples{})
			if err != nil {
				t.Fatal(err)
			}
			g.Update(Frame{Race: true, SpeedKMH: 80}, 0)
			m := tc.event
			m.Race = true
			g.Update(m, 8*time.Millisecond)
			if g.held != tc.want || g.until != 8*time.Millisecond+tc.hold {
				t.Fatalf("impact kind %v until %v, want %v held for %v", g.held, g.until, tc.want, tc.hold)
			}
			m.Acceleration, m.Impact = [3]float32{}, [2]float32{}
			m.CombinedSlip[0] = 3
			g.Update(m, 16*time.Millisecond)
			want := tc.want
			if tc.interrupts {
				want = tireSlip
			}
			if g.held != want {
				t.Errorf("after tire slip got kind %v, want %v", g.held, want)
			}
		})
	}
}

func TestGripShiftResumesAfterImpact(t *testing.T) {
	g, err := NewGrips(mixerSettings(), &Samples{})
	if err != nil {
		t.Fatal(err)
	}
	f := Frame{Race: true, SpeedKMH: 80, RPMRatio: .8, Cylinders: 8, Gear: 2, Accel: 80}
	g.Update(f, 0)
	g.Tick()
	f.Gear++
	g.Update(f, Period)
	for range 4 {
		g.Tick()
	}
	f.Impact = [2]float32{20, 3}
	g.Update(f, 5*Period)
	f.Impact = [2]float32{}
	// The 160 ms strike and its 480 ms guard preempt the in-flight shift.
	for i := range 80 {
		if i%2 == 1 {
			g.Update(f, time.Duration(5+i)*Period)
		}
		g.Tick()
	}
	if g.shiftIndex != 32 || g.impact.recovery != 420 {
		t.Fatalf("after guard: shift cursor %d, recovery %d ms", g.shiftIndex, g.impact.recovery)
	}
	level := g.bed.amplitude
	left, right := g.Tick()
	if left != silence() || right != silence() || g.shiftIndex != 40 || g.impact.recovery != 412 {
		t.Fatalf("first recovery block: %x %x, shift cursor %d, recovery %d ms", left, right, g.shiftIndex, g.impact.recovery)
	}
	if g.bed.amplitude >= level {
		t.Fatal("engine bed began recovering before the next telemetry receipt")
	}
	level = g.bed.amplitude
	g.Update(f, 86*Period)
	g.Tick()
	if g.bed.amplitude <= level {
		t.Fatal("engine bed stayed muted after receiving new telemetry")
	}
}

func TestRepeatedImpactPreservesRecoveryDuringStrike(t *testing.T) {
	g, err := NewGrips(mixerSettings(), new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	g.impact.recovery = 308
	g.Update(Frame{Race: true, SpeedKMH: 80, Impact: [2]float32{15, 2}}, time.Second)
	for range 79 {
		g.Tick()
	}
	if g.impact.recovery != 308 || g.impact.guard != 8 {
		t.Fatalf("during second guard: recovery %d, guard %d", g.impact.recovery, g.impact.guard)
	}
	g.Tick()
	if g.impact.recovery != 420 {
		t.Fatalf("second guard ended with %d ms recovery", g.impact.recovery)
	}
}
