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

func TestQuietBedAdvancesOnlyOnShiftTail(t *testing.T) {
	settings := mixerSettings()
	settings["gear_shift_duration_ms"] = 185.
	g, err := NewGrips(settings, new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	f := Frame{Race: true, Gear: 3, Cylinders: 4, RPMRatio: .15}
	g.Update(f, 0)
	g.Tick()
	f.Gear, f.Accel = 4, 12
	g.Update(f, Period)
	for range 13 { // Blocks starting at samples 0 through 96 are primary.
		g.Tick()
	}
	if g.bed.phase != 0 {
		t.Fatal("quiet bed advanced during primary shift")
	}
	g.Tick()
	if g.bed.phase == 0 || g.bed.active() {
		t.Fatal("first quiet tail block should advance the bed oscillator")
	}
}
