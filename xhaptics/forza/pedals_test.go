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
