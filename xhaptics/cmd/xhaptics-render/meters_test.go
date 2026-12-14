// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func TestMeterWindows(t *testing.T) {
	var out bytes.Buffer
	t.Setenv("OPENFLYDIGI_XHAPTICS_EVENTS", "")
	t.Setenv("OPENFLYDIGI_XHAPTICS_STATS", "1")
	m := newMeters(&out, nil)
	now := time.Now()
	frames := []xhaptics.RoutedMotorFrame{
		{Enabled: xhaptics.LeftGrip, Grips: xhaptics.GripMotorFrame{Left: -.5, Right: 1}, Trigger: 1},
		{Enabled: xhaptics.RightTrigger, Trigger: -.25},
	}
	m.update(now, .75, frames, false)
	m.update(now.Add(time.Second), .1, nil, true)
	m.update(now.Add(2*time.Second), .125, nil, false)
	m.close()
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 2 {
		t.Fatal(lines)
	}
	for i, want := range []levels{{.75, .5, .25, true}, {.125, 0, 0, false}} {
		var got levels
		data, ok := strings.CutPrefix(lines[i], "XH_STATS ")
		if !ok || json.Unmarshal([]byte(data), &got) != nil || got != want {
			t.Fatalf("unexpected report %s", lines[i])
		}
	}
}
