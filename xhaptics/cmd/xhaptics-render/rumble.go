// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

// A hidraw read returns one whole report. Keep the latest recognized packet,
// including a bad checksum, so corrupt input immediately releases the window.
type rumbleReport struct {
	received time.Time
	levels   xhaptics.RumbleSnapshot
}

type rumbleReader struct {
	latest atomic.Pointer[rumbleReport]
}

func (r *rumbleReader) accept(packet []byte, now time.Time) {
	if levels, ok := xhaptics.DecodeRumble(packet, 0); ok {
		r.latest.Store(&rumbleReport{now, levels})
	}
}

func (r *rumbleReader) read(src io.Reader) error {
	var buf [65]byte
	for {
		n, err := src.Read(buf[:])
		if err != nil {
			return fmt.Errorf("rumble reader: %w", err)
		}
		if n == 0 {
			return fmt.Errorf("rumble reader disconnected")
		}
		r.accept(buf[:n], time.Now())
	}
}

func (p *rumbleReport) snapshot(now time.Time) xhaptics.RumbleSnapshot {
	if p == nil {
		return xhaptics.RumbleSnapshot{}
	}
	return p.levels.AtAge(now.Sub(p.received).Microseconds())
}

type liveGrip struct {
	voice   *xhaptics.VoiceFilter
	audio   *xhaptics.StereoGrip
	fusion  *xhaptics.FusionGrip
	trigger *xhaptics.FusionTrigger
	reports rumbleReader
}

func loadFusion(profile xhaptics.GripProfile, path string, noGrips bool) (*xhaptics.FusionGrip, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var preset xhaptics.FusionConfig
	if err := json.Unmarshal(data, &preset); err != nil {
		return nil, fmt.Errorf("decode Fusion preset %s: %w", path, err)
	}
	if noGrips {
		return xhaptics.NewTriggerOnlyFusion(profile.AutoGain, preset)
	}
	// Explicit preview of the pinned default.json grip mix.
	return xhaptics.NewFusionGrip(profile, preset, 0.3, 0.8, 70)
}

func (g *liveGrip) run(ctx context.Context, fd int, serial uint64, duration time.Duration, preview *pressurePreview, dst io.Writer) error {
	if duration > 0 {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, duration)
		defer cancel()
	}
	if g.fusion == nil {
		return capture(ctx, serial, g, preview, dst)
	}

	// The Python owner passes a separate nonblocking, read-only hidraw open.
	// Never pass it on to pw-dump or pw-record.
	if err := syscall.SetNonblock(fd, true); err != nil {
		return fmt.Errorf("rumble descriptor: %w", err)
	}
	syscall.CloseOnExec(fd)
	file := os.NewFile(uintptr(fd), "rumble")
	if file == nil {
		return fmt.Errorf("invalid rumble descriptor")
	}
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	done := make(chan struct{})
	go func() {
		defer close(done)
		cancel(g.reports.read(file))
	}()
	var err error
	if serial == 0 {
		var stats liveStats
		stats, err = silent(ctx, g, preview, dst)
		fmt.Fprintln(os.Stderr, stats)
	} else {
		err = capture(ctx, serial, g, preview, dst)
	}
	cause := context.Cause(ctx)
	file.Close()
	<-done
	if cause != nil && cause != context.Canceled && cause != context.DeadlineExceeded {
		return cause
	}
	return err
}

// Pace silent stereo hops so Fusion can process live rumble without PipeWire.
func silent(ctx context.Context, grip *liveGrip, preview *pressurePreview, dst io.Writer) (liveStats, error) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	q := make(chan audioHop)
	go func() {
		defer close(q)
		const period = time.Duration(xhaptics.HopSize) * time.Second / xhaptics.SampleRate
		start := time.Now()
		var next uint64
		tick := time.NewTicker(period)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
			}
			// Skip missed deadlines instead of replaying a burst after a stall.
			now := time.Now()
			seq := max(next, uint64(max(1, now.Sub(start)/period)-1))
			next = seq + 1
			h := audioHop{seq: seq, report: grip.reports.latest.Load(), received: now}
			select {
			case <-ctx.Done():
				return
			case q <- h:
			}
		}
	}()
	return processHops(grip, q, dst, preview)
}
