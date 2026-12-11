// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics/forza"
)

type horizonReceipt struct {
	Time     time.Duration
	Packet   []byte
	Accepted bool
}

// Replay at the same receipt and output times. Compare decisions to emit as
// well as bytes: a neutral packet, a quiet tick and teardown are different.
func TestHorizonEffectTrace(t *testing.T) {
	path := os.Getenv("FORZA_EFFECT_TRACE")
	if path == "" {
		t.Skip("run tools/trace-xhaptics-forza")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var trace struct {
		Game     string
		Rotary   bool
		Samples  []byte
		Profiles []struct {
			Name     string
			Settings map[string]any
			Cases    []struct {
				Name      string
				Labels    [][]string
				Decisions []string
				Ticks     []struct {
					horizonReceipt
					Packets []horizonReceipt
					Reports [][]byte
				}
			}
		}
	}
	if err := json.Unmarshal(raw, &trace); err != nil {
		t.Fatal(err)
	}
	if len(trace.Profiles) != 2 || trace.Profiles[0].Name != "balanced" || trace.Profiles[1].Name != "enhanced" {
		t.Fatal("expected Balanced and Enhanced reference profiles")
	}
	bank, err := forza.ReadSamples(bytes.NewReader(trace.Samples))
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range trace.Profiles {
		if len(profile.Cases) == 0 {
			t.Fatalf("no reference cases for %s", profile.Name)
		}
		for _, c := range profile.Cases {
			t.Run(trace.Game+"/"+profile.Name+"/"+c.Name, func(t *testing.T) {
				if len(c.Labels) != 6 || len(c.Ticks) == 0 {
					t.Fatal("incomplete trace")
				}
				t.Logf("grip candidates %v, rendered %v, LT %v, RT %v, active LT/RT loops %v/%v, other pedal decisions %v",
					c.Labels[0], c.Labels[1], c.Labels[2], c.Labels[3], c.Labels[4], c.Labels[5], c.Decisions)
				mixer, err := forza.NewMixer(profile.Settings, bank)
				if err != nil {
					t.Fatal(err)
				}
				var stream forza.Stream

				var mismatch, accepted, emit, mode, mask, triggers, grips int
				first := -1
				for i, tick := range c.Ticks {
					badInput := false
					receipts := tick.Packets
					if tick.Packet != nil {
						receipts = []horizonReceipt{tick.horizonReceipt}
					}
					for _, receipt := range receipts {
						now := time.Unix(0, int64(receipt.Time))
						ok := stream.Push(receipt.Packet, now)
						badInput = badInput || ok != receipt.Accepted
						if ok {
							frame, _ := stream.Latest(now)
							mixer.Update(frame, receipt.Time)
						}
					}
					tickResult := mixer.Step(tick.Time, !trace.Rotary)
					got, send := tickResult.Payload, tickResult.Send
					var want []byte
					var controls []byte
					for _, r := range tick.Reports {
						if len(r) != 33 {
							t.Fatalf("tick %d: unexpected report size %d", i, len(r))
						}
						switch r[3] {
						case 0x53:
							if r[4] < 2 || r[4] > 28 {
								t.Fatalf("tick %d: invalid mode report %x", i, r)
							}
							controls = append(controls, r[4:3+int(r[4])]...)
						case 0x57:
							if want != nil {
								t.Fatalf("tick %d: more than one waveform", i)
							}
							want = r[5:30]
						default:
							t.Fatalf("tick %d: unclassified command %x", i, r[3])
						}
					}
					// The engine changes the trigger mode on all supported pads.
					// The separate linear-grip setup is capability gated.
					startModes, waterModes := "070102030640", "05010200"
					if !trace.Rotary {
						startModes += "070112024000"
						waterModes += "05011200"
					}
					waterModes += "0601120140"
					var wantMode forza.ModeChange
					switch fmt.Sprintf("%x", controls) {
					case "":
					case startModes:
						wantMode = forza.Realtime
					case waterModes:
						wantMode = forza.NativeWater
					default:
						t.Fatalf("tick %d: unexpected mode sequence %x", i, controls)
					}
					badMode := tickResult.Mode != wantMode
					badEmit := send != (want != nil)
					var badMask, badTrigger, badGrip bool
					if send && want != nil {
						badMask = got[0] != want[0]
						for j := 1; j < 25; j += 3 {
							badTrigger = badTrigger || got[j] != want[j]
							badGrip = badGrip || got[j+1] != want[j+1] || got[j+2] != want[j+2]
						}
					}
					if badInput {
						accepted++
					}
					if badMode {
						mode++
					}
					if badEmit {
						emit++
					}
					if badMask {
						mask++
					}
					if badTrigger {
						triggers++
					}
					if badGrip {
						grips++
					}
					if badInput || badMode || badEmit || badMask || badTrigger || badGrip {
						mismatch++
						if first < 0 {
							first = i
							t.Logf("first difference at %v: Go record %x, Windows waveform %x, mode reports %x",
								tick.Time, got, want, controls)
						}
					}
				}
				line := fmt.Sprintf("%d/%d differing ticks; first=%d input=%d start/stop=%d emit=%d mask=%d trigger=%d grips=%d",
					mismatch, len(c.Ticks), first, accepted, mode, emit, mask, triggers, grips)
				if mismatch > 0 {
					t.Error(line)
				} else {
					t.Log(line)
				}
			})
		}
	}
}

func TestRacingMonitorCountsEnabledGrips(t *testing.T) {
	for _, tt := range []struct {
		control, left, right byte
		active               bool
	}{
		{0x85, 255, 0, false},   // Rotary output carries both grip columns.
		{0x88, 128, 255, false}, // Disabled right grip.
		{0x90, 0, 128, false},   // Disabled left grip.
		{0x88, 127, 128, true},  // Left grip only.
		{0x90, 128, 129, true},  // Right grip only.
		{0x9d, 128, 128, false}, // Trigger only, both grips silent.
		{0x9d, 255, 0, true},
	} {
		var record [25]byte
		record[0] = tt.control
		for i := range 8 {
			record[1+3*i], record[2+3*i], record[3+3*i] = 255, 128, 128
		}
		record[23], record[24] = tt.left, tt.right
		if got := hasActiveGrip(record); got != tt.active {
			t.Errorf("control %02x, grips %d/%d: got %t, want %t", tt.control, tt.left, tt.right, got, tt.active)
		}
	}
}

func TestRacingPipeRecords(t *testing.T) {
	payload := [25]byte{0x85, 0x7f}
	for _, c := range []struct {
		tick    forza.MotorTick
		driving bool
		want    []byte
	}{
		{forza.MotorTick{}, false, []byte{4}},
		{forza.MotorTick{}, true, []byte{1}},
		{forza.MotorTick{Mode: forza.NativeWater}, true, []byte{3}},
		{forza.MotorTick{Mode: forza.Realtime, Send: true, Payload: payload}, true, []byte{2, 0x85}},
		{forza.MotorTick{Send: true, Payload: payload}, true, []byte{0x85}},
	} {
		var buf bytes.Buffer
		if err := writeRacingTick(&buf, nil, c.tick, c.driving); err != nil {
			t.Fatal(err)
		}
		var want []byte
		for _, marker := range c.want {
			record := [25]byte{marker}
			if marker == payload[0] {
				record = payload
			}
			want = append(want, record[:]...)
		}
		if !bytes.Equal(buf.Bytes(), want) {
			t.Fatalf("%x, want %x", buf.Bytes(), want)
		}
	}
}

func TestRacingTickWaitsForEveryRecord(t *testing.T) {
	tick := forza.MotorTick{Mode: forza.Realtime, Send: true, Payload: [25]byte{0x85}}
	for _, c := range []struct {
		replies []byte
		ok      bool
	}{
		{[]byte{1, 1}, true}, {[]byte{1}, false}, {[]byte{1, 0}, false},
	} {
		var output bytes.Buffer
		err := writeRacingTick(&output, bytes.NewReader(c.replies), tick, true)
		if (err == nil) != c.ok || output.Len() != 50 {
			t.Errorf("replies %x: %v, %d bytes written", c.replies, err, output.Len())
		}
	}
}
