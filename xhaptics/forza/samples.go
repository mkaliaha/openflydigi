// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"io"
	"math"
)

// Samples contains only the racing waveforms from the pinned release.
// Redline and rev limiter share a source, as do the three wheelspin effects.
type Samples struct {
	Shift       [88]byte
	ShiftSource [176]byte
	Redline     [96]byte
	ABS         [144]byte
	Wheelspin   [200]byte
}

func ReadSamples(r io.Reader) (*Samples, error) {
	const digest = "e655ff90ff3915dfdbad7259a1640589c084607785a0575c1d1b1d66935dc6c0"
	raw, err := io.ReadAll(io.LimitReader(r, 705))
	if err != nil {
		return nil, err
	}
	if len(raw) != 704 || fmt.Sprintf("%x", sha256.Sum256(raw)) != digest {
		return nil, fmt.Errorf("invalid racing samples: refresh tools/fetch-configs --xhaptics")
	}
	return &Samples{
		Shift:       [88]byte(raw),
		ShiftSource: [176]byte(raw[88:]),
		Redline:     [96]byte(raw[264:]),
		ABS:         [144]byte(raw[360:]),
		Wheelspin:   [200]byte(raw[504:]),
	}, nil
}

// GearShift builds the linear-grip racing engine's delayed trigger effect.
// The native builder scales before decimation, rounds the pair averages,
// and finally normalizes peaks that would exceed the symmetric range.
func (s *Samples) GearShift(gain, durationMS float64) ([]byte, error) {
	if !finite(gain) || !finite(durationMS) {
		return nil, fmt.Errorf("non-finite shift settings")
	}
	gain = 2 * min(4, max(0, gain))
	const delay = 25
	n := int(math.Round(min(500, max(0, float64(float32(durationMS)))) / 1000 * 1000))
	out := bytes.Repeat([]byte{128}, delay+max(len(s.Shift), n))
	scaled := func(v byte) float64 { return math.RoundToEven(min(255, max(0, 128+gain*(float64(v)-128)))) }
	peak := 0
	for i := range s.Shift {
		a, b := s.ShiftSource[2*i], s.ShiftSource[2*i+1]
		v := int(math.RoundToEven((scaled(a) + scaled(b)) / 2))
		out[delay+i] = byte(v)
		peak = max(peak, v-128, 128-v)
	}
	if peak > 127 {
		for i, v := range out {
			out[i] = byte(math.RoundToEven(128 + (float64(v)-128)*(127/float64(peak))))
		}
	}
	return out, nil
}

// Loop plays one of the repeating trigger effects on the linear-grip model.
// Wheelspin starts after a delay and ramps gain at the 1 kHz sample rate.
type Loop struct {
	releasing          bool
	samples            []byte
	peak               int
	index, delay, ramp int
	level, target      float32
}

func (s *Samples) Loop(effect string, gain float32) (*Loop, error) {
	if !finite(float64(gain)) {
		return nil, fmt.Errorf("non-finite trigger gain")
	}
	l := &Loop{target: gain, level: gain}
	switch effect {
	case "redline", "rev_limiter":
		l.samples = s.Redline[:]
	case "abs":
		l.samples = s.ABS[:]
	case "wheelspin", "wheelspin_tarmac", "launch_spin":
		l.samples = s.Wheelspin[:]
		l.delay = 25
		l.ramp = 40
		l.level = 0
	default:
		return nil, fmt.Errorf("unknown racing loop %q", effect)
	}
	for _, v := range l.samples {
		l.peak = max(l.peak, 128-int(v), int(v)-128)
	}
	l.peak = min(127, l.peak)
	return l, nil
}

func (l *Loop) Tick() (out Block) {
	for i := range out {
		if l.delay > 0 {
			l.delay--
			out[i] = 128
			continue
		}
		if l.ramp > 0 {
			l.level += (l.target - l.level) / float32(l.ramp)
			l.ramp--
		}
		v := int(l.samples[l.index]) - 128
		l.index = (l.index + 1) % len(l.samples)
		gain := min(4, max(0, l.level))
		x := float64(128 + float32(v)*min(4, 2*gain))
		if 2*float64(gain)*float64(l.peak) > 127 {
			x = 128 + float64(v)*(127/float64(l.peak))
		}
		out[i] = byte(math.RoundToEven(min(255, max(0, x))))
	}
	return
}
