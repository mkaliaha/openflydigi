// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"testing"
	"time"
)

func TestMenuSlipOnResume(t *testing.T) {
	settings := mixerSettings()
	settings["enable_rpm_haptics"] = false
	m, err := NewMixer(settings, new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	idle := Frame{Race: true, Gear: 3, Cylinders: 4, RPMRatio: .15}
	m.Update(idle, 0)
	m.Step(0, true)
	menu := idle
	menu.Race, menu.SpeedKMH, menu.CombinedSlip[0] = false, 14.4, 4
	m.Update(menu, Period)
	if tick := m.Step(Period, true); tick.Mode != KeepMode || tick.Send {
		t.Fatal("menu started grip playback", tick)
	}
	m.Update(idle, 2*Period)
	tick := m.Step(2*Period, true)
	if !tick.Send || tick.Mode != Realtime || tick.Payload[0] != 0x98 {
		t.Fatal("held menu slip did not start grip playback on resume", tick)
	}
}

func TestABSPlaybackSpeedAtHoldDeadline(t *testing.T) {
	settings := mixerSettings()
	settings["grip_event_hold_ms"] = 100.
	render := func(speed float32, resume time.Duration) [10]Block {
		g, err := NewGrips(settings, new(Samples))
		if err != nil {
			t.Fatal(err)
		}
		f := Frame{Race: true, Gear: 3, SpeedKMH: 14.4, Brake: 175,
			Rotation: [4]float32{46, 46, 46, 46}, SlipRatio: [4]float32{2, 2, 2, 2}}
		g.Update(f, 0)
		g.Tick()
		f.SpeedKMH, f.Brake, f.SlipRatio = speed, 0, [4]float32{}
		g.Update(f, resume)
		var blocks [10]Block
		for i := range blocks {
			blocks[i], _ = g.Tick()
		}
		return blocks
	}
	const deadline = 100 * time.Millisecond
	steady := render(14.4, deadline)
	if render(82.8, deadline) != steady {
		t.Fatal("cached ABS slot picked up speed at the expired receipt deadline")
	}
	if render(82.8, deadline-time.Nanosecond) == steady {
		t.Fatal("held ABS event did not refresh its speed before the deadline")
	}
}
