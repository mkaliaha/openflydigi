// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics/forza"
)

// forzaMonitor checks Data Out without opening a controller or PipeWire.
func forzaMonitor(args []string) error {
	flags := flag.NewFlagSet("forza-monitor", flag.ContinueOnError)
	profile := flags.String("profile", "", "installed racing JSON for motor preview")
	preset := flags.String("preset", "balanced", "balanced or enhanced")
	binary := flags.Bool("motor-stream", false, "emit 25-byte waveform records on stdout (requires -profile)")
	acknowledge := flags.Bool("motor-ack", false, "wait for the HID sender to acknowledge each output record on stdin")
	rotary := flags.Bool("rotary-grips", false, "use the trigger-only waveform routing for rotary grips")
	port := flags.Int("port", 5300, "local Forza Data Out port")
	record := flags.String("record", "", "save accepted packets to a new file (requires -duration)")
	duration := flags.Duration("duration", 0, "stop listening after this duration")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if flags.NArg() != 0 || *port < 1 || *port > 65535 || *duration < 0 {
		return fmt.Errorf("expected a UDP port from 1 to 65535 and a nonnegative duration")
	}
	if *acknowledge && !*binary {
		return fmt.Errorf("-motor-ack requires -motor-stream")
	}
	if *record != "" && *duration == 0 {
		return fmt.Errorf("-record requires a positive -duration")
	}
	var mixer *forza.Mixer
	if *profile != "" {
		var err error
		mixer, err = loadPreview(*profile, *preset)
		if err != nil {
			return err
		}
	} else if *binary || *rotary || *preset != "balanced" {
		return fmt.Errorf("motor preview needs -profile")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if *duration > 0 {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, *duration)
		defer cancel()
	}
	conn, err := forza.Listen(*port)
	if err != nil {
		return err
	}
	defer conn.Close()
	var trace io.Writer
	if *record != "" {
		file, err := os.OpenFile(*record, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if err != nil {
			return err
		}
		defer file.Close()
		trace = file
	}
	var last time.Time
	var fresh bool
	var update func(forza.Frame, time.Duration)
	if mixer != nil {
		update = mixer.Update
	}
	var counts [4]int
	var activeGrips int
	var ack io.Reader
	if *acknowledge {
		// Opening the inherited pipe as a pollable file lets cancellation
		// interrupt a wait when the sender is stopped or slow to return.
		input, err := os.Open("/dev/stdin")
		if err != nil {
			return err
		}
		defer input.Close()
		cancelRead := context.AfterFunc(ctx, func() { input.Close() })
		defer cancelRead()
		ack = input
	}
	fmt.Fprintln(os.Stderr, "Waiting for Horizon Data Out on", conn.LocalAddr())
	if eventsEnabled() {
		writeEvent(os.Stderr, controlEvent{Event: "waiting"})
	}
	err = forza.ReceiveWithOutput(ctx, conn, trace, update, func(s forza.Snapshot) func() error {
		if mixer != nil {
			tick := mixer.Step(s.Elapsed, !*rotary)
			record := tick.Payload
			if *binary {
				return func() error { return writeRacingTick(os.Stdout, ack, tick, s.Fresh && s.Frame.Race) }
			}
			if tick.Send {
				idx := record[0] & 3
				if record[0]&4 == 0 {
					idx = 3
				}
				counts[idx]++
				if hasActiveGrip(record) {
					activeGrips++
				}
			}
		}
		if fresh == s.Fresh && time.Since(last) < time.Second {
			return nil
		}
		fresh, last = s.Fresh, time.Now()
		m := s.Frame
		status := "waiting"
		if s.Fresh {
			status = fmt.Sprintf("race=%t speed=%.1fkm/h rpm=%.0f gear=%d accel=%d brake=%d", m.Race, m.SpeedKMH, m.RPM, m.Gear, m.Accel, m.Brake)
		}
		if mixer != nil {
			status += fmt.Sprintf(" LT=%d RT=%d both=%d triggers-off=%d grips-active=%d", counts[0], counts[1], counts[2], counts[3], activeGrips)
		}
		return func() error {
			_, err := fmt.Printf("accepted=%d rejected=%d %s\n", s.Accepted, s.Rejected, status)
			return err
		}
	})
	if ctx.Err() != nil && errors.Is(err, os.ErrClosed) {
		return nil
	}
	return err
}

func hasActiveGrip(record [25]byte) bool {
	for i := range 8 {
		if record[0]&0x08 != 0 && record[2+3*i] != 128 || record[0]&0x10 != 0 && record[3+3*i] != 128 {
			return true
		}
	}
	return false
}

// One pipe write carries the ordered mode command and waveform for a tick.
func writeRacingTick(w io.Writer, ack io.Reader, tick forza.MotorTick, driving bool) error {
	var records [50]byte
	n := 0
	switch tick.Mode {
	case forza.Realtime, forza.NativeWater:
		// 0 is the legacy restore marker, 1 is a quiet heartbeat.
		records[0] = byte(tick.Mode) + 1
		n = 25
	}
	if tick.Send {
		copy(records[n:], tick.Payload[:])
		n += 25
	}
	if n == 0 {
		records[0] = 1
		if !driving {
			records[0] = 4 // Waiting for Data Out; keep controller ownership.
		}
		n = 25
	}
	written, err := w.Write(records[:n])
	if err != nil {
		return err
	}
	if written != n {
		return io.ErrShortWrite
	}
	if ack != nil {
		// 1ede90 submits every 33-byte HID report synchronously before
		// the next motor tick. The sender confirms each completed record.
		var replies [2]byte
		reports := n / 25
		if _, err := io.ReadFull(ack, replies[:reports]); err != nil {
			return fmt.Errorf("Horizon HID sender acknowledgement: %w", err)
		}
		for _, reply := range replies[:reports] {
			if reply != 1 {
				return fmt.Errorf("unexpected Horizon HID sender acknowledgement %x", reply)
			}
		}
	}
	return nil
}

func loadPreview(path, preset string) (*forza.Mixer, error) {
	if preset != "balanced" && preset != "enhanced" {
		return nil, fmt.Errorf("unknown racing preset %q", preset)
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	raw, err := io.ReadAll(io.LimitReader(file, 1<<20+1))
	if err != nil {
		return nil, err
	}
	var pkg struct {
		GameID   string
		Version  int
		Profiles map[string]map[string]any
	}
	if len(raw) > 1<<20 || json.Unmarshal(raw, &pkg) != nil || pkg.Version != 53 ||
		(pkg.GameID != "444" && pkg.GameID != "268" && pkg.GameID != "3230") {
		return nil, fmt.Errorf("invalid Horizon racing profile %q", path)
	}
	bank, err := os.Open(filepath.Join(filepath.Dir(path), "samples.bin"))
	if err != nil {
		return nil, fmt.Errorf("refresh tools/fetch-configs --xhaptics: %w", err)
	}
	defer bank.Close()
	samples, err := forza.ReadSamples(bank)
	if err != nil {
		return nil, err
	}
	return forza.NewMixer(pkg.Profiles[preset], samples)
}
