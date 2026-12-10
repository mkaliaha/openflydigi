// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"fmt"
	"io"
	"math"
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

// A slow diagnostics reader may miss a window. Never block the audio loop.
type meters struct {
	levels
	next    time.Time
	reports chan levels
	done    chan struct{}
}

func newMeters(dst io.Writer) *meters {
	m := &meters{reports: make(chan levels, 1), done: make(chan struct{})}
	go func() {
		defer close(m.done)
		for sample := range m.reports {
			data, err := json.Marshal(sample)
			if err == nil {
				fmt.Fprintf(dst, "XH_STATS %s\n", data)
			}
		}
	}()
	return m
}

func (m *meters) update(now time.Time, input float64, routed []xhaptics.RoutedMotorFrame, voice bool) {
	m.record(input, routed, voice)
	if m.next.IsZero() {
		m.next = now.Add(time.Second)
	} else if !now.Before(m.next) {
		select {
		case m.reports <- m.levels:
		default:
		}
		m.levels = levels{}
		m.next = time.Time{}
	}
}

func (m *meters) close() {
	if !m.next.IsZero() {
		m.reports <- m.levels
	}
	close(m.reports)
	<-m.done
}
