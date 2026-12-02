// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"math"
	"testing"
)

func TestDefaultGripLimiterRelease(t *testing.T) {
	// Single-precision observations from the pinned Composer routine. After a
	// loud burst even a sample below full scale is attenuated during release.
	var frames [92]GripMotorFrame
	for i := range frames {
		frames[i] = GripMotorFrame{Left: -0.8, Right: 0.3}
		if i < 32 {
			frames[i].Left = -2.5
		}
	}
	var limiter DefaultGripLimiter
	for start := 0; start < len(frames); start += 11 {
		limiter.Apply(frames[start:min(start+11, len(frames))])
	}
	for _, check := range []struct {
		i    int
		want float32
	}{
		{0, -1}, {31, -1}, {32, -0.40825367}, {45, -0.47074428}, {91, -0.73201323},
	} {
		if d := math.Abs(float64(frames[check.i].Left - check.want)); !(d <= 1e-6) {
			t.Errorf("frame %d: got %g, want %g", check.i, frames[check.i].Left, check.want)
		}
	}
	for i, frame := range frames {
		if frame.Right != 0.3 {
			t.Fatalf("frame %d: left input affected the right grip", i)
		}
	}
	limiter.Reset()
	restarted := []GripMotorFrame{{Left: -0.8, Right: float32(math.NaN())}}
	limiter.Apply(restarted)
	if restarted[0] != (GripMotorFrame{Left: -0.8}) {
		t.Fatalf("after reset: got %v", restarted[0])
	}
}
