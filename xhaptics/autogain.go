// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
	"slices"
)

// AutoGainConfig matches the engine's auto_gain presets. Both grip channels
// share a single gain estimate derived from the unmodified mono mix.
type AutoGainConfig struct {
	HistorySeconds, PeakPercentile, BandHighPercentile, BandLowPercentile float32
	ConfidenceStartDb, ConfidenceEndDb, ConfidenceSlope                   float32
	ReleaseMaxDbPerSec, ReleaseDeadbandDb                                 float32
	AttackDeadbandDb, AttackDiscountDb, AttackHoldSeconds                 float32
	MinCurrentPeakDb, MaxCurrentPeakDb, SilenceFreezeBelowDb              float32
	TargetLevelDb, AutoGainBandLowHz, AutoGainBandHighHz                  float32
}

type autoGain struct {
	cfg                     AutoGainConfig
	stft                    *STFT
	highPass                [2]biquad
	peaks, bands, scratch   []float32
	next, count             int
	current, hold, lastGain float32
}

func newAutoGain(c AutoGainConfig) (*autoGain, error) {
	switch {
	case !(c.HistorySeconds > 0 && c.HistorySeconds <= 10 && c.PeakPercentile >= 0 && c.PeakPercentile <= 100 &&
		c.BandLowPercentile >= 0 && c.BandLowPercentile < c.BandHighPercentile && c.BandHighPercentile <= 100):
		return nil, fmt.Errorf("invalid auto-gain history or percentiles")
	case !(c.AutoGainBandLowHz >= 0 && c.AutoGainBandLowHz < c.AutoGainBandHighHz && c.AutoGainBandHighHz <= SampleRate/2):
		return nil, fmt.Errorf("invalid auto-gain frequency band")
	case !(c.ConfidenceEndDb > c.ConfidenceStartDb && c.ConfidenceSlope > 0 && c.ReleaseMaxDbPerSec >= 0 && c.ReleaseDeadbandDb >= 0 &&
		c.AttackDeadbandDb >= 0 && c.AttackDiscountDb >= 0 && c.AttackHoldSeconds >= 0 && c.MinCurrentPeakDb < c.MaxCurrentPeakDb):
		return nil, fmt.Errorf("invalid auto-gain dynamics")
	}
	n := int(math.Ceil(float64(c.HistorySeconds) * SampleRate / HopSize))
	a := &autoGain{cfg: c, stft: NewSTFT(), peaks: make([]float32, n), bands: make([]float32, n), scratch: make([]float32, n)}
	// Fourth-order Butterworth high-pass at 1 kHz, lower Q section first.
	k := math.Tan(math.Pi * 1000 / SampleRate)
	for i := range a.highPass {
		damping := 2 * k * math.Cos(float64(2*i+1)*math.Pi/8)
		norm := 1 / (1 + damping + k*k)
		a.highPass[i] = biquad{b0: float32(norm), b1: float32(-2 * norm), b2: float32(norm), a1: float32(2 * (k*k - 1) * norm), a2: float32((1 - damping + k*k) * norm)}
	}
	a.reset()
	return a, nil
}

func (a *autoGain) reset() {
	a.stft.Reset()
	a.next, a.count = 0, 0
	a.current = max(a.cfg.MinCurrentPeakDb, min(a.cfg.MaxCurrentPeakDb, -20))
	a.hold, a.lastGain = 0, 0
}

func stereoMono(input *[2]Hop) (mono Hop) {
	for i := range mono {
		mono[i] = float64((float32(input[0][i]) + float32(input[1][i])) * .5)
	}
	return mono
}

// A gap discards the signal filters' delay lines but retains the level history.
func (a *autoGain) measure(seq uint64, mono *Hop) (float32, float32) {
	var bins Spectrum
	if !a.stft.Analyze(seq, mono, &bins) {
		for i := range a.highPass {
			a.highPass[i].z1, a.highPass[i].z2 = 0, 0
		}
	}
	var peak float32
	for _, v := range mono {
		y := a.highPass[1].filter(a.highPass[0].filter(float32(v)))
		peak = max(peak, y, -y)
	}
	peakDb := float32(-120)
	if peak > 1e-6 {
		peakDb = 20 * float32(math.Log10(float64(peak)))
	}

	// One-sided spectral power normalized by FFT size and Hann window energy.
	const energy = WindowSize * (WindowSize - 1) * 3.0 / 8
	var power float64
	for i, v := range bins {
		hz := float32(i) * float32(binHz)
		if hz < a.cfg.AutoGainBandLowHz || hz >= a.cfg.AutoGainBandHighHz {
			continue
		}
		mag2 := real(v)*real(v) + imag(v)*imag(v)
		if i != 0 && i != WindowSize/2 {
			mag2 *= 2
		}
		power += mag2
	}
	return peakDb, 10 * float32(math.Log10(float64(float32(power/energy)+1e-20)))
}

func gainPercentile(sorted []float32, percent float32) float32 {
	rank := (percent * .01) * float32(len(sorted)-1)
	i := int(rank)
	return sorted[i] + (rank-float32(i))*(sorted[min(i+1, len(sorted)-1)]-sorted[i])
}

type gainFrame struct {
	peak, percentile, current, spread, confidence, start, end float32
}

func (a *autoGain) track(peak, band float32) gainFrame {
	const step = float32(HopSize) / SampleRate
	c := a.cfg
	first := a.count == 0
	a.peaks[a.next], a.bands[a.next] = peak, band
	a.next = (a.next + 1) % len(a.peaks)
	a.count = min(a.count+1, len(a.peaks))
	sorted := a.scratch[:a.count]
	copy(sorted, a.peaks)
	slices.Sort(sorted)
	p := gainPercentile(sorted, c.PeakPercentile)
	copy(sorted, a.bands)
	slices.Sort(sorted)
	spread := max(0, gainPercentile(sorted, c.BandHighPercentile)-gainPercentile(sorted, c.BandLowPercentile))
	t := min(1, max(0, (spread-c.ConfidenceStartDb)/max(.1, c.ConfidenceEndDb-c.ConfidenceStartDb)))
	confidence := (3 - 2*t) * (t * t)

	// Silence still ages the history, but freezes the gain and hold timer.
	if peak > c.SilenceFreezeBelowDb {
		if peak > a.current+c.AttackDeadbandDb {
			a.current = peak - c.AttackDiscountDb
			a.hold = c.AttackHoldSeconds
		} else {
			a.hold = max(0, a.hold-step)
			if a.count == len(a.peaks) && a.hold == 0 && confidence > 0 && a.current-c.ReleaseDeadbandDb > p {
				rate := float32(math.Pow(float64(confidence), float64(c.ConfidenceSlope))) * c.ReleaseMaxDbPerSec
				a.current = max(p, a.current-rate*step)
			}
		}
	}
	a.current = max(c.MinCurrentPeakDb, min(c.MaxCurrentPeakDb, a.current))
	start := a.lastGain
	a.lastGain = min(30, max(-30, c.TargetLevelDb-a.current))
	if first {
		start = a.lastGain
	}
	return gainFrame{peak, p, a.current, spread, confidence, start, a.lastGain}
}

func (a *autoGain) process(seq uint64, input, output *[2]Hop, triggerMono *Hop) gainFrame {
	mono := stereoMono(input)
	frame := a.track(a.measure(seq, &mono))
	if triggerMono != nil {
		// Native mono analysis uses the new gain for the whole hop. Only
		// stereo grip and Fusion input interpolate from the previous gain.
		level := float32(math.Pow(10, float64(frame.end/20)))
		for i, v := range mono {
			triggerMono[i] = float64(float32(v) * level)
		}
	}
	for i := range HopSize {
		db := frame.start + float32(i+1)/HopSize*(frame.end-frame.start)
		gain := float32(math.Pow(10, float64(db/20)))
		for side := range input {
			output[side][i] = float64(float32(input[side][i]) * gain)
		}
	}
	return frame
}
