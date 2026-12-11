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
