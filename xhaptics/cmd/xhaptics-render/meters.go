// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

type levels struct {
	Input    float64 `json:"input"`
	Grips    float64 `json:"gripPeak"`
	Triggers float64 `json:"triggerPeak"`
	Voice    bool    `json:"voice"`
}

func (l *levels) record(input float64, routed []xhaptics.RoutedMotorFrame, voice bool) {
	l.Input = max(l.Input, input)
	l.Voice = voice
	for _, f := range routed {
		if f.Enabled&xhaptics.LeftGrip != 0 {
			l.Grips = max(l.Grips, math.Abs(float64(f.Grips.Left)))
		}
		if f.Enabled&xhaptics.RightGrip != 0 {
			l.Grips = max(l.Grips, math.Abs(float64(f.Grips.Right)))
		}
		if f.Enabled&(xhaptics.LeftTrigger|xhaptics.RightTrigger) != 0 {
			l.Triggers = max(l.Triggers, math.Abs(float64(f.Trigger)))
		}
	}
}

type meterReport struct {
	capture *playback
	sample  levels
}

// A slow diagnostics reader may miss a window. Never block the audio loop.
type meters struct {
	levels
	next    time.Time
	capture *playback
	measure bool
	reports chan meterReport
	done    chan struct{}
}

func newMeters(dst io.Writer, source *playback) *meters {
	structured := eventsEnabled()
	measure := structured || os.Getenv("OPENFLYDIGI_XHAPTICS_STATS") == "1"
	if source == nil && !measure {
		return nil
	}
	m := &meters{capture: source, measure: measure, reports: make(chan meterReport, 1), done: make(chan struct{})}
	go func() {
		defer close(m.done)
		for item := range m.reports {
			if target := item.capture; target != nil {
				if structured {
					writeEvent(dst, controlEvent{Event: "capture_ready", Serial: target.Serial})
				}
				fmt.Fprintf(dst, "Capturing %q (serial %d)\n", target.App, target.Serial)
				continue
			}
			if structured {
				writeEvent(dst, controlEvent{Event: "levels", levels: &item.sample})
				continue
			}
			data, err := json.Marshal(item.sample)
			if err == nil {
				fmt.Fprintf(dst, "XH_STATS %s\n", data)
			}
		}
	}()
	return m
}

func (m *meters) update(now time.Time, input float64, routed []xhaptics.RoutedMotorFrame, voice bool) {
	// Announce a live capture only on the first complete, processed hop.
	// The first update owns the initially empty channel. Silence is valid.
	if m.capture != nil {
		m.reports <- meterReport{capture: m.capture}
		m.capture = nil
	}
	if !m.measure {
		return
	}
	m.record(input, routed, voice)
	if m.next.IsZero() {
		m.next = now.Add(time.Second)
	} else if !now.Before(m.next) {
		select {
		case m.reports <- meterReport{sample: m.levels}:
		default:
		}
		m.levels = levels{}
		m.next = time.Time{}
	}
}

func (m *meters) close() {
	if !m.next.IsZero() {
		m.reports <- meterReport{sample: m.levels}
	}
	close(m.reports)
	<-m.done
}
