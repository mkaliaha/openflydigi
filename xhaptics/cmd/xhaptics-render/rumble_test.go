// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"syscall"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func testFusionConfig() xhaptics.FusionConfig {
	profile := testProfile()
	c := xhaptics.FusionConfig{Enabled: true, OutputGainLeft: 1, OutputGainRight: 1, SupplementGain: 1, MismatchRatio: 1, Mapper: profile.Mapper}
	c.Window.AttackLeftMs, c.Window.AttackRightMs = 3, 3
	c.Window.ReleaseLeftMs, c.Window.ReleaseRightMs = 5, 5
	c.Target.Left.Gamma, c.Target.Right.Gamma = 1, 1
	c.Carriers.Left.LowHz, c.Carriers.Left.MidHz = 60, 80
	c.Carriers.Right.MidHz, c.Carriers.Right.HighHz = 80, 180
	return c
}

func testFusion(t *testing.T) *liveGrip {
	t.Helper()
	g, err := xhaptics.NewFusionGrip(testProfile(), testFusionConfig(), .3, .8, 70)
	if err != nil {
		t.Fatal(err)
	}
	return &liveGrip{fusion: g}
}

func TestRumbleReader(t *testing.T) {
	var r rumbleReader
	packet, _ := hex.DecodeString("5aa5fc0b00613a00ff01000000a2")
	status, _ := hex.DecodeString("5aa5fc080103010100000a")
	now := time.Now()
	r.accept(packet, now)
	r.accept(status, now.Add(time.Second))
	r.accept(packet[:13], now.Add(time.Second))
	for _, age := range []int64{-1, 0, 250000, 250001} {
		got := r.latest.Load().snapshot(now.Add(time.Duration(age) * time.Microsecond))
		fresh := age >= 0 && age <= 250000
		if got.Left != 24929 || got.Right != 14906 || got.Fresh != fresh || got.Checksum != fresh {
			t.Fatalf("age %d: %+v", age, got)
		}
	}
	packet[13] ^= 1
	r.accept(packet, now)
	if got := r.latest.Load().snapshot(now); !got.Fresh || got.Checksum {
		t.Fatalf("corrupt update retained rumble: %+v", got)
	}
}

func TestLiveFusionHopSnapshot(t *testing.T) {
	g := testFusion(t)
	packet, _ := hex.DecodeString("5aa5fc0b00613a00ff01000000a2")
	zero, _ := hex.DecodeString("5aa5fc0b0000000002040000000d")
	g.reports.accept(packet, time.Now())
	q := make(chan audioHop, 3)
	if err := readHops(bytes.NewReader(make([]byte, 3*hopBytes)), q, &g.reports); err != nil {
		t.Fatal(err)
	}
	// A later zero must not overwrite the reports attached to queued hops.
	g.reports.accept(zero, time.Now())
	var output bytes.Buffer
	router, err := xhaptics.NewMotorRouter(xhaptics.MotorRoutingConfig{TriggerMixFullPct: 20, TriggerMixCurve: 1}, xhaptics.LeftGrip|xhaptics.RightGrip)
	if err != nil {
		t.Fatal(err)
	}
	preview := &pressurePreview{router: router}
	stats, err := processHops(g, q, &output, preview)
	if err != nil || !preview.input.FusionActive || stats.peak[0] == 0 || stats.peak[1] == 0 || output.Len() != 32*8 {
		t.Fatalf("active %v %v %v", preview.input, stats, err)
	}
	for _, report := range []*rumbleReport{nil, g.reports.latest.Load(), {received: time.Now().Add(-time.Second), levels: xhaptics.RumbleSnapshot{Fresh: true, Checksum: true, Left: 65535}}} {
		q = make(chan audioHop, 1)
		q <- audioHop{seq: 5, received: time.Now(), report: report}
		close(q)
		stats, err = processHops(g, q, io.Discard, preview)
		if err != nil || preview.input.FusionActive || stats.resets != 1 || stats.peak != [2]float64{} {
			t.Fatalf("after gap: %v %v", stats, err)
		}
	}
}

func TestRumbleDisconnectStopsSilentCapture(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer r.Close()
	fd, err := syscall.Dup(int(r.Fd()))
	if err != nil {
		t.Fatal(err)
	}
	w.Close()
	err = testFusion(t).run(context.Background(), fd, 0, time.Second, nil, io.Discard)
	if !errors.Is(err, io.EOF) {
		t.Fatalf("disconnect: %v", err)
	}
}

// Stop as soon as the live reader has driven a non-silent block. The pipe
// stays open and idle, so shutdown must also interrupt the pending read.
type stopOnOutput struct {
	cancel context.CancelFunc
	heard  bool
}

func (s *stopOnOutput) Write(b []byte) (int, error) {
	if !bytes.Equal(b, make([]byte, len(b))) {
		s.heard = true
		s.cancel()
	}
	return len(b), nil
}

func TestSilentCaptureWithLiveReport(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer r.Close()
	defer w.Close()
	packet, _ := hex.DecodeString("5aa5fc0b00613a00ff01000000a2")
	if _, err = w.Write(packet); err != nil {
		t.Fatal(err)
	}
	fd, err := syscall.Dup(int(r.Fd()))
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	dst := &stopOnOutput{cancel: cancel}
	if err = testFusion(t).run(ctx, fd, 0, 2*time.Second, nil, dst); err != nil || !dst.heard {
		t.Fatalf("live report: heard=%v err=%v", dst.heard, err)
	}
}
