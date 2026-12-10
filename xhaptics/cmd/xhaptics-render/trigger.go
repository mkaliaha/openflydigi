// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/binary"
	"fmt"
	"io"
	"math"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func loadTrigger(path, gamePath string) (*xhaptics.FusionTrigger, error) {
	game, err := readGame(gamePath)
	if err != nil {
		return nil, err
	}
	if !game.Trigger.Mix.Fusion.Enabled || !game.Trigger.Mix.Trigger.Enabled {
		return nil, fmt.Errorf("use -game-profile for disabled trigger sources")
	}
	return game.triggerMix(path)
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
