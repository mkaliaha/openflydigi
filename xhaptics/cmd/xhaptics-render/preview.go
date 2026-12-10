// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"sync/atomic"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

const (
	gripChannels    = xhaptics.LeftGrip | xhaptics.RightGrip
	triggerChannels = xhaptics.LeftTrigger | xhaptics.RightTrigger
)

type pressurePreview struct {
	pressure *atomic.Uint32
	controls *liveControls
	router   *xhaptics.MotorRouter
	input    xhaptics.MotorControls
}

func loadPressurePreview(path string, left, right int, channels xhaptics.MotorChannels) (*pressurePreview, error) {
	if left < 0 || left > 255 || right < 0 || right > 255 {
		return nil, fmt.Errorf("trigger pressures must be in 0–255")
	}
	if path == "" {
		if left != 0 || right != 0 {
			return nil, fmt.Errorf("held trigger pressure requires -routing-profile")
		}
		return nil, nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var profile struct{ Runtime *xhaptics.MotorRoutingConfig }
	// Some bundled game profiles have trailing commas, including test.json.
	// Leave quoted strings and offsets for JSON syntax errors intact.
	data = trimProfileCommas(data)
	if err := json.Unmarshal(data, &profile); err != nil {
		return nil, fmt.Errorf("decode routing profile %s: %w", path, err)
	}
	if profile.Runtime == nil {
		return nil, fmt.Errorf("missing runtime settings in %s", path)
	}
	router, err := xhaptics.NewMotorRouter(*profile.Runtime, channels)
	if err != nil {
		return nil, err
	}
	return &pressurePreview{router: router, input: xhaptics.MotorControls{
		InputAvailable: true, LeftPressure: uint8(left), RightPressure: uint8(right),
	}}, nil
}

func trimProfileCommas(data []byte) []byte {
	data = bytes.TrimPrefix(data, []byte{0xef, 0xbb, 0xbf})
	quoted := false
	var last byte
	for i := 0; i < len(data); i++ {
		c := data[i]
		if quoted && c == '\\' {
			i++
			continue
		}
		if c == '"' {
			quoted = !quoted
		}
		if quoted || c == ' ' || c == '\n' || c == '\r' || c == '\t' {
			continue
		}
		if c == ',' && last != '[' && last != '{' && last != ',' {
			tail := bytes.TrimLeft(data[i+1:], " \t\r\n")
			if len(tail) > 0 && (tail[0] == '}' || tail[0] == ']') {
				data[i] = ' '
			}
		}
		last = c
	}
	return data
}

// Each update is one unsigned left/right byte pair from the session owner.
func readPressure(src io.Reader, pressure *atomic.Uint32) {
	var pair [2]byte
	for {
		if _, err := io.ReadFull(src, pair[:]); err != nil {
			return
		}
		pressure.Store(uint32(pair[0]) | uint32(pair[1])<<8)
	}
}

// Live grip sessions receive LT, RT and activity together. A held control
// stays active even if evdev sends no further changes. Only release starts
// the hold timer. Pressure changes below the activity threshold leave it alone.
type controlState struct {
	left, right byte
	held        bool
	released    time.Time
}

type liveControls struct {
	latest atomic.Pointer[controlState]
}

func (c *liveControls) read(src io.Reader) {
	var record [3]byte
	var released time.Time
	for {
		if _, err := io.ReadFull(src, record[:]); err != nil {
			return
		}
		if record[2] == 2 {
			released = time.Now()
		}
		c.latest.Store(&controlState{record[0], record[1], record[2] == 1, released})
	}
}

func (c *liveControls) snapshot(input *xhaptics.MotorControls, now time.Time) {
	state := c.latest.Load()
	input.InputAvailable = state != nil
	if state == nil {
		return
	}
	input.LeftPressure, input.RightPressure = state.left, state.right
	// Rebase at release. Zero is reserved for a pad with no activity yet.
	input.NowMs, input.LastActivityMs = 1, 0
	if state.held {
		input.LastActivityMs = 1
	} else if !state.released.IsZero() {
		input.LastActivityMs = 1
		input.NowMs += uint64(max(0, now.Sub(state.released).Milliseconds()))
	}
}
