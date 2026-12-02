// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
)

// MixGripSources combines two motor-rate blocks on the mixed HPSS/Fusion path.
// The Fusion block supplies the sequence, even if it is empty. The longer
// source sets the output length. Gains are linear and precede the limiter.
func MixGripSources(hpss, fusion GripMotorBlock, hpssGain, fusionGain float32) GripMotorBlock {
	h := hpss.Samples[:hpss.Count]
	f := fusion.Samples[:fusion.Count]
	count := max(len(h), len(f))
	out := GripMotorBlock{SourceSeq: fusion.SourceSeq, Count: count, Valid: count > 0}
	for i := range count {
		var a, b GripMotorFrame
		if i < len(h) {
			a = h[i]
		}
		if i < len(f) {
			b = f[i]
		}
		out.Samples[i] = GripMotorFrame{
			Left:  float32(b.Left*fusionGain) + float32(a.Left*hpssGain),
			Right: float32(b.Right*fusionGain) + float32(a.Right*hpssGain),
		}
	}
	return out
}

// MotorChannels is the per-tick routing mask. The two trigger motors share
// one waveform and have separate enables.
type MotorChannels uint8

const (
	LeftTrigger MotorChannels = 1 << iota
	RightTrigger
	LeftGrip
	RightGrip
)

// MotorRoutingConfig contains the runtime settings used by the output stage.
type MotorRoutingConfig struct {
	TriggerMixStartPct float32
	TriggerMixFullPct  float32
	TriggerMixCurve    float32
	TriggerDuckGripPct int
	GripActiveHoldSec  float32
	FusionReleaseMs    float32
}

// MotorControls is the input snapshot at a motor tick. Timestamps are
// milliseconds on the same monotonic clock. Zero LastActivityMs means no
// recorded activity. FusionActive refers to the grip Fusion path.
type MotorControls struct {
	InputAvailable              bool
	LeftPressure, RightPressure uint8
	NowMs, LastActivityMs       uint64
	FusionActive                bool
}

// RoutedMotorFrame holds shaped motor amplitudes and the channels enabled for
// this tick. The trigger ramp can still be releasing after its enable bits clear.
type RoutedMotorFrame struct {
	Trigger float32
	Grips   GripMotorFrame
	Enabled MotorChannels
}

// MotorRouter runs after Composer. It samples controls once per eight valid
// 1 kHz ticks, independent of the audio hop boundaries.
type MotorRouter struct {
	config   MotorRoutingConfig
	channels MotorChannels

	phase         int
	start, target float32

	activityGain      float32
	fusionRemainingMs float32
	gripGain          float32
	enabled           MotorChannels
}

func NewMotorRouter(c MotorRoutingConfig, channels MotorChannels) (*MotorRouter, error) {
	for _, v := range []float32{c.TriggerMixStartPct, c.TriggerMixFullPct, c.TriggerMixCurve, c.GripActiveHoldSec, c.FusionReleaseMs} {
		if math.IsNaN(float64(v)) || math.IsInf(float64(v), 0) {
			return nil, fmt.Errorf("motor routing settings must be finite")
		}
	}
	c.TriggerMixFullPct = min(100, max(0.1, c.TriggerMixFullPct))
	c.TriggerMixStartPct = min(c.TriggerMixFullPct-0.1, max(0, c.TriggerMixStartPct))
	c.TriggerMixCurve = min(8, max(0.1, c.TriggerMixCurve))
	c.TriggerDuckGripPct = min(100, max(0, c.TriggerDuckGripPct))
	c.GripActiveHoldSec = min(1800, max(1, c.GripActiveHoldSec))
	c.FusionReleaseMs = min(5000, max(0, c.FusionReleaseMs))
	return &MotorRouter{config: c, channels: channels}, nil
}

// Reset clears the timing, ramps and activity history for a new source.
func (r *MotorRouter) Reset() {
	*r = MotorRouter{config: r.config, channels: r.channels}
}

func (c MotorRoutingConfig) pressure(value uint8) float32 {
	pct := float32(value) * float32(100.0/255)
	fraction := (pct - c.TriggerMixStartPct) / (c.TriggerMixFullPct - c.TriggerMixStartPct)
	return float32(math.Pow(float64(min(1, max(0, fraction))), float64(c.TriggerMixCurve)))
}

func (r *MotorRouter) update(input MotorControls) {
	c := r.config
	r.enabled = 0
	var left, right float32
	if input.InputAvailable {
		if r.channels&LeftTrigger != 0 {
			left = c.pressure(input.LeftPressure)
		}
		if r.channels&RightTrigger != 0 {
			right = c.pressure(input.RightPressure)
		}
	}
	if left > 0 {
		r.enabled |= LeftTrigger
	}
	if right > 0 {
		r.enabled |= RightTrigger
	}
	r.start, r.target = r.target, max(left, right)

	recent := input.InputAvailable && input.LastActivityMs != 0 && input.NowMs >= input.LastActivityMs &&
		input.NowMs-input.LastActivityMs <= uint64(c.GripActiveHoldSec*1000)
	if recent {
		r.activityGain = 1
	} else {
		r.activityGain = max(0, r.activityGain-0.01)
	}
	r.gripGain = r.activityGain
	if input.FusionActive {
		r.fusionRemainingMs = c.FusionReleaseMs
	} else {
		r.fusionRemainingMs = max(0, r.fusionRemainingMs-8)
	}
	if input.FusionActive || r.fusionRemainingMs > 0 {
		r.gripGain = 1
	}
	if r.gripGain > 0 {
		r.enabled |= r.channels & (LeftGrip | RightGrip)
	}
	if r.target > 0 {
		r.gripGain *= float32(100-c.TriggerDuckGripPct) * 0.01
	}
}

// Route consumes one valid motor tick. Pass the shaped trigger and grip
// samples, with zero for a missing grip. Skip calls during invalid trigger
// blocks to preserve the output clock's phase.
func (r *MotorRouter) Route(trigger float32, grips GripMotorFrame, input MotorControls) RoutedMotorFrame {
	if r.phase == 0 {
		r.update(input)
	}
	r.phase++
	gain := r.start + float32(float32(r.phase)*0.125*(r.target-r.start))
	r.phase %= 8
	out := RoutedMotorFrame{Trigger: min(1, max(-1, trigger*gain)), Enabled: r.enabled}
	if r.enabled&LeftGrip != 0 {
		out.Grips.Left = min(1, max(-1, grips.Left*r.gripGain))
	}
	if r.enabled&RightGrip != 0 {
		out.Grips.Right = min(1, max(-1, grips.Right*r.gripGain))
	}
	return out
}
