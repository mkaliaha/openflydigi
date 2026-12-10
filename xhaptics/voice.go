// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import "fmt"

// VoiceProfile matches a voice_vad JSON preset. Both paths share a detector.
type VoiceProfile struct {
	Enabled       bool
	Grip, Trigger VoicePath
}

// VoicePath sets the activation threshold, hold time and gain for one motor pair.
type VoicePath struct {
	Enabled                          bool
	ConfirmWindows, HoldWindows      int
	PVoiceStart, PVoiceFull, MinGain float32
}

func (p VoiceProfile) Validate() error {
	if !p.Enabled || (!p.Grip.Enabled && !p.Trigger.Enabled) {
		return fmt.Errorf("voice preset needs at least one enabled path")
	}
	for name, c := range map[string]VoicePath{"grip": p.Grip, "trigger": p.Trigger} {
		if c.Enabled && !(c.ConfirmWindows > 0 && c.HoldWindows >= 0 &&
			0 <= c.PVoiceStart && c.PVoiceStart < c.PVoiceFull && c.PVoiceFull <= 1 &&
			0 <= c.MinGain && c.MinGain <= 1) {
			return fmt.Errorf("invalid %s voice thresholds, gain or window counts", name)
		}
	}
	return nil
}

// VoiceGains scale only audio-derived carriers, before Fusion and limiting.
type VoiceGains struct{ Grip, Trigger float32 }

type voiceGate struct {
	above, below int
	active       bool
	gain         float32
}

func (g *voiceGate) update(c VoicePath, p float32) float32 {
	if !c.Enabled {
		return 1
	}
	if p < c.PVoiceStart {
		g.above = 0
		if g.active {
			g.below++
			if g.below > c.HoldWindows {
				g.active = false
			}
		}
	} else {
		g.below = 0
		g.above++
		g.active = g.active || g.above >= c.ConfirmWindows
	}
	if !g.active {
		g.gain = 1
	} else if p > c.PVoiceStart {
		t := min(float32(1), (p-c.PVoiceStart)/max(c.PVoiceFull-c.PVoiceStart, 1e-6))
		g.gain = 1 - (1-c.MinGain)*(t*t*(3-2*t))
	}
	return g.gain
}

// VoiceWindow contains 64 context samples and 512 new mono samples at 16 kHz.
type VoiceWindow [64 + 512]float32

// VoiceDetector is owned by a single filter. Reset clears recurrent state.
type VoiceDetector interface {
	Score(*VoiceWindow) (float32, error)
	Reset()
	Close() error
}

type voiceJob struct {
	window VoiceWindow
	reset  bool
}

type voiceResult struct {
	p   float32
	err error
}

// VoiceStats counts inference deadlines and attenuated hops across stream resets.
type VoiceStats struct {
	Submitted, Missed, GripHops, TriggerHops uint64
}

// VoiceFilter keeps at most one inference outstanding. Offline rendering waits
// at the next window boundary so it has the same nominal latency as live audio.
type VoiceFilter struct {
	stats          VoiceStats
	profile        VoiceProfile
	live           bool
	jobs           chan voiceJob
	results        chan voiceResult
	done           chan error
	pending, reset bool
	hops           int
	window         VoiceWindow
	score          voiceResult
	valid          bool
	grip, trigger  voiceGate
}

// NewVoiceFilter takes ownership of detector on success. Call Close after use.
func NewVoiceFilter(p VoiceProfile, detector VoiceDetector, live bool) (*VoiceFilter, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}
	if detector == nil {
		return nil, fmt.Errorf("missing voice detector")
	}
	f := &VoiceFilter{
		profile: p, live: live,
		jobs: make(chan voiceJob, 1), results: make(chan voiceResult, 1), done: make(chan error, 1),
	}
	f.Reset()
	go func() {
		for job := range f.jobs {
			if job.reset {
				detector.Reset()
			}
			p, err := detector.Score(&job.window)
			if err == nil && !(p >= 0 && p <= 1) {
				err = fmt.Errorf("invalid speech probability %g", p)
			}
			f.results <- voiceResult{p, err}
		}
		f.done <- detector.Close()
	}()
	return f, nil
}

// Reset discards cached scores and any in-flight result at a stream gap.
func (f *VoiceFilter) Reset() {
	f.hops, f.valid, f.reset = 0, false, true
	f.window = VoiceWindow{}
	f.grip, f.trigger = voiceGate{gain: 1}, voiceGate{gain: 1}
}

// SetProfile changes the gates on the processing goroutine. The detector
// and its audio context are independent of the attenuation thresholds.
func (f *VoiceFilter) SetProfile(p VoiceProfile) error {
	if p == f.profile {
		return nil
	}
	if err := p.Validate(); err != nil {
		return err
	}
	f.profile = p
	f.grip, f.trigger = voiceGate{gain: 1}, voiceGate{gain: 1}
	return nil
}

func (f *VoiceFilter) Stats() VoiceStats { return f.stats }

// Close drains the final request and releases the detector.
func (f *VoiceFilter) Close() error {
	close(f.jobs)
	err := <-f.done
	if f.pending {
		if result := <-f.results; result.err != nil {
			return result.err
		}
	}
	return err
}

// Process reads raw stereo before auto-gain. The cached probability advances
// the two confirmation/hold counters on every audio hop, including repeats.
func (f *VoiceFilter) Process(input *[2]Hop) (VoiceGains, error) {
	// HopSize = 512. The first sample divisible by three falls at 0, 1, 2.
	for i := f.hops; i < HopSize; i += 3 {
		f.window[64+(f.hops*HopSize+i)/3] = float32((input[0][i] + input[1][i]) * 0.5)
	}
	f.hops++
	if f.hops == 3 {
		f.hops = 0
		if f.pending {
			if f.live {
				select {
				case f.score = <-f.results:
				default:
					// Never queue stale work or carry a stuck gain across a lost window.
					f.stats.Missed++
					f.Reset()
					return VoiceGains{1, 1}, nil
				}
			} else {
				f.score = <-f.results
			}
			f.pending = false
			if f.score.err != nil {
				return VoiceGains{}, f.score.err
			}
			f.valid = !f.reset
		}
		f.stats.Submitted++
		f.jobs <- voiceJob{f.window, f.reset}
		f.pending, f.reset = true, false
		copy(f.window[:64], f.window[512:])
	}
	if !f.valid {
		return VoiceGains{1, 1}, nil
	}
	gains := VoiceGains{f.grip.update(f.profile.Grip, f.score.p), f.trigger.update(f.profile.Trigger, f.score.p)}
	if gains.Grip < 1 {
		f.stats.GripHops++
	}
	if gains.Trigger < 1 {
		f.stats.TriggerHops++
	}
	return gains, nil
}
