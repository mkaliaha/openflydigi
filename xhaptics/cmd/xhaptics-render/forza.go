// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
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
	port := flags.Int("port", 5300, "local Forza Data Out port")
	record := flags.String("record", "", "save accepted packets to a new file (requires -duration)")
	duration := flags.Duration("duration", 0, "stop listening after this duration")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if flags.NArg() != 0 || *port < 1 || *port > 65535 || *duration < 0 {
		return fmt.Errorf("expected a UDP port from 1 to 65535 and a nonnegative duration")
	}
	if *record != "" && *duration == 0 {
		return fmt.Errorf("-record requires a positive -duration")
	}
	var preview *racingPreview
	if *profile != "" {
		var err error
		preview, err = loadPreview(*profile, *preset)
		if err != nil {
			return err
		}
	} else if *binary || *preset != "balanced" {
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
	fmt.Fprintln(os.Stderr, "Waiting for Horizon Data Out on", conn.LocalAddr())
	var last time.Time
	var fresh bool
	var update func(forza.Frame, time.Duration)
	if preview != nil {
		update = preview.update
	}
	var counts [4]int
	var activeGrips int
	return forza.Receive(ctx, conn, trace, update, func(s forza.Snapshot) error {
		if preview != nil {
			record := preview.tick(s.Fresh)
			if *binary {
				_, err := os.Stdout.Write(record[:])
				return err
			}
			if record[0] >= 0x80 {
				idx := record[0] & 3
				if record[0]&4 == 0 {
					idx = 3
				}
				counts[idx]++
				for i := range 8 {
					if record[2+3*i] != 128 || record[3+3*i] != 128 {
						activeGrips++
						break
					}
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
		if preview != nil {
			status += fmt.Sprintf(" LT=%d RT=%d both=%d triggers-off=%d grips-active=%d", counts[0], counts[1], counts[2], counts[3], activeGrips)
		}
		_, err := fmt.Printf("accepted=%d rejected=%d %s\n", s.Accepted, s.Rejected, status)
		return err
	})
}

// A record is a 0x57 payload, or a marker padded with zeros.
// 0 stops playback and restores RAM. 1 skips a quiet tick without teardown.
type racingPreview struct {
	settings map[string]any
	samples  *forza.Samples
	mixer    *forza.Mixer
}

func loadPreview(path, preset string) (*racingPreview, error) {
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
	p := &racingPreview{settings: pkg.Profiles[preset], samples: samples}
	if _, err = forza.NewMixer(p.settings, p.samples); err != nil {
		return nil, err
	}
	return p, nil
}

func (p *racingPreview) update(m forza.Frame, now time.Duration) {
	if !m.Race {
		p.mixer = nil
		return
	}
	if p.mixer == nil {
		// Both inputs were validated at load time and remain immutable.
		p.mixer, _ = forza.NewMixer(p.settings, p.samples)
	}
	p.mixer.Update(m, now)
}

func (p *racingPreview) tick(fresh bool) (record [25]byte) {
	if !fresh {
		p.mixer = nil
	}
	if p.mixer == nil {
		return
	}
	payload, send := p.mixer.Tick()
	if !send {
		record[0] = 1
		return
	}
	return payload
}
