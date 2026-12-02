// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import "math"

// DefaultGripLimiter applies the grip section of Flydigi's fixed Composer
// default to mixed 1 kHz samples, before trigger-pressure ducking. The zero
// value is ready to use. Each grip has independent RMS history.
type DefaultGripLimiter struct {
	leftPower, rightPower float32
}

// The native smoother rounds the exponential to single precision before
// subtracting it from one. The default attack and release are 8 and 40 ms.
var (
	gripAttack  = 1 - float32(math.Exp(-1.0/8))
	gripRelease = 1 - float32(math.Exp(-1.0/40))
)

func limitGripSample(x float32, meanSquare *float32) float32 {
	if math.IsNaN(float64(x)) || math.IsInf(float64(x), 0) {
		x = 0
	}
	power := min(x*x, float32(math.MaxFloat32))
	rate := gripRelease
	if power > *meanSquare {
		rate = gripAttack
	}
	*meanSquare += rate * (power - *meanSquare)
	const rmsLimit = 1.25
	rms := float32(math.Sqrt(float64(max(0, *meanSquare))))
	if rms > rmsLimit {
		x *= rmsLimit / rms
	}
	return min(1, max(-1, x))
}

// Apply shapes frames in place after any source gains and mixing.
func (l *DefaultGripLimiter) Apply(frames []GripMotorFrame) {
	for i := range frames {
		frames[i].Left = limitGripSample(frames[i].Left, &l.leftPower)
		frames[i].Right = limitGripSample(frames[i].Right, &l.rightPower)
	}
}

// Reset clears both histories at a source discontinuity.
func (l *DefaultGripLimiter) Reset() {
	*l = DefaultGripLimiter{}
}
