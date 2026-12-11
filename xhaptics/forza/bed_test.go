// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import "testing"

func TestElectricBedQualificationAndRelease(t *testing.T) {
	b, err := NewEngineBed(motorSettings())
	if err != nil {
		t.Fatal(err)
	}
	m := Frame{Race: true, Ordinal: 1, MaxRPM: 18000, RPMRatio: .65}
	for range 31 {
		b.update(m)
		if got := b.Tick(m); got != silence() {
			t.Fatalf("electric bed emitted before qualification: %x", got)
		}
	}
	for range 80 {
		b.update(m)
		b.Tick(m)
	}
	if !b.active() || b.canFade() {
		t.Fatal("expected the active electric driving bed")
	}
	before := b.electricMix
	m.Cylinders = 8
	b.update(m)
	b.Tick(m)
	if b.electricMix <= 0 || b.electricMix >= before {
		t.Fatal("electric oscillator did not release gradually")
	}
	for range 80 {
		b.Tick(m)
	}
	if !b.canFade() {
		t.Fatal("combustion bed did not resume")
	}
}
