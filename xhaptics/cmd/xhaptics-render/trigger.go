// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func loadTrigger(path, gamePath string) (*xhaptics.FusionTrigger, error) {
	var profile xhaptics.TriggerProfile
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	if err = json.Unmarshal(trimProfileCommas(data), &profile); err != nil {
		return nil, fmt.Errorf("decode trigger preset: %w", err)
	}
	var game struct {
		Trigger struct {
			Mix struct {
				Trigger struct {
					Enabled bool
					Gain    *float32
				}
				Fusion struct {
					Enabled                       bool
					Gain, LeftWeight, RightWeight *float32
				}
				HandoverMs *float32
			}
		}
	}
	data, err = os.ReadFile(gamePath)
	if err != nil {
		return nil, err
	}
	if err = json.Unmarshal(trimProfileCommas(data), &game); err != nil {
		return nil, fmt.Errorf("decode trigger mix: %w", err)
	}
	m := game.Trigger.Mix
	f := m.Fusion
	if !m.Trigger.Enabled || !f.Enabled || m.Trigger.Gain == nil || f.Gain == nil || f.LeftWeight == nil || f.RightWeight == nil || m.HandoverMs == nil {
		return nil, fmt.Errorf("routing profile needs enabled trigger and Fusion sources, gains, weights and handoverMs")
	}
	return xhaptics.NewFusionTrigger(profile, xhaptics.TriggerMix{
		AudioGain: *m.Trigger.Gain, FusionGain: *f.Gain, HandoverMs: *m.HandoverMs,
		LeftWeight: *f.LeftWeight, RightWeight: *f.RightWeight,
	})
}

// One mask covers eight ticks. Keep the 10/11/11 hop boundaries out of the
// wire format so queue drops cannot move a selector onto the wrong samples.
type motorPackets struct {
	raw   [5 + 8*12]byte
	count int
}

func (p *motorPackets) push(dst io.Writer, frame xhaptics.RoutedMotorFrame) error {
	if p.count == 0 {
		copy(p.raw[:], "XH01")
		p.raw[4] = byte(frame.Enabled)
	} else if p.raw[4] != byte(frame.Enabled) {
		return fmt.Errorf("motor enables changed inside a packet")
	}
	offset := 5 + 12*p.count
	for _, v := range [...]float32{frame.Trigger, frame.Grips.Left, frame.Grips.Right} {
		binary.LittleEndian.PutUint32(p.raw[offset:], math.Float32bits(v))
		offset += 4
	}
	p.count++
	if p.count < 8 {
		return nil
	}
	p.count = 0
	n, err := dst.Write(p.raw[:])
	if err == nil && n != len(p.raw) {
		return io.ErrShortWrite
	}
	return err
}
