// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Package forza handles Forza Horizon Data Out and xHaptics racing output.
package forza

import (
	"encoding/binary"
	"math"
	"time"
)

// Frame contains the Horizon dash fields used by the racing engine.
// Wheel arrays are ordered front left, front right, rear left, rear right.
type Frame struct {
	Race                                 bool
	Timestamp                            uint32
	MaxRPM, IdleRPM, RPM, SpeedKMH       float32
	RPMRatio                             float64
	Accel, Brake, Handbrake, Gear        byte
	Drive, Class, Performance, Cylinders int32
	Ordinal                              int32
	Impact                               [2]float32

	Acceleration, Velocity, AngularVelocity, Position [3]float32
	Suspension, SlipRatio, Rotation, Puddle           [4]float32
	Surface, SlipAngle, CombinedSlip, Travel          [4]float32
	RumbleStrip                                       [4]bool
}

// Decode accepts the Horizon dash layout, including extensions after byte 322.
// The shorter Motorsport layout has different pedal and speed offsets.
func Decode(data []byte) (Frame, bool) {
	if len(data) < 323 {
		return Frame{}, false
	}
	u := func(i int) uint32 { return binary.LittleEndian.Uint32(data[i:]) }
	f := func(i int) float32 { return math.Float32frombits(u(i)) }
	// Only fields checked by the racing adapter participate in rejection.
	for _, span := range [][2]int{{8, 52}, {68, 112}, {132, 208}, {236, 252}, {268, 280}} {
		for i := span[0]; i <= span[1]; i += 4 {
			if u(i)&0x7f800000 == 0x7f800000 {
				return Frame{}, false
			}
		}
	}
	speed := f(256) * 3.6
	if !(speed > 0) {
		speed = 0
	} // MAXSS also maps NaN to zero.
	if f(8) < 0 || f(8) > 50000 || speed > 2000 {
		return Frame{}, false
	}
	vec := func(i int) [3]float32 { return [3]float32{f(i), f(i + 4), f(i + 8)} }
	wheels := func(i int) [4]float32 { return [4]float32{f(i), f(i + 4), f(i + 8), f(i + 12)} }
	m := Frame{Race: u(0) != 0, Timestamp: u(4), MaxRPM: f(8), IdleRPM: f(12), RPM: f(16), SpeedKMH: speed,
		Accel: data[315], Brake: data[316], Handbrake: data[318], Gear: data[319], Drive: int32(u(224)),
		Ordinal: int32(u(212)), Class: int32(u(216)), Performance: int32(u(220)), Cylinders: int32(u(228)),
		Impact:       [2]float32{f(236), f(240)},
		Acceleration: vec(20), Velocity: vec(32), AngularVelocity: vec(44), Position: vec(244),
		Suspension: wheels(68), SlipRatio: wheels(84), Rotation: wheels(100), Puddle: wheels(132),
		Surface: wheels(148), SlipAngle: wheels(164), CombinedSlip: wheels(180), Travel: wheels(196)}
	if m.MaxRPM > 0 {
		m.RPMRatio = min(1, max(0, float64(m.RPM)/float64(m.MaxRPM)))
	}
	for i := range m.RumbleStrip {
		m.RumbleStrip[i] = u(116+4*i) != 0
	}
	return m, true
}

const inputTimeout = 500 * time.Millisecond

// Stream tracks the game clock separately from monotonic receipt time.
// A timeout stops playback but preserves the ordering of subsequent packets.
type Stream struct {
	latest   Frame
	received time.Time
	valid    bool
}

func (s *Stream) Push(data []byte, now time.Time) bool {
	m, ok := Decode(data)
	prev := s.latest.Timestamp
	if !ok || (prev != 0 && m.Timestamp != 0 && int32(m.Timestamp-prev) < 0) {
		return false
	}
	s.latest, s.received, s.valid = m, now, true
	return true
}

func (s *Stream) Latest(now time.Time) (Frame, bool) {
	return s.latest, s.valid && now.Sub(s.received) <= inputTimeout
}
