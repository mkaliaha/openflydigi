// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

type pressurePreview struct {
	router *xhaptics.MotorRouter
	input  xhaptics.MotorControls
}

func loadPressurePreview(path string, left, right int) (*pressurePreview, error) {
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
	const channels = xhaptics.LeftTrigger | xhaptics.RightTrigger | xhaptics.LeftGrip | xhaptics.RightGrip
	router, err := xhaptics.NewMotorRouter(*profile.Runtime, channels)
	if err != nil {
		return nil, err
	}
	return &pressurePreview{router, xhaptics.MotorControls{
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
