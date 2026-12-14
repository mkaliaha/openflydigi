// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
	"github.com/mkaliaha/openflydigi/xhaptics/forza"
)

// The Python player consumes these same records, including mode boundaries.
func TestPlaybackGolden(t *testing.T) {
	var golden struct{ Fusion, Horizon []string }
	raw, err := os.ReadFile("testdata/playback.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &golden); err != nil {
		t.Fatal(err)
	}

	var out bytes.Buffer
	var packets motorPackets
	for _, frame := range []xhaptics.RoutedMotorFrame{
		{Enabled: 13, Trigger: .25, Grips: xhaptics.GripMotorFrame{Left: -.5, Right: .75}},
		{Enabled: 14, Trigger: -.5, Grips: xhaptics.GripMotorFrame{Left: .5, Right: -.75}},
		{Enabled: 15, Trigger: 1, Grips: xhaptics.GripMotorFrame{Left: -1, Right: .125}},
		{},
	} {
		for range 8 {
			if err := packets.push(&out, frame); err != nil {
				t.Fatal(err)
			}
		}
	}
	if got := hex.EncodeToString(out.Bytes()); got != strings.Join(golden.Fusion, "") {
		t.Errorf("Fusion stream differs from the Python fixture: %s", got)
	}

	out.Reset()
	ack := bytes.NewReader(bytes.Repeat([]byte{1}, len(golden.Horizon)))
	for index, tick := range []forza.MotorTick{
		{}, {Mode: forza.Realtime, Send: true, Payload: [25]byte{0x9d}},
		{}, {Mode: forza.NativeWater}, {Mode: forza.Realtime, Send: true, Payload: [25]byte{0x9e}},
	} {
		if tick.Send {
			for j := range 24 {
				tick.Payload[j+1] = byte(j)
			}
		}
		if err := writeRacingTick(&out, ack, tick, index != 0); err != nil {
			t.Fatal(err)
		}
	}
	if got := hex.EncodeToString(out.Bytes()); ack.Len() != 0 || got != strings.Join(golden.Horizon, "") {
		t.Errorf("Horizon stream differs from the Python fixture: %s, %d unread ACKs", got, ack.Len())
	}
}

// Opt-in wall-clock measurement. CI checks the exact simulated schedule in
// tests/test_playback_workload.py independently of host scheduling jitter.
func TestPacedPlayback(t *testing.T) {
	if os.Getenv("XHAPTICS_TEST_PACED") != "1" {
		t.Skip("set XHAPTICS_TEST_PACED=1 for a synthetic pacing sample")
	}
	const hops = 300
	q := make(chan audioHop, 4)
	grip := testFusion(t)
	router, err := xhaptics.NewMotorRouter(xhaptics.MotorRoutingConfig{}, gripChannels)
	if err != nil {
		t.Fatal(err)
	}
	controls := new(liveControls)
	controls.latest.Store(&controlState{held: true})
	preview := &pressurePreview{router: router, controls: controls}
	var source audioHop
	for i := range hopBytes / 8 {
		binary.LittleEndian.PutUint32(source.raw[8*i:], math.Float32bits(float32(math.Sin(float64(i)*.15))))
	}

	// One hop every 512 samples at 48 kHz. A hop emits 1, 1, 2 packets
	// cyclically. Report lag against hop arrival, not a fictional 8 ms
	// interval between the two packets emitted by the same hop.
	done := make(chan int, 1)
	stop := make(chan struct{})
	defer close(stop)
	dst := pacedOutput{start: time.Now()}
	go func(start time.Time) {
		defer close(q)
		high := 0
		for seq := range uint64(hops) {
			due := start.Add(hopTime(int(seq)))
			time.Sleep(time.Until(due))
			source.seq, source.received = seq, time.Now()
			select {
			case <-stop:
				return
			case q <- source:
			}
			high = max(high, len(q))
		}
		done <- high
	}(dst.start)
	stats, err := processHops(grip, q, &dst, preview)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("peak queued=%d packets=%d beyond 8ms=%d %s", <-done, dst.packets, dst.missed, stats)
	if stats.hops != hops || dst.packets != 400 {
		t.Fatalf("incomplete run: %s", stats)
	}
}

func hopTime(seq int) time.Duration { return time.Duration(seq) * 512 * time.Second / 48000 }

type pacedOutput struct {
	start           time.Time
	packets, missed int
}

func (p *pacedOutput) Write(data []byte) (int, error) {
	if len(data) != 101 || string(data[:4]) != "XH01" {
		return 0, fmt.Errorf("non-Fusion output")
	}
	hop := (p.packets/4)*3 + min(2, p.packets%4)
	if time.Since(p.start)-hopTime(hop) >= 8*time.Millisecond {
		p.missed++
	}
	p.packets++
	return len(data), nil
}
