// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

type playback struct {
	Serial uint64 `json:"object.serial"`
	Class  string `json:"media.class"`
	App    string `json:"application.name"`
	Name   string `json:"node.name"`
	Media  string `json:"media.name"`
}

func parseStreams(data []byte) ([]playback, error) {
	var objects []struct {
		Type string
		Info struct{ Props json.RawMessage }
	}
	if err := json.Unmarshal(data, &objects); err != nil {
		return nil, err
	}
	var streams []playback
	for _, obj := range objects {
		if obj.Type != "PipeWire:Interface:Node" {
			continue
		}
		var p playback
		if json.Unmarshal(obj.Info.Props, &p) == nil && p.Class == "Stream/Output/Audio" && p.Serial != 0 {
			streams = append(streams, p)
		}
	}
	return streams, nil
}

func streams(ctx context.Context) ([]playback, error) {
	cmd := exec.CommandContext(ctx, "pw-dump")
	cmd.Stderr = os.Stderr
	data, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("list PipeWire streams: %w", err)
	}
	return parseStreams(data)
}

func listStreams(dst io.Writer) error {
	nodes, err := streams(context.Background())
	if err != nil {
		return err
	}
	if eventsEnabled() {
		if nodes == nil {
			nodes = []playback{}
		}
		return json.NewEncoder(dst).Encode(struct {
			Version int        `json:"version"`
			Streams []playback `json:"streams"`
		}{eventVersion, nodes})
	}
	for _, p := range nodes {
		if _, err := fmt.Fprintf(dst, "%d\t%q\t%q\t%q\n", p.Serial, p.App, p.Name, p.Media); err != nil {
			return err
		}
	}
	return nil
}

func recorder(ctx context.Context, serial uint64) (*exec.Cmd, *playback, error) {
	nodes, err := streams(ctx)
	if err != nil {
		return nil, nil, err
	}
	var target playback
	for _, p := range nodes {
		if p.Serial == serial {
			target = p
			break
		}
	}
	if target.Serial == 0 {
		return nil, nil, fmt.Errorf("no playback stream with serial %d, refresh -list", serial)
	}
	// Never fall back to the microphone or follow another node on disconnect.
	cmd := exec.CommandContext(ctx, "pw-record", "--target", fmt.Sprint(serial),
		"-P", `{ node.name = "openflydigi.xhaptics" node.dont-fallback = true node.dont-reconnect = true stream.capture.sink = true }`,
		"--latency", "256", "--rate", "48000", "--channels", "2", "--channel-map", "FL,FR", "--format", "f32", "--raw", "-")
	cmd.Stderr = os.Stderr
	return cmd, &target, nil
}

func capture(ctx context.Context, serial uint64, grip *liveGrip, preview *pressurePreview, dst io.Writer) error {
	cmd, source, err := recorder(ctx, serial)
	if err != nil {
		return err
	}
	pipe, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	grip.capture = source
	stats, err := live(grip, pipe, dst, preview)
	if err != nil {
		cmd.Process.Kill()
	}
	waitErr := cmd.Wait()
	fmt.Fprintln(os.Stderr, stats)
	if err != nil {
		return err
	}
	if ctx.Err() == nil {
		ended := fmt.Errorf("playback stream ended")
		if waitErr != nil {
			ended = fmt.Errorf("pw-record: %w", waitErr)
		}
		if stats.hops > 0 {
			return captureEnded{ended}
		}
		return ended
	}
	if stats.hops == 0 {
		return fmt.Errorf("no complete audio hops received")
	}
	return nil
}

const hopBytes = xhaptics.HopSize * 8

type audioHop struct {
	seq      uint64
	received time.Time
	report   *rumbleReport
	raw      [hopBytes]byte
}

// Always drain the recorder. Evict stale work when DSP or stdout stalls.
// Only this goroutine sends to q, so a failed send guarantees room after
// either the consumer or the producer removes the oldest hop.
func readHops(src io.Reader, q chan audioHop, reports *rumbleReader) error {
	defer close(q)
	for seq := uint64(0); ; seq++ {
		h := audioHop{seq: seq}
		if _, err := io.ReadFull(src, h.raw[:]); err != nil {
			if err == io.EOF || err == io.ErrUnexpectedEOF {
				return nil
			}
			return err
		}
		h.report = reports.latest.Load()
		h.received = time.Now()
		select {
		case q <- h:
		default:
			select {
			case <-q:
			default:
			}
			q <- h
		}
	}
}

type liveStats struct {
	hops, ticks, dropped, resets uint64
	dsp, maxDSP, maxQueue        time.Duration
	inputPeak, triggerPeak       float64
	peak                         [2]float64
	hasGain                      bool
	minGain, maxGain, lastGain   float32
}

func (s liveStats) String() string {
	summary := fmt.Sprintf("hops=%d ticks=%d dropped=%d resets=%d DSP mean=%s max=%s queue max=%s input peak=%.6g grip peaks=%.6g/%.6g",
		s.hops, s.ticks, s.dropped, s.resets, s.dsp/time.Duration(max(1, s.hops)), s.maxDSP, s.maxQueue, s.inputPeak, s.peak[0], s.peak[1])
	if s.triggerPeak > 0 {
		summary += fmt.Sprintf(" trigger peak=%.6g", s.triggerPeak)
	}
	if s.hasGain {
		summary += fmt.Sprintf(" auto-gain min=%+.2f max=%+.2f final=%+.2f dB", s.minGain, s.maxGain, s.lastGain)
	}
	return summary
}

func live(grip *liveGrip, src io.ReadCloser, dst io.Writer, preview *pressurePreview) (liveStats, error) {
	q := make(chan audioHop, 4)
	done := make(chan error, 1)
	go func() { done <- readHops(src, q, &grip.reports) }()
	stats, err := processHops(grip, q, dst, preview)
	if err != nil {
		src.Close()
	}
	readErr := <-done
	if err != nil {
		return stats, err
	}
	return stats, readErr
}

func (g *liveGrip) process(seq uint64, input *[2]xhaptics.Hop, report xhaptics.RumbleSnapshot, gains xhaptics.VoiceGains) (xhaptics.GripMotorBlock, xhaptics.TriggerMotorBlock, bool) {
	if g.fusion != nil {
		return g.fusion.ProcessMotorsWithVoice(seq, input, report, g.trigger, gains)
	}
	return g.audio.ProcessMotorWithGain(seq, input, gains.Grip), xhaptics.TriggerMotorBlock{}, false
}

func processHops(grip *liveGrip, q <-chan audioHop, dst io.Writer, preview *pressurePreview) (liveStats, error) {
	var s liveStats
	var limiter xhaptics.DefaultGripLimiter
	var packets motorPackets
	var next uint64
	var phase int
	var last time.Time
	meter := newMeters(os.Stderr, grip.capture)
	if meter != nil {
		defer meter.close()
	}
	for h := range q {
		start := time.Now()
		s.maxQueue = max(s.maxQueue, start.Sub(h.received))
		// Raw pipes have no graph clock. Treat long pauses as discontinuities
		// even when the transport has delivered consecutive blocks.
		if h.seq != next || (!last.IsZero() && h.received.Sub(last) > 100*time.Millisecond) {
			s.dropped += h.seq - next
			s.resets++
			if grip.fusion != nil {
				grip.fusion.Reset()
			} else {
				grip.audio.Reset()
			}
			if grip.trigger != nil {
				grip.trigger.Reset()
			}
			if grip.voice != nil {
				grip.voice.Reset()
			}
			phase = 0
			packets = motorPackets{}
			limiter.Reset()
			if preview != nil {
				preview.router.Reset()
			}
		}
		// Three 512-frame hops produce 10 + 11 + 11 ticks, exactly four
		// eight-tick packets. Start fresh clocks only at this common boundary.
		if phase == 0 && grip.updates != nil {
			select {
			case settings, ok := <-grip.updates:
				if ok {
					if err := settings.apply(grip, preview); err != nil {
						return s, err
					}
					limiter.Reset()
				}
			default:
			}
		}
		phase = (phase + 1) % 3
		next, last = h.seq+1, h.received
		input := decodePCM(h.raw[:], true)
		var peak float64
		for side := range input {
			for _, v := range input[side] {
				peak = max(peak, math.Abs(v))
			}
		}
		s.inputPeak = max(s.inputPeak, peak)
		gains := xhaptics.VoiceGains{Grip: 1, Trigger: 1}
		if grip.voice != nil {
			var err error
			gains, err = grip.voice.Process(&input)
			if err != nil {
				return s, err
			}
		}
		block, trigger, active := grip.process(h.seq, &input, h.report.snapshot(start), gains)
		var db float32
		var ok bool
		if grip.fusion != nil {
			db, ok = grip.fusion.AutoGainDB()
		} else {
			db, ok = grip.audio.AutoGainDB()
		}
		if preview != nil {
			preview.input.FusionActive = active
		}
		if ok {
			if !s.hasGain {
				s.minGain, s.maxGain, s.hasGain = db, db, true
			}
			s.minGain, s.maxGain, s.lastGain = min(s.minGain, db), max(s.maxGain, db), db
		}
		frames := block.Samples[:block.Count]
		if grip.trigger != nil && (preview == nil || !trigger.Valid || trigger.Count != block.Count) {
			return s, fmt.Errorf("trigger and grip clocks disagree or missing routing profile")
		}
		routed := shape(&limiter, preview, block.Valid, frames, s.ticks, &trigger)
		if meter != nil {
			meter.update(start, peak, routed[:block.Count], grip.voice != nil)
		}
		elapsed := time.Since(start)
		s.dsp += elapsed
		s.maxDSP = max(s.maxDSP, elapsed)
		for _, f := range frames {
			s.peak[0] = max(s.peak[0], math.Abs(float64(f.Left)))
			s.peak[1] = max(s.peak[1], math.Abs(float64(f.Right)))
		}
		if grip.trigger != nil || (preview != nil && preview.controls != nil) {
			for _, f := range routed[:block.Count] {
				if f.Enabled&(xhaptics.LeftTrigger|xhaptics.RightTrigger) != 0 {
					s.triggerPeak = max(s.triggerPeak, math.Abs(float64(f.Trigger)))
				}
				if err := packets.push(dst, f); err != nil {
					return s, err
				}
			}
		} else if err := writeFrames(dst, frames); err != nil {
			return s, err
		}
		s.hops++
		s.ticks += uint64(block.Count)
	}
	return s, nil
}
