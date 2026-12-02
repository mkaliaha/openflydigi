// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
	"math/cmplx"
	"slices"
)

const (
	binHz             = float64(SampleRate) / WindowSize
	hopMs             = 1000.0 * HopSize / SampleRate
	maxOccupancyBands = 64
)

// HPSSConfig contains the active controls in a grip or trigger profile's hpss object.
type HPSSConfig struct {
	AnalysisLowHz, AnalysisHighHz float64

	HarmonicWindowMs, HarmonicPercentile, HarmonicToleranceHz float64
	PercussiveSpanHz, MaskPower, MaskFloor                    float64

	PeakClipRatioDb, PeakClipTransitionHz float64
	PeakClipLowHz, PeakClipHighHz         float64

	OccupancyBandCount                        int
	OccupancyContrastDb, OccupancyThreshold   float64
	OccupancyNarrowGain, OccupancyFlatnessMin float64

	FluxLowHz, FluxHighHz, FluxFloorDb, AbsFloorDb float64
	OnsetThreshold, EventOccupancyThreshold        float64
	EnhanceMaxDb, EnhanceDecayMs, EnhanceLockoutMs float64
}

func inRange(v, low, high float64) bool { return v >= low && v <= high }

func (c HPSSConfig) validate() error {
	// Profile parameters are single precision in the engine.
	const limit = math.MaxFloat32
	switch {
	case !inRange(c.AnalysisLowHz, 0, c.AnalysisHighHz) || !inRange(c.AnalysisHighHz, 0, SampleRate/2) || c.AnalysisLowHz == c.AnalysisHighHz:
		return fmt.Errorf("invalid HPSS analysis band %g..%g Hz", c.AnalysisLowHz, c.AnalysisHighHz)
	case !(c.HarmonicWindowMs > 0 && c.HarmonicWindowMs <= limit) ||
		!inRange(c.HarmonicPercentile, 0, 100) || !inRange(c.HarmonicToleranceHz, 0, limit) ||
		!(c.PercussiveSpanHz > 0 && c.PercussiveSpanHz <= limit):
		return fmt.Errorf("invalid HPSS harmonic or percussive window")
	case !(c.MaskPower > 0 && c.MaskPower <= limit) || !inRange(c.MaskFloor, 0, 1):
		return fmt.Errorf("invalid HPSS mask")
	case !inRange(c.PeakClipRatioDb, 0, limit) || !inRange(c.PeakClipLowHz, 0, c.PeakClipHighHz) ||
		!inRange(c.PeakClipHighHz, 0, SampleRate/2) || c.PeakClipLowHz == c.PeakClipHighHz ||
		!inRange(c.PeakClipTransitionHz, 0, limit):
		return fmt.Errorf("invalid HPSS peak clipping parameters")
	case c.OccupancyBandCount < 2 || c.OccupancyBandCount > maxOccupancyBands ||
		!inRange(c.OccupancyContrastDb, -limit, limit) || !(c.OccupancyThreshold > 0 && c.OccupancyThreshold < 1) ||
		!inRange(c.OccupancyNarrowGain, 0, 1) || !(c.OccupancyFlatnessMin >= 0 && c.OccupancyFlatnessMin < 1):
		return fmt.Errorf("invalid HPSS occupancy parameters")
	case !inRange(c.FluxLowHz, 0, c.FluxHighHz) || !inRange(c.FluxHighHz, 0, limit) ||
		c.FluxLowHz == c.FluxHighHz || !inRange(c.FluxFloorDb, -120, 0) || !inRange(c.AbsFloorDb, -limit, limit):
		return fmt.Errorf("invalid HPSS flux band or level floor")
	case !(c.OnsetThreshold > 1 && c.OnsetThreshold <= limit) || !inRange(c.EventOccupancyThreshold, 0, 1) ||
		!inRange(c.EnhanceMaxDb, 0, limit) || !(c.EnhanceDecayMs > 0 && c.EnhanceDecayMs <= limit) ||
		!inRange(c.EnhanceLockoutMs, 0, limit):
		return fmt.Errorf("invalid HPSS onset parameters")
	}
	return nil
}

// HPSS isolates the percussive part of one channel in place between STFT
// analysis and synthesis. Use separate instances for left and right.
type HPSS struct {
	config                                                                    HPSSConfig
	low, high, fluxLow, fluxHigh                                              int
	harmonicRadius, percussiveRadius, window                                  int
	clipLimit, clipKnee, contrastRatio, boostLimit, boostDecay, fluxSmoothing float64
	lockoutHops                                                               int
	band                                                                      [len(Spectrum{})]int
	clipWeight                                                                [len(Spectrum{})]float64

	history                        []float64 // each bin owns a contiguous ring of past local maxima
	write, filled                  int
	previousPerc                   [len(Spectrum{})]float64
	lastSeq                        uint64
	started                        bool
	fluxMean, occupancyGain, boost float64
	fluxCount, lockout             int
}

func NewHPSS(c HPSSConfig) (*HPSS, error) {
	if err := c.validate(); err != nil {
		return nil, err
	}
	s := &HPSS{config: c}
	s.low = min(WindowSize/2-1, max(1, int(math.Ceil(c.AnalysisLowHz/binHz))))
	s.high = min(WindowSize/2, max(s.low+1, int(math.Floor(c.AnalysisHighHz/binHz))))
	s.fluxLow = min(s.high, max(s.low, int(min(WindowSize/2, math.Ceil(c.FluxLowHz/binHz)))))
	s.fluxHigh = min(s.high, max(s.fluxLow, int(min(WindowSize/2, math.Floor(c.FluxHighHz/binHz)))))
	s.harmonicRadius = int(min(WindowSize/2, math.Round(c.HarmonicToleranceHz/binHz)))
	s.percussiveRadius = max(1, int(min(WindowSize/2, math.Round(c.PercussiveSpanHz/(2*binHz)))))
	s.window = max(1, int(min(192, math.Ceil(c.HarmonicWindowMs/hopMs))))
	s.history = make([]float64, (s.high-s.low+1)*s.window)
	s.clipLimit = math.Pow(10, c.PeakClipRatioDb/20)
	s.clipKnee = s.clipLimit / math.Pow(10, 0.15)
	s.contrastRatio = math.Pow(10, c.OccupancyContrastDb/10)
	s.boostLimit = math.Pow(10, c.EnhanceMaxDb/20)
	s.boostDecay = math.Exp(-hopMs / c.EnhanceDecayMs)
	s.fluxSmoothing = -math.Expm1(-hopMs / 500)
	s.lockoutHops = int(min(math.MaxInt32, math.Round(c.EnhanceLockoutMs/hopMs)))

	start := max(binHz, c.AnalysisLowHz)
	var edges [maxOccupancyBands + 1]float64
	for j := 0; j <= c.OccupancyBandCount; j++ {
		edges[j] = start * math.Pow(c.AnalysisHighHz/start, float64(j)/float64(c.OccupancyBandCount))
	}
	for i := s.low; i <= s.high; i++ {
		hz := float64(i) * binHz
		band := 0
		for band+1 < c.OccupancyBandCount && hz >= edges[band+1] {
			band++
		}
		s.band[i] = band
		if c.PeakClipRatioDb < 40 && hz >= c.PeakClipLowHz && hz < c.PeakClipHighHz {
			weight := 1.0
			if c.PeakClipTransitionHz > 0 {
				weight = smoothstep((c.PeakClipHighHz - hz) / c.PeakClipTransitionHz)
				if c.PeakClipLowHz > 0 {
					weight = min(weight, smoothstep((hz-c.PeakClipLowHz)/c.PeakClipTransitionHz))
				}
			}
			s.clipWeight[i] = weight
		}
	}
	s.Reset()
	return s, nil
}

// Reset discards the spectral and onset history for a new source.
func (s *HPSS) Reset() {
	s.write, s.filled, s.fluxCount, s.lockout = 0, 0, 0, 0
	s.fluxMean, s.occupancyGain, s.boost = 0, 1, 1
	s.started = false
}

func smoothstep(x float64) float64 {
	x = max(0, min(1, x))
	return x * x * (3 - 2*x)
}

func percentile(values []float64, fraction float64) float64 {
	slices.Sort(values)
	rank := fraction * float64(len(values)-1)
	lower := int(rank)
	return values[lower] + (rank-float64(lower))*(values[min(lower+1, len(values)-1)]-values[lower])
}

// Harmonics persist across hops, allowing for small shifts in frequency.
func (s *HPSS) harmonic(i int, magnitude []float64, scratch []float64) float64 {
	localMax := slices.Max(magnitude[max(s.low, i-s.harmonicRadius) : min(s.high, i+s.harmonicRadius)+1])
	offset := (i - s.low) * s.window
	ring := s.history[offset : offset+s.window]
	level := localMax
	if s.filled != 0 {
		copy(scratch, ring[:s.filled])
		level = percentile(scratch[:s.filled], s.config.HarmonicPercentile/100)
	}
	ring[s.write] = localMax
	return level
}

func (s *HPSS) binGain(i int, magnitude, harmonic, percussive float64) float64 {
	p, h := percussive*percussive, harmonic*harmonic
	if s.config.MaskPower != 2 {
		p, h = math.Pow(percussive, s.config.MaskPower), math.Pow(harmonic, s.config.MaskPower)
	}
	mask := s.config.MaskFloor + (1-s.config.MaskFloor)*p/(p+h+1e-12)
	if s.clipWeight[i] == 0 || magnitude <= 1e-12 || magnitude <= s.clipKnee*percussive {
		return mask
	}
	gain := percussive / magnitude
	if magnitude < s.clipLimit*percussive {
		progress := math.Log(magnitude/(max(percussive, 1e-12)*s.clipKnee)) / (0.15 * math.Ln10)
		gain = math.Pow(gain, max(0, min(1, progress)))
	}
	return mask * (1 + (gain-1)*s.clipWeight[i])
}

type bandPower [maxOccupancyBands]float64

func (s *HPSS) updateOccupancy(active bool, percussive, harmonic *bandPower) float64 {
	fraction, target := 0.0, 1.0
	if active {
		n := s.config.OccupancyBandCount
		minimum := 0.01 * slices.Max(percussive[:n])
		occupied := 0
		for i, p := range percussive[:n] {
			if p >= minimum && p+1e-20 >= s.contrastRatio*(harmonic[i]+1e-20) {
				occupied++
			}
		}
		fraction = float64(occupied) / float64(n)
		width := 1.5 / float64(n)
		t := smoothstep((fraction - s.config.OccupancyThreshold + width) / (2 * width))
		target = s.config.OccupancyNarrowGain + (1-s.config.OccupancyNarrowGain)*t
	}
	if target >= s.occupancyGain {
		s.occupancyGain = target
	} else {
		s.occupancyGain += 0.35 * (target - s.occupancyGain)
	}
	return fraction
}

func (s *HPSS) updateOnset(active, fluxActive bool, flux, occupancy float64) bool {
	ratio := flux / (s.fluxMean + 1e-6)
	if s.fluxCount < 47 {
		s.fluxCount++
		s.fluxMean += (flux - s.fluxMean) / float64(s.fluxCount)
	} else {
		s.fluxMean += s.fluxSmoothing * (flux - s.fluxMean)
	}
	if s.lockout > 0 {
		s.lockout--
	}
	switch {
	case !fluxActive:
		s.boost = 1
	case active && s.lockout == 0 && ratio >= s.config.OnsetThreshold && occupancy >= s.config.EventOccupancyThreshold:
		strength := min(1, math.Log2(ratio/s.config.OnsetThreshold)/3)
		s.boost = max(s.boost, 1+strength*(s.boostLimit-1))
		s.lockout = s.lockoutHops
		return true
	default:
		s.boost = 1 + (s.boost-1)*s.boostDecay
	}
	return false
}

// Process masks a single analyzed hop, dropping history on a sequence gap.
// It reports whether the onset detector fired.
func (s *HPSS) Process(seq uint64, bins *Spectrum) bool {
	if s.started && seq != s.lastSeq+1 {
		s.Reset()
	}
	var magnitude, scratch [len(Spectrum{})]float64
	var harmonicPower, percussivePower bandPower
	peak := 0.0
	for i := s.low; i <= s.high; i++ {
		magnitude[i] = cmplx.Abs(bins[i])
		peak = max(peak, magnitude[i])
	}
	const hannSum = (WindowSize - 1) / 2.0
	peakDb := max(-120, 20*math.Log10(max(1e-9, 2*peak/hannSum)))
	active, fluxActive := peakDb >= s.config.AbsFloorDb, peakDb >= s.config.FluxFloorDb
	flux := 0.0
	for i := s.low; i <= s.high; i++ {
		h := s.harmonic(i, magnitude[:], scratch[:])
		// A frequency median rejects the narrow peaks of a sustained tone.
		n := copy(scratch[:], magnitude[max(s.low, i-s.percussiveRadius):min(s.high, i+s.percussiveRadius)+1])
		p := percentile(scratch[:n], 0.5)
		harmonicPower[s.band[i]] += h * h
		percussivePower[s.band[i]] += p * p
		if fluxActive && s.started && i >= s.fluxLow && i <= s.fluxHigh {
			flux += max(0, p-s.previousPerc[i])
		}
		s.previousPerc[i] = p
		bins[i] *= complex(s.binGain(i, magnitude[i], h, p), 0)
	}
	s.write = (s.write + 1) % s.window
	s.filled = min(s.filled+1, s.window)
	occupancy := s.updateOccupancy(active, &percussivePower, &harmonicPower)
	onset := s.updateOnset(active, fluxActive, flux, occupancy)
	clear(bins[:s.low])
	clear(bins[s.high+1:])
	gain := complex(s.occupancyGain*s.boost, 0)
	for i := s.low; i <= s.high; i++ {
		bins[i] *= gain
	}
	s.lastSeq, s.started = seq, true
	return onset
}
