// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"bytes"
	"encoding/json"
	"os"
	"testing"
	"time"
)

func TestReference(t *testing.T) {
	path := os.Getenv("FORZA_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-forza")
	}
	var ref struct {
		Loops []struct {
			Effect string
			Gain   float32
			Blocks []Block
		}
		Samples []byte
		Shifts  []struct {
			Gain, Duration float64
			Samples        []byte
		}
		Packets []struct {
			Data  []byte
			Valid bool
		}
		Routes []struct {
			Input  [32]byte
			Output [25]byte
		}
		Profiles []struct {
			Settings            map[string]any
			Events, Road, Drive []observation
			Beds                [][]struct {
				Data    []byte
				Payload [25]byte
			}
			Pedals []struct {
				Data                []byte
				Left, Right, Column Block
				Control             byte
			}
			Ticks []struct {
				Data     []byte
				Suppress bool
				Output   Block
			}
		}
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &ref); err != nil {
		t.Fatal(err)
	}
	bank, err := ReadSamples(bytes.NewReader(ref.Samples))
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range ref.Loops {
		loop, err := bank.Loop(c.Effect, c.Gain)
		if err != nil {
			t.Fatal(err)
		}
		for i, want := range c.Blocks {
			if got := loop.Tick(); got != want {
				t.Fatalf("%s gain %g tick %d: %x want %x", c.Effect, c.Gain, i, got, want)
			}
		}
	}
	t.Logf("matched %d repeating effects", len(ref.Loops))
	for i, c := range ref.Shifts {
		samples, err := bank.GearShift(c.Gain, c.Duration)
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(samples, c.Samples) {
			t.Fatalf("shift %d: gain %.2f duration %g length %d want %d", i, c.Gain, c.Duration, len(samples), len(c.Samples))
		}
	}
	t.Logf("matched %d gear shift buffers", len(ref.Shifts))
	if len(ref.Packets) == 0 || len(ref.Profiles) != 2 || len(ref.Routes) == 0 {
		t.Fatal("missing reference data")
	}
	for i, c := range ref.Packets {
		if _, ok := Decode(c.Data); ok != c.Valid {
			t.Errorf("decode case %d got %t want %t", i, ok, c.Valid)
		}
	}
	t.Logf("checked %d packets", len(ref.Packets))
	for i, c := range ref.Routes {
		b := c.Input
		if got := Output(Block(b[:8]), Block(b[8:16]), Block(b[16:24]), Block(b[24:]), true); got != c.Output {
			t.Fatalf("route %d: %x want %x", i, got, c.Output)
		}
	}
	for j, p := range ref.Profiles {
		r, err := NewRPM(p.Settings)
		if err != nil {
			t.Fatal(err)
		}
		for i, c := range p.Ticks {
			m, ok := Decode(c.Data)
			if !ok {
				t.Fatal("decode", i)
			}
			if got := r.Tick(m, c.Suppress); got != c.Output {
				t.Fatalf("profile %d RPM %d: %x want %x", j, i, got, c.Output)
			}
		}
		t.Logf("profile %d matched %d RPM blocks", j, len(p.Ticks))
		r, err = NewRPM(p.Settings)
		if err != nil {
			t.Fatal(err)
		}
		lock, err := NewWheelLock(p.Settings)
		if err != nil {
			t.Fatal(err)
		}
		var m Frame
		for i, c := range p.Pedals {
			if c.Data != nil {
				var ok bool
				m, ok = Decode(c.Data)
				if !ok {
					t.Fatal("invalid pedal frame")
				}
				lock.Update(m)
			}
			l, right := lock.Tick(), r.Tick(m, false)
			if l != c.Left || right != c.Right {
				t.Fatalf("profile %d tick %d LT %x want %x RT %x want %x", j, i, l, c.Left, right, c.Right)
			}
			selector, column, on := Select(l, right)
			control := byte(0x98)
			if on {
				control |= 4 | selector
			}
			if column != c.Column || control != c.Control {
				t.Fatalf("profile %d tick %d control %x want %x column %x want %x", j, i, control, c.Control, column, c.Column)
			}
		}
		t.Logf("profile %d matched %d simultaneous pedal reports", j, len(p.Pedals))
		if len(p.Beds) != 6 || len(p.Ticks) == 0 || len(p.Pedals) == 0 {
			t.Fatal("missing engine observations")
		}
		count := 0
		for _, run := range p.Beds {
			if len(run) == 0 {
				t.Fatal("empty engine replay")
			}
			count += len(run)
			b, err := NewEngineBed(p.Settings)
			if err != nil {
				t.Fatal(err)
			}
			r, _ := NewRPM(p.Settings)
			for i, c := range run {
				if c.Data != nil {
					m, _ = Decode(c.Data)
				}
				bed := b.Tick(m)
				got := Output(silence(), r.Tick(m, false), bed, bed, true)
				if got != c.Payload {
					t.Errorf("profile %d cylinders %d tick %d %x want %x", j, m.Cylinders, i, got, c.Payload)
					break
				}
			}
		}
		t.Logf("profile %d compared %d smooth-road payloads", j, count)
		compareDrive(t, j, p.Settings, bank, p.Events)
		compareDrive(t, j, p.Settings, bank, p.Road)
		if len(p.Drive) > 0 {
			compareDrive(t, j, p.Settings, bank, p.Drive)
		}
	}
	t.Logf("matched %d output packets", len(ref.Routes))
}

type observation struct {
	Times   []time.Duration
	Frames  [][]byte
	Blocks  [16]byte
	Payload []byte
}

// Compare routing independently using the observed pre-selection blocks.
// Then compare both trigger blocks and the complete generated payload.
func compareDrive(t *testing.T, profile int, settings map[string]any, bank *Samples, drive []observation) {
	t.Helper()
	mixer, err := NewMixer(settings, bank)
	if err != nil {
		t.Fatal(err)
	}
	var m Frame
	reports := 0
	var selectors [4]int
	for tick, c := range drive {
		for i, d := range c.Frames {
			var ok bool
			m, ok = Decode(d)
			if !ok {
				t.Fatalf("invalid frame at tick %d", tick)
			}
			mixer.Update(m, c.Times[i])
		}
		got, l, rpm, send := mixer.render()
		if send != (len(c.Payload) > 0) {
			t.Fatalf("profile %d tick %d: emitted %v, want %v", profile, tick, send, !send)
		}
		if len(c.Payload) == 0 {
			continue
		}
		reports++
		left, right := Block(c.Blocks[:8]), Block(c.Blocks[8:])
		want := [25]byte(c.Payload)
		sel, column, on := Select(left, right)
		control := byte(0)
		if on {
			control = 4 | sel
			selectors[sel]++
		} else {
			selectors[3]++
		}
		if want[0]&7 != control {
			t.Fatalf("selector mismatch at tick %d", tick)
		}
		for i, v := range column {
			if want[1+3*i] != v {
				t.Fatalf("trigger column mismatch at tick %d", tick)
			}
		}
		if l != left || rpm != right {
			t.Fatalf("profile %d tick %d LT %x want %x RT %x want %x", profile, tick, l, left, rpm, right)
		}
		if got != want {
			t.Fatalf("profile %d tick %d: %x want %x", profile, tick, got, want)
		}
	}
	if reports == 0 {
		t.Fatal("no waveforms")
	}
	t.Logf("profile %d matched %d complete reports and %d quiet ticks (LT/RT/both/off %v)", profile, reports, len(drive)-reports, selectors)
}
