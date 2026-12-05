// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
	"math/cmplx"
	"sort"
)

// MapperConfig is the mapper object in an HPSS preset.
type MapperConfig struct {
	Bands           []MapperBand
	PhaseOffsetRDeg float64
}

type MapperBand struct {
	LowHz, HighHz, CarrierHz float64
	GainDb, ThresholdDb      float64
	AttackMs, ReleaseMs      float64
}

// A transposed direct-form II biquad.
type biquad struct {
	b0, b1, b2, a1, a2 float32
	z1, z2             float32
}

func (q *biquad) filter(x float32) float32 {
	y := q.b0*x + q.z1
	q.z1 = (q.b1*x - q.a1*y) + q.z2
	q.z2 = q.b2*x - q.a2*y
	return y
}

// Transform a fourth-order Butterworth prototype into an eighth-order digital
// bandpass. Each conjugate pole pair forms one real second-order section.
func bandpass(lowHz, highHz float64) ([4]biquad, error) {
	warp := func(hz float64) float64 {
		normalized := min(0.999, max(0.0001, hz/(SampleRate/2)))
		return math.Tan(math.Pi / 2 * normalized)
	}
	low, high := warp(lowHz), warp(highHz)
	var sections [4]biquad
	if low >= high {
		return sections, fmt.Errorf("collapsed mapper passband %g..%g Hz", lowHz, highHz)
	}
	width := high - low
	var poles []complex128
	denominator := complex(1.0, 0)
	for i := range 4 {
		angle := math.Pi * float64(2*i+1) / 8
		prototype := complex(-math.Sin(angle), math.Cos(angle))
		mid := prototype * complex(width/2, 0)
		delta := cmplx.Sqrt(mid*mid - complex(low*high, 0))
		for _, analog := range [2]complex128{mid + delta, mid - delta} {
			denominator *= 1 - analog
			digital := (1 + analog) / (1 - analog)
			if imag(digital) > 0 {
				poles = append(poles, digital)
			}
		}
	}
	if len(poles) != len(sections) {
		return sections, fmt.Errorf("expected four conjugate pole pairs in %g..%g Hz", lowHz, highHz)
	}
	sort.Slice(poles, func(i, j int) bool { return cmplx.Abs(poles[i]) < cmplx.Abs(poles[j]) })
	gain := float32(math.Pow(width, 4) / cmplx.Abs(denominator))
	for i, pole := range poles {
		b0 := float32(1)
		if i == 0 {
			b0 = gain
		}
		b1 := 2 * b0
		if i >= 2 {
			b1 = -b1
		}
		sections[i] = biquad{b0: b0, b1: b1, b2: b0, a1: float32(-2 * real(pole)), a2: float32(real(pole)*real(pole) + imag(pole)*imag(pole))}
	}
	return sections, nil
}

type carrierBand struct {
	filter                       [4]biquad
	peakRelease, attack, release float32
	threshold, gain, phaseStep   float32
	peak, envelope, phase        float32
}

const tau32 = float32(2 * math.Pi)

// Mapper converts one reconstructed analysis channel to two phase-related
// carrier signals at 48 kHz. The downstream mixer owns routing and limiting.
type Mapper struct {
	bands       [3]carrierBand
	rightOffset float32
}

func envelopeRate(ms float32) float32 {
	samples := max(0.01, ms) * float32(0.001) * SampleRate
	return 1 - float32(math.Exp(float64(-1/samples)))
}

func NewMapper(c MapperConfig) (*Mapper, error) {
	if len(c.Bands) != 3 || !inRange(c.PhaseOffsetRDeg, -math.MaxFloat32, math.MaxFloat32) {
		return nil, fmt.Errorf("mapper needs three bands and a finite right phase offset")
	}
	m := &Mapper{rightOffset: float32(c.PhaseOffsetRDeg) * float32(math.Pi) / 180}
	for i, b := range c.Bands {
		if !(b.LowHz > 0 && b.LowHz < b.HighHz && b.HighHz < SampleRate/2) ||
			!(b.CarrierHz >= 1 && b.CarrierHz < SampleRate/2) ||
			!(b.AttackMs > 0 && b.AttackMs <= math.MaxFloat32 && b.ReleaseMs > 0 && b.ReleaseMs <= math.MaxFloat32) ||
			!inRange(b.GainDb, -math.MaxFloat32, math.MaxFloat32) || !inRange(b.ThresholdDb, -math.MaxFloat32, math.MaxFloat32) {
			return nil, fmt.Errorf("invalid mapper band %d", i+1)
		}
		filter, err := bandpass(b.LowHz, b.HighHz)
		if err != nil {
			return nil, err
		}
		band := carrierBand{
			filter: filter, peakRelease: envelopeRate(4000 / float32(b.LowHz)),
			attack: envelopeRate(float32(b.AttackMs)), release: envelopeRate(float32(b.ReleaseMs)),
			threshold: float32(math.Pow(10, b.ThresholdDb/20)), gain: float32(math.Pow(10, b.GainDb/20)),
			phaseStep: float32(b.CarrierHz) * tau32 / SampleRate,
		}
		if math.IsInf(float64(band.threshold), 0) || math.IsInf(float64(band.gain), 0) {
			return nil, fmt.Errorf("mapper band %d gain or threshold overflows", i+1)
		}
		m.bands[i] = band
	}
	return m, nil
}

// Reset clears filter memory and restarts the carrier phases at zero.
func (m *Mapper) Reset() {
	for i := range m.bands {
		m.bands[i].reset()
	}
}

func (b *carrierBand) reset() {
	b.peak, b.envelope, b.phase = 0, 0, 0
	for j := range b.filter {
		b.filter[j].z1, b.filter[j].z2 = 0, 0
	}
}

func (b *carrierBand) amplitude(sample float32) float32 {
	for i := range b.filter {
		sample = b.filter[i].filter(sample)
	}
	magnitude := float32(math.Abs(float64(sample)))
	if magnitude > b.peak {
		b.peak = magnitude
	} else {
		b.peak += b.peakRelease * (magnitude - b.peak)
	}
	rate := b.release
	if b.peak > b.envelope {
		rate = b.attack
	}
	b.envelope += rate * (b.peak - b.envelope)
	return max(0, b.envelope-b.threshold) * b.gain
}

// Process writes a full-rate carrier hop to each output. Phases advance even
// during silence. Reset the mapper when the source timeline is interrupted.
func (m *Mapper) Process(input, left, right *Hop) {
	for i, x := range input {
		sample := float32(x)
		if math.IsNaN(float64(sample)) || math.IsInf(float64(sample), 0) {
			sample = 0
		}
		var l, r float32
		for j := range m.bands {
			b := &m.bands[j]
			level := b.amplitude(sample)
			b.phase += b.phaseStep
			if b.phase >= tau32 {
				b.phase -= tau32
			}
			l += level * float32(math.Sin(float64(b.phase)))
			r += level * float32(math.Sin(float64(b.phase+m.rightOffset)))
		}
		left[i], right[i] = float64(l), float64(r)
	}
}
