// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
)

// Only the parent opts in. Existing helpers continue to see the tabular
// listing and XH_STATS, and stdout stays binary during playback.
const eventVersion = 1

func eventsEnabled() bool { return os.Getenv("OPENFLYDIGI_XHAPTICS_EVENTS") == "1" }

type controlEvent struct {
	Version int    `json:"version"`
	Event   string `json:"event"`
	Serial  uint64 `json:"serial,omitempty"`
	Code    string `json:"code,omitempty"`
	Message string `json:"message,omitempty"`
	Status  *int   `json:"status,omitempty"`
	*levels
}

// Only the process owner and the meter writer may encode events, never
// the hop or motor loops. A line stays below the Linux PIPE_BUF limit.
func writeEvent(dst io.Writer, e controlEvent) {
	e.Version = eventVersion
	if len(e.Message) > 512 {
		e.Message = e.Message[:512]
	}
	if data, err := json.Marshal(e); err == nil {
		// pw-record shares stderr and may leave an unterminated warning.
		fmt.Fprintf(dst, "\nXH_EVENT %s\n", data)
	}
}

// Capture shutdown can be a normal game exit, but only after complete
// input reached the renderer. Other failures must remain distinguishable.
type captureEnded struct{ error }
type usageError struct{ error }

type lifecycle struct {
	active bool
}

func (l *lifecycle) start() {
	l.active = eventsEnabled()
	if l.active {
		writeEvent(os.Stderr, controlEvent{Event: "startup"})
	}
}

func (l *lifecycle) finish(err error) int {
	status := 0
	if err != nil && err != flag.ErrHelp {
		if _, ok := err.(usageError); ok {
			status = 2 // The flag parser already printed usage.
		} else {
			status = 1
			fmt.Fprintln(os.Stderr, "xhaptics-render:", err)
		}
		if l.active {
			code := "renderer"
			if _, ok := err.(captureEnded); ok {
				code = "capture_ended"
			}
			writeEvent(os.Stderr, controlEvent{Event: "failure", Code: code, Message: err.Error()})
		}
	}
	if l.active {
		writeEvent(os.Stderr, controlEvent{Event: "exit", Status: &status})
	}
	return status
}
